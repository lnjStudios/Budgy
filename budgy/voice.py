"""Voice logging: notes dropped in the Telegram chat become proposed entries that wait for you.
A photo or PDF of a bill is a note too: Gemini reads the bill, and approving files it with the entry.

    check()      read the chat (telegram.exchange), keep every message in `inbox`, answer
                 commands such as /report in the chat, then read each new note.
                 check_soon() runs it in a thread and answers within WAIT_SECONDS; Review
                 then shows the notes as they are, each with a spinner until it is read.
    read_note()  the prompt for one note, sent to the routes in ai.py (main model, then the
                 fallback), which return the transcript and a list of spends. What was sent
                 and the raw reply are kept as the note's log.
    approve()    makes the entry. Nothing becomes an entry before you approve it.
    clear_old()  after a message is dealt with, its audio and Gemini log are deleted
                 (30 days by default), then its history (a year). The entries you
                 approved stay, and the bare row stays so it is never read twice.
"""

import json
import re
import sqlite3
import threading
from datetime import date, datetime, timedelta

from . import ai, db, documents, health, income, ledger, prompts, telegram, usual
from .ai import ProviderError
from .db import ValidationError

POLL_MINUTES = 5
WAIT_SECONDS = 15         # Sync and Reanalyse answer by then; the rest is read in the background
SURE_ENOUGH = 0.6
PHONE = "person:"         # sender_key of a message a phone's payment popup sent: "person:<person id>"
BOT = "bot"               # sender_key of a bot's message that names nobody: never offered for linking
KINDS = ("expense", "income", "transfer") + ledger.DEBT_KINDS
WAITING = ("new", "review", "failed")
PROMPT_PAST = 30          # recent entries shown to the model as examples (about 5 tokens each)
PROMPT_TAGS = 30          # tags in use offered to it, most used first

_lock = threading.Lock()  # one round of reading at a time
polling = False           # set by the server when it checks on its own
reading = {}              # inbox id -> {since, with, tried} while that note is being read


def folder():
    return db.sibling_path("-voice")


def is_bill(mime):
    """A note's file is a bill (photo or PDF) rather than a voice note."""
    return bool(mime) and not mime.startswith("audio/")


EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "application/pdf": "pdf"}


# ---------- the prompt and the answer it should come back in (budgy/prompts/voice.*) ----------

def linked(conn):
    """Sender key -> person: the chat sender linked to them, and their phone's popups."""
    people = db.people(conn)
    return {**{p["telegram"]: p for p in people if p["telegram"]}, **{f"{PHONE}{p['id']}": p for p in people}}


def phone_key(conn, text):
    """The sender key of a payment popup's message, posted by the household's bot for every phone:
    a name on the first line, then labelled lines with an "Amount:" or "Date:" among them (or all on one line,
    "Koustav | 150 | SBI | XYZ | Lunch"). None when it does not start with a person's name
    (full, or a first name only one person has)."""
    name, _, rest = text.strip().partition("\n")
    if not re.search(r"(?im)^\s*(amount|date)\s*:", rest):
        name, bar, _ = text.partition("|")
        if not bar:
            return None
    name = " ".join(name.split()).casefold()
    if not name:
        return None
    people = [(p["id"], p["name"].casefold()) for p in db.people(conn)]
    found = [i for i, n in people if n == name] or [i for i, n in people if n.split()[0] == name]
    return f"{PHONE}{found[0]}" if len(found) == 1 else None


def phone_said(text):
    """The caption Budgy's own app puts on a voice note or a bill: (when it was made, or None; its other
    lines in one: "Amount: 150; Paid to: X"). A note can reach the chat long after it was made."""
    made, more = None, []
    for line in text.strip().splitlines()[1:]:
        label, _, value = (x.strip() for x in line.partition(":"))
        if label.casefold() == "date":
            try:
                made = datetime.fromisoformat(value)
            except ValueError:
                pass
        elif label.casefold() != "sent":
            more.append(f"{label}: {value}" if value else label)
    return made, "; ".join(x for x in more if x)


def context(conn):
    """What the provider is told about this household: names to choose from, and how
    things were filed lately (the model copies that; it is the cheapest help there is)."""
    accounts = ledger.accounts(conn)
    return {
        "accounts": [(a["id"], a["name"]) for a in accounts],
        "owner": {a["id"]: a["person_id"] for a in accounts},
        "people": linked(conn),
        # Each person has their own: (id, name, owner).
        "categories": {k: [(c["id"], c["name"], c["person_id"]) for c in ledger.categories(conn) if c["kind"] == k]
                       for k in ("expense", "income")},
        "debtors": ledger.debt_people(conn),
        "debts": ledger.debts(conn),
        "usual": usual.listing(conn),
        "tags": [r[0] for r in conn.execute(
            """SELECT g.name FROM tags g JOIN transaction_tags tt ON tt.tag_id = g.id
               GROUP BY g.id ORDER BY count(*) DESC, g.name LIMIT ?""", (PROMPT_TAGS,))],
        "past": [{"note": r["note"], "category": r["category"], "person_id": r["person_id"],
                  "tags": r["tags"].split("\x1f") if r["tags"] else []} for r in conn.execute(
            """SELECT t.note, c.name AS category, a.person_id,
                      (SELECT group_concat(g.name, char(31)) FROM transaction_tags tt JOIN tags g ON g.id = tt.tag_id
                       WHERE tt.transaction_id = t.id) AS tags
               FROM transactions t JOIN accounts a ON a.id = t.account_id JOIN categories c ON c.id = t.category_id
               WHERE t.kind = 'expense' AND c.fixed = 0 AND t.status = 'confirmed' AND trim(t.note) <> ''
               ORDER BY t.day DESC, t.id DESC LIMIT 400""")],
    }


def past_lines(ctx, who):
    """Recent entries grouped by category, latest first and the sender's own first, each note
    once (its latest filing, so a fix made in Review teaches the next note): "- Tiffin: tea #snacks".
    A note naming its own category ("Commute back home") is shown only for tags not shown yet."""
    rows = sorted(ctx.get("past", []), key=lambda r: bool(who) and r["person_id"] != who["id"])
    seen, groups, shown = set(), {}, 0
    for r in rows:
        note = " ".join(r["note"].split()).strip(" ,;|")
        note = note if len(note) <= 25 else note[:25].rsplit(" ", 1)[0].strip(" ,;|")
        cat, tags = r["category"], tuple(sorted(t.casefold() for t in r["tags"]))
        key = (cat, tags) if cat.casefold() in note.casefold() else note.casefold()
        if key in seen or (cat.casefold() in note.casefold() and not tags):
            continue
        seen.add(key)
        groups.setdefault(cat, []).append(note + "".join(f" #{t}" for t in r["tags"]))
        shown += 1
        if shown >= PROMPT_PAST:
            break
    return "\n".join(f"- {c}: {'; '.join(v)}" for c, v in groups.items())


def sender(ctx, key):
    """The person a message is from (see linked()), or None."""
    return ctx["people"].get(key) if key else None


def _own_accounts(ctx, person):
    return [(i, n) for i, n in ctx["accounts"] if person and ctx["owner"].get(i) == person["id"]]


def fallback(ctx, person):
    """The account a linked sender's note uses when it names none: their default account
    (Prefs > General > People), else their only one. Returns (id, name, why) or None."""
    own = _own_accounts(ctx, person)
    default = next(((i, n) for i, n in own if i == person["default_account_id"]), None) if person else None
    if default:
        return (*default, "default")
    return (*own[0], "their only one") if len(own) == 1 else None


def prompt(ctx, note):
    """The note's prompt from prompts/voice.txt, sending only the lines that apply to it."""
    who = sender(ctx, note.get("sender_key"))
    own = _own_accounts(ctx, who)
    others = [a for a in ctx["accounts"] if a not in own]
    names = lambda pairs: ", ".join(n for _i, n in pairs) or "none yet"
    # The sender's own categories; for an unknown sender everyone's, each name once.
    cats = lambda kind: ", ".join(dict.fromkeys(n for _i, n in _categories(ctx, kind, who and who["id"]))) or "none yet"
    text = note.get("text") or ""
    bill = is_bill(note.get("mime")) and note.get("audio") is not None
    voiced = not bill and note.get("audio") is not None
    items = [u for u in ctx["usual"] if u["person_id"] == who["id"]] if who else ctx["usual"]
    past = past_lines(ctx, who)
    only = {"bill" if bill else "voice" if voiced else "text", "linked" if who else "unlinked"}
    phone = (note.get("sender_key") or "").startswith(PHONE)
    if phone and (bill or voiced):
        text = phone_said(text)[1]
    for name, applies in (("phone", phone and not bill and not voiced), ("caption", bill and text), ("about", voiced and phone and text), ("others", who and others and not phone), ("debtors", ctx.get("debtors")),
                          ("tags", ctx.get("tags")), ("past", past),
                          ("usual", items and (voiced or "usual" in text.casefold()))):
        if applies:
            only.add(name)
    return prompts.text(
        "voice", only, text=text, bill_type="PDF" if note.get("mime") == "application/pdf" else "photo",
        sent=f"{datetime.fromisoformat(note['sent_at']):%a %d %b %Y %H:%M}", name=who and who["name"],
        own=names(own), others=names(others), accounts=names(ctx["accounts"]),
        expense_categories=cats("expense"), income_categories=cats("income"),
        tags=", ".join(ctx.get("tags", [])), debtors=", ".join(ctx.get("debtors", [])), past=past,
        usual="\n".join(f"- {u['label']}: {u['category']}, ₹{u['amount_paise'] / 100:g}, from {u['account']}"
                        for u in items))


def read_note(note, ctx, fetch=None, progress=None):
    mime = note.get("mime") or ("audio/ogg" if note.get("audio") is not None else None)
    got = ai.read(prompt(ctx, note), note.get("audio"), mime, prompts.schema("voice"), fetch=fetch, progress=progress)
    found = got["found"]
    spends = found.get("spends") or []
    if (note.get("sender_key") or "").startswith(PHONE):
        spends = phone_spends(note.get("text") or "", spends)
    return {"provider": got["provider"], "request": got["request"], "response": got["response"],
            # A text is not asked to be copied back (output costs most); its words are its transcript.
            "transcript": str(found.get("transcript") or ("" if note.get("audio") is not None else note.get("text") or "")),
            "spends": spends}


# The phone form's Share line, as phone_form.html writes it -> what the whole amount was.
# "X paid me back" before "paid X back", which would read it as "me".
SHARES = [(re.compile(p, re.I), kind) for p, kind in (
    (r"split with (?P<who>.+?), their part (?P<part>\d+(?:\.\d{1,2})?)", "split"),
    (r"lent to (?P<who>.+)", "lent"),
    (r"(?P<who>.+?) paid me back", "repaid"),
    (r"paid (?P<who>.+?) back", "returned"),
    (r"borrowed from (?P<who>.+)", "borrowed"),
)]


def phone_spends(text, spends):
    """A phone popup's Tags and Share lines are choices made on the form, so they decide the
    entries, not the model: it gives the spend's category and note (a small model splits wrongly
    and pays back the wrong way). Share: split -> the rest spent + their part lent; lent, repaid,
    returned -> that, of the whole amount; borrowed -> that, plus the spend when a Category is given
    (they paid for it). A popup without these lines, or a Share not understood, is left as read."""
    lines = {}
    for line in text.splitlines():
        label, sep, value = line.partition(":")
        if sep:
            lines.setdefault(label.strip().casefold(), value.strip())
    if "share" not in lines and "tags" not in lines:
        return spends
    tags = [t.strip() for t in lines.get("tags", "").split(",") if t.strip()]
    spends = [s for s in spends if isinstance(s, dict)]
    match = next(((m, kind) for p, kind in SHARES if (m := p.fullmatch(lines.get("share", "")))), None)
    try:
        # A voice note's or a bill's may not have been typed: the one the model found, then.
        amount = float(lines.get("amount", "").replace(",", "") or (len(spends) == 1 and spends[0].get("amount")) or 0)
    except (TypeError, ValueError):
        amount = 0
    if not match or amount <= 0:
        return [{**s, "tags": tags} for s in spends]
    m, kind = match
    main = next((s for s in spends if s.get("kind") == "expense"), spends[0] if spends else {})
    category = lines.get("category") or main.get("category")
    base = {"account": lines.get("account") or main.get("account"), "days_ago": main.get("days_ago") or 0,
            "note": lines.get("note") or main.get("note") or "", "tags": tags}
    # The category was picked on the form, else the model guessed it from "paid to" and is as sure as it says.
    spent = {**base, "kind": "expense", "category": category, "confidence": 1.0 if lines.get("category") else main.get("confidence", 0)}
    debt = lambda kind, n: {**base, "kind": kind, "amount": n, "person": m["who"].strip(), "confidence": 1.0}
    if kind == "split":
        part = float(m["part"])
        return [{**spent, "amount": round(amount - part, 2)}, debt("lent", part)] if part < amount else [debt("lent", amount)]
    if kind == "borrowed" and lines.get("category"):
        return [debt("borrowed", amount), {**spent, "amount": amount}]
    return [debt(kind, amount)]


# ---------- from what was heard to proposed entries ----------

def _categories(ctx, kind, person):
    """(id, name) of one person's categories of a kind; everyone's when nobody is known."""
    return [(i, n) for i, n, p in ctx["categories"][kind] if person is None or p == person]


def _match(name, options):
    n = " ".join(str(name or "").split()).casefold()
    if not n:
        return None
    exact = [i for i, x in options if x.casefold() == n]
    if exact:
        return exact[0]
    near = [i for i, x in options if n in x.casefold() or x.casefold() in n]
    return near[0] if len(near) == 1 else None


def proposals(spends, sent_day, ctx, sender_key=None):
    """What was heard, as entries to approve. A note from a linked sender is matched against
    that person's accounts first, and with no account named takes their default (or only)
    one, with a warning so it is checked rather than asked."""
    who = sender(ctx, sender_key)
    own = _own_accounts(ctx, who)
    spare = fallback(ctx, who)
    # A phone's popup is about its owner's money only: "Cash" is never someone else's Cash.
    phone = (sender_key or "").startswith(PHONE)
    pick = lambda name: _match(name, own) or (None if phone else _match(name, ctx["accounts"]))
    out = []
    for s in spends if isinstance(spends, list) else []:
        s = s if isinstance(s, dict) else {}
        kind = s.get("kind") if s.get("kind") in KINDS else "expense"
        try:
            amount = round(float(s.get("amount")), 2)
        except (TypeError, ValueError):
            amount = None
        amount = amount if amount and amount > 0 else None
        try:
            back = min(max(int(s.get("days_ago") or 0), 0), 31)
        except (TypeError, ValueError):
            back = 0
        try:
            sure = float(s.get("confidence"))
        except (TypeError, ValueError):
            sure = 0.0
        account = pick(s.get("account"))
        warnings = []
        if account is None and not s.get("account") and spare:
            account = spare[0]
            warnings.append(f"no account said, used {spare[1]} ({spare[2]})")
        to_account = pick(s.get("to_account")) if kind == "transfer" else None
        debt = kind in ledger.DEBT_KINDS
        person = " ".join(str(s.get("person") or "").split())[:40] if debt else None
        if person:  # a name used before is written the same way again ("rohit bhai" -> "Rohit")
            known = ctx.get("debtors", [])
            i = _match(person, list(enumerate(known)))
            person = known[i] if i is not None else person
        category = None if kind == "transfer" or debt else _match(
            s.get("category"), _categories(ctx, kind, ctx["owner"].get(account) or (who and who["id"])))
        problems = []
        if kind in ledger.BACK:
            # Paying back comes off what is open with that person (the only one, if no name was heard).
            open_ = {}
            for d in ctx.get("debts", []):
                if d["kind"] == ledger.BACK[kind]:
                    open_[d["person"].casefold()] = (d["person"], open_.get(d["person"].casefold(), ("", 0))[1] + d["left_paise"])
            if not person and len(open_) == 1:
                person = next(iter(open_.values()))[0]
            left = open_.get(person.casefold())[1] if person and person.casefold() in open_ else 0
            if not person:
                problems.append("paid back by whom?" if kind == "repaid" else "paid back to whom?")
            elif not left:
                problems.append(f"nothing open with {person}")
            elif amount is not None and round(amount * 100) > left:
                problems.append(f"more than the {inr(left)} left")
        if amount is None:
            problems.append("no amount")
        if account is None:
            problems.append(f'which account? (heard "{s["account"]}")' if s.get("account") else "which account?")
        if kind == "transfer" and to_account is None:
            problems.append("moved to which account?")
        if debt and kind not in ledger.BACK and not person:
            problems.append("with whom?")
        if kind in ("expense", "income") and category is None:
            problems.append(f'which category? (heard "{s["category"]}")' if s.get("category") else "which category?")
        if sure < SURE_ENOUGH:
            problems.append("not sure")
        tags = s.get("tags") if isinstance(s.get("tags"), list) else []
        out.append({
            "kind": kind, "amount": amount, "day": (sent_day - timedelta(days=back)).isoformat(),
            "account_id": account, "to_account_id": to_account, "category_id": category, "person": person,
            "note": str(s.get("note") or "")[:300], "tags": [str(t) for t in tags][:5],
            "confidence": sure, "problems": problems, "warnings": warnings, "state": "open", "txn_id": None,
        })
    return out


# ---------- the inbox ----------

def _row(conn, inbox_id):
    return conn.execute("SELECT * FROM inbox WHERE id = ?", (inbox_id,)).fetchone()


def _save_file(message_id, content, mime):
    folder().mkdir(parents=True, exist_ok=True)
    name = f"{message_id}.{EXTENSIONS.get(mime) or ('mp3' if 'mp' in (mime or '') else 'ogg')}"
    (folder() / name).write_bytes(content)
    return name


def _take(conn, messages, today, tally):
    """Keep each new message; answer commands. Returns the replies to send, in order."""
    replies = []
    for m in messages:
        if conn.execute("SELECT 1 FROM inbox WHERE message_id = ?", (m["message_id"],)).fetchone():
            continue
        text = (m.get("text") or "").strip()
        if m.get("media") is None and not text:
            continue  # a sticker or a file that is not a bill: nothing to log
        media = m.get("media") is not None
        sent_at = m["sent_at"]
        # A voice note or bill counts as a phone's only from the bot: a person's own caption is just words.
        sender_key = ((not media or m.get("bot")) and phone_key(conn, text)) or (BOT if m.get("bot") else m.get("sender_key"))
        if media and (sender_key or "").startswith(PHONE):
            made = phone_said(text)[0]
            if made and made < datetime.fromisoformat(sent_at):
                sent_at = made.isoformat(timespec="seconds")
        if text.startswith("/") and m.get("media") is None:
            reply = answer(conn, text, today)
            replies.append(reply)
            row = ("command", "answered", None, None, reply, today.isoformat())
        else:
            audio = _save_file(m["message_id"], m["media"], m.get("mime")) if m.get("media") is not None else None
            row = ("note", "new", audio, m.get("mime") if audio else None, None, None)
            tally["notes"] += 1
        with conn:
            conn.execute(
                """INSERT INTO inbox (message_id, sent_at, sender, sender_key, kind, status, audio, mime, reply, resolved_at, text)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (m["message_id"], sent_at, m.get("sender") or "", sender_key, *row, text or None))
    return replies


def _read_one(conn, row, ctx, fetch=None):
    """Read one stored note. Raises ProviderError with stop=True to end the batch."""
    row = _row(conn, row["id"])
    if not row or row["status"] == "done":
        return                  # dismissed while it waited its turn
    note = {"sent_at": row["sent_at"], "text": row["text"] or "", "mime": row["mime"], "sender_key": row["sender_key"],
            "audio": (folder() / row["audio"]).read_bytes() if row["audio"] else None}
    def progress(name, tried):
        reading[row["id"]] = {"since": datetime.now().isoformat(timespec="seconds"), "with": name, "tried": tried}
    try:
        got = read_note(note, ctx, fetch=fetch, progress=progress)
    except ProviderError as e:
        with conn:
            conn.execute("""UPDATE inbox SET status = ?, error = ?, request = COALESCE(?, request),
                            response = COALESCE(?, response) WHERE id = ? AND status != 'done'""",
                         ("new" if e.stop else "failed", str(e), e.request, e.response, row["id"]))
        if e.stop:
            raise
        return
    finally:
        reading.pop(row["id"], None)
    found = proposals(got["spends"], date.fromisoformat(row["sent_at"][:10]), ctx, row["sender_key"])
    with conn:
        conn.execute(
            """UPDATE inbox SET status = 'review', provider = ?, request = ?, response = ?, transcript = ?,
               proposals = ?, error = NULL WHERE id = ? AND status != 'done'""",
            (got["provider"], got["request"], got["response"], got["transcript"], json.dumps(found), row["id"]))


def read_waiting(conn, fetch=None, only=None):
    """Read the notes not read yet (or just `only`). Returns (how many read, why it stopped)."""
    ctx = context(conn)
    where, args = ("id = ?", [only]) if only else ("kind = 'note' AND status = 'new'", [])
    done = 0
    for row in conn.execute(f"SELECT * FROM inbox WHERE {where} ORDER BY message_id", args).fetchall():
        try:
            _read_one(conn, row, ctx, fetch)
        except ProviderError as e:
            return done, str(e)
        done += 1
    return done, None


def read_again(conn, inbox_id, fetch=None):
    row = _row(conn, inbox_id)
    if not row or row["kind"] != "note" or row["cleared_at"]:
        return None
    if row["status"] == "done" or any(p["state"] == "approved" for p in json.loads(row["proposals"] or "[]")):
        raise ValidationError("Some of this note is already approved, so it is not reanalysed.")
    if not _lock.acquire(blocking=False):
        raise ValidationError("Budgy is reading notes right now; try again once it is done.")
    try:
        _done, stopped = read_waiting(conn, fetch, only=inbox_id)
    finally:
        _lock.release()
    if stopped:
        raise ValidationError(stopped)
    return {"id": inbox_id}


def _soon(work, wait):
    """Run `work(conn)` in a thread with its own connection. Returns its result if it is done
    within `wait` seconds, else None while it carries on (Review polls and shows the notes)."""
    box = {}

    def run():
        conn = db.connect()
        try:
            box["result"] = work(conn)
        except Exception as e:  # handed back to the request if it is still waiting
            box["error"] = e
        finally:
            conn.close()
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(wait)
    if thread.is_alive():
        return None
    if "error" in box:
        raise box["error"]
    return box["result"]


STILL_READING = "Still reading; each note shows up below as soon as it is read."


def check_soon(wait=WAIT_SECONDS):
    """Sync: the chat is read at once, the notes by the models in the background if they are slow."""
    if _lock.locked():
        return {"message": "Budgy is already reading the chat; notes show up below as they are read.", "running": True}
    return _soon(check, wait) or {"message": STILL_READING, "running": True}


def read_again_soon(conn, inbox_id, wait=WAIT_SECONDS):
    row = _row(conn, inbox_id)
    if not row or row["kind"] != "note" or row["cleared_at"]:
        return None
    return _soon(lambda c: read_again(c, inbox_id), wait) or {"id": inbox_id, "message": STILL_READING, "running": True}


def _set_meta(conn, **values):
    with conn:
        for k, v in values.items():
            conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                         (f"voice.{k}", str(v)))


def check(conn, exchange=None, fetch=None, today=None):
    """One round: read the chat, answer commands, read new notes, clear old logs."""
    if not _lock.acquire(blocking=False):
        raise ValidationError("A check is already running.")
    try:
        today = today or db.today()
        after = conn.execute("SELECT COALESCE(MAX(message_id), 0) FROM inbox").fetchone()[0]
        problems, tally = [], {"notes": 0}
        try:
            messages, sent = (exchange or telegram.exchange)(after, lambda msgs: _take(conn, msgs, today, tally))
        except ValidationError as e:
            messages, sent = [], []
            problems.append(str(e))
        read, stopped = read_waiting(conn, fetch)
        if stopped:
            problems.append(f"{stopped} The notes not read yet wait for the next check.")
        clear_old(conn, today)
        notes = tally["notes"]
        said = [f"{notes} new {'note' if notes == 1 else 'notes'}" if notes else "No new notes", f"{read} read" if read else None,
                f"{len(sent)} {'reply' if len(sent) == 1 else 'replies'} sent" if sent else None]
        summary = ", ".join(x for x in said if x) + "." + (" " + " ".join(problems) if problems else "")
        _set_meta(conn, last_check=datetime.now().isoformat(timespec="seconds"), last_result=summary)
        return {"message": summary, "received": len(messages), "read": read, "replies": len(sent), "problems": problems}
    finally:
        _lock.release()


# ---------- your decision ----------

def _resolve_if_done(conn, inbox_id, found, today):
    open_left = any(p["state"] == "open" for p in found)
    with conn:
        conn.execute("UPDATE inbox SET proposals = ?, status = ?, resolved_at = ? WHERE id = ?",
                     (json.dumps(found), "review" if open_left else "done",
                      None if open_left else (today or db.today()).isoformat(), inbox_id))


def approve(conn, inbox_id, data, today=None):
    """Make entries from proposals: `index` one of them (with any fields you changed),
    or "clear" for every open one that has no question left."""
    row = _row(conn, inbox_id)
    if not row or row["kind"] != "note" or row["status"] not in ("review",):
        return None
    data = db.as_object(data)
    found = json.loads(row["proposals"] or "[]")
    if data.get("index") == "clear":
        picks = [i for i, p in enumerate(found) if p["state"] == "open" and not p["problems"]]
    else:
        try:
            picks = [int(data.get("index"))]
            found[picks[0]]
        except (TypeError, ValueError, IndexError):
            raise ValidationError("That proposal is not in this note.")
    made = 0
    for i in picks:
        p = found[i]
        if p["state"] != "open":
            continue
        fields = {k: p.get(k) for k in ("kind", "amount", "day", "account_id", "to_account_id", "category_id", "person",
                                        "note", "tags")}
        if data.get("index") != "clear":
            fields.update({k: v for k, v in data.items() if k in fields})
        try:
            t = ledger.create_transaction(conn, {**fields, "source": "voice", "source_ref": f"telegram:{row['message_id']}:{i}"})
        except sqlite3.IntegrityError:
            raise ValidationError("That one is already saved as an entry.")
        found[i] = {**p, **{k: t[k] for k in ("kind", "day", "account_id", "to_account_id", "category_id", "person",
                                              "note", "tags")},
                    "amount": t["amount_paise"] / 100, "state": "approved", "txn_id": t["id"], "problems": []}
        _file_bill(conn, row, t["id"])
        made += 1
    _resolve_if_done(conn, inbox_id, found, today)
    return {"approved": made}


def _file_bill(conn, row, txn_id):
    """A bill's photo or PDF is stored with the entry it became (a copy: the chat's file is
    cleared with the note's log, the entry's stays in Documents)."""
    path = folder() / row["audio"] if row["audio"] and is_bill(row["mime"]) else None
    if path and path.is_file():
        documents.add(conn, {"transaction_id": txn_id, "filename": f"telegram-{row['message_id']}{path.suffix}"},
                      path.read_bytes())


def bills(conn):
    """Bills from the chat still waiting in Review, newest first, for the entry sheet's From Telegram."""
    rows = conn.execute(f"""SELECT id, sent_at, sender, text, transcript, mime FROM inbox
                            WHERE kind = 'note' AND status IN {WAITING} AND audio IS NOT NULL
                            ORDER BY message_id DESC LIMIT 30""").fetchall()
    return [dict(r) for r in rows if is_bill(r["mime"])]


def attach(conn, inbox_id, data, today=None):
    """File a bill from the chat with an entry made by hand (`transaction_id`). The note is then
    dealt with: what Gemini proposed from it is dropped, so the spend is not logged twice."""
    row = _row(conn, inbox_id)
    if not row or row["kind"] != "note" or not is_bill(row["mime"]):
        return None
    if not row["audio"] or not (folder() / row["audio"]).is_file():
        raise ValidationError("That bill is no longer stored.")
    txn_id = db.clean_ref(conn, "transactions", db.as_object(data).get("transaction_id"), "That entry no longer exists.")
    _file_bill(conn, row, txn_id)
    if row["status"] in WAITING:
        reject(conn, inbox_id, {}, today)
    return {"id": inbox_id, "transaction_id": txn_id}


def reject(conn, inbox_id, data, today=None):
    """Drop one proposal (`index`), or every open one and the note with it."""
    row = _row(conn, inbox_id)
    if not row or row["kind"] != "note" or row["status"] not in WAITING:
        return None
    index = db.as_object(data).get("index")
    found = json.loads(row["proposals"] or "[]")
    for i, p in enumerate(found):
        if p["state"] == "open" and (index is None or str(i) == str(index)):
            found[i] = {**p, "state": "rejected"}
    if index is None:
        # Dismissing the note: whatever is left open goes, failed or not.
        with conn:
            conn.execute("UPDATE inbox SET proposals = ?, status = 'done', resolved_at = ? WHERE id = ?",
                         (json.dumps(found), (today or db.today()).isoformat(), inbox_id))
    else:
        _resolve_if_done(conn, inbox_id, found, today)
    return {"id": inbox_id}


def clear_old(conn, today=None):
    """After a message is dealt with: its audio and Gemini log go after pref.voice_keep_days,
    its history (what was said, what it became) after pref.history_keep_days. Entries stay."""
    today = today or db.today()
    keep = health.prefs(conn)
    stages = [
        ("cleared_at", keep["voice_keep_days"], "audio = NULL, mime = NULL, request = NULL, response = NULL, error = NULL"),
        ("forgotten_at", keep["history_keep_days"], "audio = NULL, mime = NULL, request = NULL, response = NULL, error = NULL, "
                                                    "text = NULL, transcript = NULL, proposals = NULL, reply = NULL"),
    ]
    count = 0
    for column, days, wipe in stages:
        cutoff = (today - timedelta(days=days)).isoformat()
        rows = conn.execute(f"SELECT id, audio FROM inbox WHERE {column} IS NULL AND resolved_at <= ?", (cutoff,)).fetchall()
        for r in rows:
            if r["audio"]:
                (folder() / r["audio"]).unlink(missing_ok=True)
        with conn:
            conn.executemany(f"UPDATE inbox SET {wipe}, {column} = ?, cleared_at = COALESCE(cleared_at, ?) WHERE id = ?",
                             [(today.isoformat(), today.isoformat(), r["id"]) for r in rows])
        count += len(rows)
    return count


def audio_file(conn, inbox_id):
    row = _row(conn, inbox_id)
    path = folder() / row["audio"] if row and row["audio"] else None
    if not path or not path.is_file():
        return None
    return path.name, row["mime"] or "audio/ogg", path.read_bytes()


def senders(conn):
    """Everyone who has written in the chat, newest name for each, for linking to people
    (the bot speaks for whoever its messages name, so it is never linked)."""
    return [{"key": r["sender_key"], "name": "You (this Telegram account)" if r["sender_key"] == "me" else r["sender"] or "Someone"}
            for r in conn.execute(
                """SELECT sender_key, sender FROM inbox i WHERE sender_key IS NOT NULL AND sender_key NOT LIKE 'person:%' AND sender_key != 'bot'
                   AND message_id = (SELECT MAX(message_id) FROM inbox WHERE sender_key = i.sender_key)
                   ORDER BY sender_key != 'me', sender""")]


def waiting(conn):
    """How much is waiting for you, for the Sync button's colour: count and the oldest one's time."""
    count, oldest = conn.execute(
        f"SELECT COUNT(*), MIN(sent_at) FROM inbox WHERE kind = 'note' AND status IN {WAITING}").fetchone()
    return {"count": count, "oldest": oldest}


def listing(conn):
    people = linked(conn)

    def shape(r):
        out = dict(r)
        out["proposals"] = json.loads(r["proposals"]) if r["proposals"] else []
        out["audio"] = bool(r["audio"])
        out["bill"] = is_bill(r["mime"])
        # A text message keeps its text until the history goes; a voice note has none (Gemini's
        # transcript comes back for both, so it cannot tell them apart).
        out["voice"] = not out["bill"] and (bool(r["mime"]) or not r["text"])
        who = people.get(r["sender_key"])                # the Budgy person it is from
        out["person"], out["person_id"] = (who["name"], who["id"]) if who else (None, None)
        out["bot"] = r["sender_key"] == BOT
        sent = re.search(r"(?m)^Sent: (voice note|bill)$", r["text"] or "") if (r["sender_key"] or "").startswith(PHONE) else None
        if sent:                                          # from Budgy's app: its caption still says so once the file is cleared
            out["bill"], out["voice"] = sent[1] == "bill", sent[1] == "voice note"
            out["text"] = phone_said(r["text"])[1]        # without the name and time, which are shown anyway
        # What each approved proposal is now: edited since, or deleted (None).
        out["entries"] = [ledger.get_transaction(conn, p["txn_id"]) for p in out["proposals"] if p.get("txn_id")]
        out["reading"] = reading.get(r["id"])           # being read right now: by which model, since when
        return out
    rows = conn.execute("SELECT * FROM inbox ORDER BY message_id DESC LIMIT 200").fetchall()
    primary, fallback = ai.routes().values()
    meta = dict(conn.execute("SELECT key, value FROM meta WHERE key LIKE 'voice.%'").fetchall())
    return {
        "waiting": [shape(r) for r in rows if r["kind"] == "note" and r["status"] in WAITING][::-1],
        # Only what became entries; commands and notes dropped or with nothing saved stay out.
        "history": [h for h in (shape(r) for r in rows if r["kind"] == "note" and r["status"] == "done" and not r["forgotten_at"])
                    if any(p["state"] == "approved" for p in h["proposals"])],
        "telegram_problem": telegram.problem(),
        "reader_ready": bool(primary and ai.ready(primary["provider"])),
        "reader": primary and ai.label(primary),
        "fallback": fallback and ai.label(fallback),
        "running": _lock.locked(),
        "last_check": meta.get("voice.last_check"), "last_result": meta.get("voice.last_result"),
        "polling": polling, "poll_minutes": POLL_MINUTES,
        "voice_keep_days": health.prefs(conn)["voice_keep_days"], "history_keep_days": health.prefs(conn)["history_keep_days"],
    }


# ---------- commands asked in the chat ----------

def inr(paise):
    """₹ with Indian grouping: ₹1,23,456."""
    n = round(paise / 100)
    digits = str(abs(n))
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ("-" if n < 0 else "") + "₹" + ",".join(groups + [tail])


HELP = """Ask me:
/report – last month: total, top categories, biggest spends
/report this – the same for this month so far
/report 2026-09 – any month
/today – what is free to spend today"""


def answer(conn, text, today):
    words = text.split()
    command = words[0].lower().split("@")[0]
    if command == "/report":
        return report(conn, words[1] if len(words) > 1 else "last", today)
    if command == "/today":
        p = income.plan(conn, today.year, today.month, today=today)
        if not p["baseline_paise"]:
            return "No monthly income is set in Budgy yet, so there is no daily figure."
        left = p["today_left_paise"]
        return (f"Free to spend today: {inr(max(left, 0))}" + (f" (over by {inr(-left)})" if left < 0 else "")
                + f", {inr(p['spent_today_paise'])} spent so far.\n"
                + f"{inr(p['left_paise'])} left this month for {p['days_left']} days.")
    return HELP


def report(conn, which, today):
    which = which.lower()
    if which == "this":
        y, m = today.year, today.month
    elif which == "last":
        y, m = ledger.prev_month(today.year, today.month)
    else:
        try:
            y, m = (int(x) for x in db.clean_month(which).split("-"))
        except (ValidationError, ValueError):
            return f'"{which}" is not a month. ' + HELP
    s = ledger.month_summary(conn, y, m, today=today)
    title = date(y, m, 1).strftime("%B %Y")
    if not s["total_paise"]:
        return f"{title}: nothing spent was logged."
    # Fixed costs (rent, EMIs, SIPs) are their own line: ranking them with lunch tells nothing.
    everyday, prev_everyday = s["total_paise"] - s["fixed_paise"], s["prev_total_paise"] - s["prev_fixed_paise"]
    lines = [f"{title}: {inr(everyday)} everyday spending"]
    if prev_everyday:
        change = round((everyday - prev_everyday) * 100 / prev_everyday)
        lines[0] += f" ({'+' if change >= 0 else ''}{change}% on {date(*map(int, s['prev_month'].split('-')), 1):%B}"
        lines[0] += f" to day {s['prev_through_day']})" if (y, m) == (today.year, today.month) else ")"
    if s["fixed_paise"]:
        lines.append(f"Fixed costs: {inr(s['fixed_paise'])}")
    cats = [c for c in s["by_category"] if not c["fixed"]][:5]
    if cats:
        lines += ["", "Top categories:"]
        lines += [f"{i}. {c['name']} {inr(c['paise'])}" for i, c in enumerate(cats, 1)]
    biggest = sorted((t for t in s["transactions"] if t["kind"] == "expense" and t["status"] == "confirmed" and not t["fixed"]),
                     key=lambda t: -t["amount_paise"])[:3]
    if biggest:
        lines += ["", "Biggest spends:"]
        lines += [f"• {db.show_day(t['day'], year=False)} {t['category']} {inr(t['amount_paise'])}"
                  + (f" ({t['note']})" if t["note"] else "") for t in biggest]
    return "\n".join(lines)
