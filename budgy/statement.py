"""Bank statements: read one, set it beside what Spend has, and merge the two.

Works like resolving a merge. `read()` turns the PDF into rows with plain code (pypdfium2, on
this computer, no model) and refuses it unless every row follows from the balance before it and
the totals agree, so a misread row can never get through. `start()` keeps the rows as an open
review. `review()` pairs them with the entries on that account, worked out fresh each time:

  matched   the entry says the same; nothing to do
  conflict  the same day, but the amount or the account differs: the bank's (what happens unless
            you say otherwise), yours, both, or edit. The bank's goes on the bond or holding in
            Wealth too when that is where the entry came from
  new       only the bank has it: add it, link it to an entry, or leave it out
and the entries no row claims ("only in Budgy"): keep, move to another account, or delete.
Only the same day is ever paired by itself; an entry for the same amount a day or two off, or a
debt entry with the same person for any amount, is pointed out (`near`) and the row waits for a word.
Someone paying back more than is open never blocks a merge: the part beyond it (`extra`) becomes an
entry of its own, owed the other way, once the owner has said yes to the row.

Choices are kept with the review as they are made; nothing in Spend changes until `merge()`,
which writes everything or nothing. Merged rows stay, linked to their entries
(`statement_links`): a later statement that overlaps skips them, and what each payee turned out
to be is how the next statement's rows are filled in. The PDF is filed under Documents as it was
dropped (a locked one stays locked); its password is not kept.
"""

import base64
import itertools
import json
import re
from collections import Counter
from datetime import date, datetime, timedelta

from . import bonds, db, documents, income, ledger, snapshots, wealth
from .db import ValidationError

MAX_BYTES = 15 * 1024 * 1024
NEAR_DAYS = 2          # an entry this many days off is pointed out as maybe the same payment
NEAR_SHARE = 0.25      # and one whose amount is off by up to this much of the larger
ROW_CHOICES = ("mine", "bank", "edit", "add", "bond", "skip")
ENTRY_CHOICES = ("keep", "move", "delete")


# ---------- reading ----------

AMOUNT = r"(-|[\d,]+\.\d\d)"
ROW_START = re.compile(r"(?m)^(\d\d/\d\d/\d{4}) \d\d/\d\d/\d{4}[ \t]*$")
ROW_END = re.compile(rf"{AMOUNT}\s+{AMOUNT}\s+{AMOUNT}\s+([\d,]+\.\d\d)(CR|DR)?\s*$")
TOTALS = re.compile(r"([\d,]+\.\d\d)(CR|DR)?\s+(\d+)\s+(\d+)\s+([\d,]+\.\d\d)\s+([\d,]+\.\d\d)\s+([\d,]+\.\d\d)(CR|DR)?")
UPI = re.compile(r"UPI/(?:DR|CR)/(\d+)/([^/]*)/\s*([^/]*)/([^/]*)")


class Locked(Exception):
    """The PDF wants a password (or another one)."""


def pdf_text(raw, password=None, pages=None):
    """The text of a PDF (of its first `pages`)."""
    import pypdfium2 as pdfium   # only when a statement is read
    try:
        pdf = pdfium.PdfDocument(raw, password=password or None)
    except pdfium.PdfiumError as err:
        if "password" in str(err).lower():
            raise Locked from None
        raise ValidationError("That PDF could not be opened. Download the statement again and retry.") from None
    try:
        return "\n".join(page.get_textpage().get_text_range() for page in itertools.islice(pdf, pages)).replace("\r", "")
    finally:
        pdf.close()


def _paise(text):
    return 0 if text == "-" else round(float(text.replace(",", "")) * 100)


def _iso(dmy):
    return "-".join(reversed(re.split(r"[/-]", dmy)))


def _payee(raw):
    """(payee, handle, reference) from a row's description, line breaks and all."""
    upi = UPI.search(raw)
    if upi:
        ref, name, _, handle = upi.groups()
        # SBI cuts names at 8 characters and then wraps them: a break inside 8 was a space.
        if "\n" in name:
            name = name.replace("\n", " ") if len(name.strip()) <= 8 else name.replace("\n", "")
        return name.strip() or "UPI", handle.replace("\n", "").strip().lower(), f"UPI{ref}"
    flat = " ".join(raw.split())
    if "ATM" in flat.split()[:3]:
        ref = re.search(r"\b(\d{9,})\b", flat)
        return "ATM", "", f"ATM{ref[1]}" if ref else ""
    tail = re.split(r"\s\d{10,}\s", flat + " ")[0]             # the bank's own number and branch follow
    if "*" in tail:                                            # NEFT*bank*reference*who
        parts = tail.split("*")
        return parts[-1].strip(), "", parts[-2].replace(" ", "")
    sent = re.search(r"\bOF (.+?)(?: AT \d+.*)?$", flat)
    name = sent[1] if sent else re.sub(r"^(WDL|DEP) TFR\s*|^(CASH|CHEQUE) ", "", tail)
    return (name or flat)[:40].strip() or "Bank", "", ""


def parse(text):
    """The statement in `text`: {bank, number, first, last, opening_paise, closing_paise, rows}."""
    if "STATEMENT OF ACCOUNT" not in text or not re.search(r"State Bank of India|sbi\.co\.in", text):
        raise ValidationError("This does not read as an SBI account statement. Download the account statement PDF from SBI's app or net banking.")
    period = re.search(r"Statement From\s*:\s*(\d\d-\d\d-\d{4})\s+to\s+(\d\d-\d\d-\d{4})", text, re.I)
    # The header's labels and values come out apart; its 11-digit numbers are the customer's, then the account's.
    numbers = re.findall(r"(?m)^(\d{11})$", text)
    start, end = text.find("STATEMENT OF ACCOUNT"), text.find("Statement Summary")
    totals = TOTALS.search(text, end) if end > start else None
    if not period or not totals:
        raise ValidationError("The statement's period or totals are missing, so its rows could not be checked. Download it again.")

    def balance(amount, side):
        return -_paise(amount) if side == "DR" else _paise(amount)

    body = re.sub(r"\n(Page no\.\s*\d+|Balance)[ \t]*(?=\n)", "", text[start:end])
    pieces = ROW_START.split(body)
    opening, closing = balance(totals[1], totals[2]), balance(totals[7], totals[8])
    rows, running = [], opening
    for day, chunk in zip(pieces[1::2], pieces[2::2]):
        chunk = chunk.strip()
        found = ROW_END.search(chunk)
        if not found:
            raise ValidationError(f"The row of {db.show_day(_iso(day))} after balance {ledger._inr(running)} could not be read, so nothing was taken in.")
        amount = _paise(found[3]) - _paise(found[2])
        running += amount
        if not amount or running != balance(found[4], found[5]):
            raise ValidationError(f"The balance does not add up at {db.show_day(_iso(day))} ({ledger._inr(abs(amount))}), so nothing was taken in.")
        raw = chunk[:found.start()].strip()
        payee, handle, ref = _payee(raw)
        rows.append({"day": _iso(day), "amount_paise": amount, "balance_paise": running, "payee": payee,
                     "handle": handle, "ref": ref, "text": " ".join(raw.split())})
    debits, credits = [-r["amount_paise"] for r in rows if r["amount_paise"] < 0], [r["amount_paise"] for r in rows if r["amount_paise"] > 0]
    if (running, len(debits), len(credits), sum(debits), sum(credits)) != (
            closing, int(totals[3]), int(totals[4]), _paise(totals[5]), _paise(totals[6])):
        raise ValidationError("The rows do not add up to the statement's own totals, so nothing was taken in.")
    return {"bank": "SBI", "number": numbers[1][-4:] if len(numbers) > 1 else "", "first": _iso(period[1]), "last": _iso(period[2]),
            "opening_paise": opening, "closing_paise": closing, "rows": rows}


# ---------- an open review ----------

def _key(r):
    """What tells a row from every other on its account, the same in any statement that has it."""
    return f"{r['day']}|{r['amount_paise']}|{r['ref'] or r['balance_paise']}"


def open_file(conn, data):
    """A dropped statement (`file` base64, `name`, `password`, `account_id`) becomes the open
    review; {"locked": True} when the PDF wants a password."""
    data = db.as_object(data)
    try:
        raw = base64.b64decode(str(data.get("file") or ""), validate=True)
    except ValueError:
        raise ValidationError("The file could not be read; choose it again.")
    if not raw.startswith(b"%PDF"):
        raise ValidationError("Drop the statement as a PDF.")
    if len(raw) > MAX_BYTES:
        raise ValidationError("That PDF is over 15 MB; a statement is far smaller. Check it is the right file.")
    password = str(data.get("password") or "")
    try:
        text = pdf_text(raw, password)
    except Locked:
        return {"locked": True, "wrong": bool(password)}
    return start(conn, parse(text), data.get("account_id"), str(data.get("name") or "")[:200], raw)


def start(conn, parsed, account_id=None, filename="", pdf=None):
    """Keep a read statement as the open review, in place of any not merged yet, and its PDF as a document."""
    # The bank's account number (its last four digits) settles the account once one was merged.
    known = parsed["number"] and conn.execute(
        "SELECT account_id FROM statements WHERE number = ? AND merged_at IS NOT NULL ORDER BY id DESC LIMIT 1",
        (parsed["number"],)).fetchone()
    account_id = known["account_id"] if known else db.clean_ref(conn, "accounts", account_id, "Choose which account this statement is for.")
    done = {r["key"] for r in conn.execute(
        "SELECT r.key FROM statement_rows r JOIN statements s ON s.id = r.statement_id WHERE s.account_id = ? AND s.merged_at IS NOT NULL",
        (account_id,))}
    fresh = [r for r in parsed["rows"] if _key(r) not in done]
    if not fresh:
        raise ValidationError("Every row of this statement was merged before; there is nothing new in it.")
    # Budgy as it was before this statement, to go back to if the merge turns out wrong.
    account = conn.execute("SELECT name FROM accounts WHERE id = ?", (account_id,)).fetchone()
    snapshots.take(conn, "statement", f"{account['name']}, {db.show_day(parsed['first'], year=False)} to {db.show_day(parsed['last'])}")
    with conn:
        replaced = [r["document_id"] for r in conn.execute("SELECT document_id FROM statements WHERE merged_at IS NULL")]
        conn.execute("DELETE FROM statements WHERE merged_at IS NULL")
        sid = conn.execute(
            """INSERT INTO statements (account_id, bank, number, first, last, opening_paise, closing_paise, filename, seen, added_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (account_id, parsed["bank"], parsed["number"], parsed["first"], parsed["last"], parsed["opening_paise"],
             parsed["closing_paise"], filename, len(parsed["rows"]) - len(fresh), _now())).lastrowid
        conn.executemany(
            """INSERT INTO statement_rows (statement_id, key, day, amount_paise, balance_paise, payee, handle, text)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            [(sid, _key(r), r["day"], r["amount_paise"], r["balance_paise"], r["payee"], r["handle"], r["text"]) for r in fresh])
    for doc_id in filter(None, replaced):
        documents.delete(conn, doc_id)
    if pdf:
        account = conn.execute("SELECT name, person_id FROM accounts WHERE id = ?", (account_id,)).fetchone()
        doc = documents.add(conn, {
            "title": f"{account['name']}, {db.show_day(parsed['first'], year=False)} to {db.show_day(parsed['last'])}"[:80], "kind": "statement",
            "day": parsed["last"], "person_id": account["person_id"],
            "filename": filename if filename.lower().endswith(".pdf") else "statement.pdf"}, pdf)
        with conn:
            conn.execute("UPDATE statements SET document_id = ? WHERE id = ?", (doc["id"], sid))
    return {"id": sid}


def _now():
    return datetime.now().isoformat(timespec="seconds")


def discard(conn, statement_id):
    """Drop the open review, and the PDF filed with it."""
    row = conn.execute("SELECT document_id FROM statements WHERE id = ? AND merged_at IS NULL", (statement_id,)).fetchone()
    if not row:
        return False
    with conn:
        conn.execute("DELETE FROM statements WHERE id = ?", (statement_id,))
    if row["document_id"]:
        documents.delete(conn, row["document_id"])
    snapshots.drop_open("statement")          # nothing was merged: nothing to go back from
    return True


# ---------- pairing rows with entries ----------

def _effect(t, account_id):
    """What an entry does to the account's balance."""
    if t["kind"] == "transfer" and t["to_account_id"] == account_id:
        return t["amount_paise"]
    if t["account_id"] != account_id:
        return 0
    return t["amount_paise"] if t["kind"] in ledger.MONEY_IN else -t["amount_paise"]


def _apart(a, b):
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)


def _shift(day, days):
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def _who(r):
    """Rows with the same payee and handle are the same shop or person."""
    return f"{r['payee'].casefold()}|{r['handle']}"


def _past(conn, account_id):
    """{payee: [entries its merged rows became]} on this account."""
    out = {}
    for r in conn.execute(
        """SELECT r.payee, r.handle, t.kind, t.category_id, t.note, t.person, t.to_account_id FROM statement_rows r
           JOIN statements s ON s.id = r.statement_id JOIN statement_links l ON l.row_id = r.id
           JOIN transactions t ON t.id = l.transaction_id
           WHERE s.account_id = ? AND s.merged_at IS NOT NULL ORDER BY r.id DESC LIMIT 2000""", (account_id,)):
        out.setdefault(_who(r), []).append(dict(r))
    return out


def _usual(entries):
    """The category most of a payee's spending went under, when it is more than half of it."""
    votes = Counter(t["category_id"] for t in entries if t["kind"] == "expense" and t["category_id"])
    if not votes:
        return None
    top, n = votes.most_common(1)[0]
    return top if n * 2 > sum(votes.values()) else None


def _made_in_wealth(t):
    return t["source"] in ("bond", "holding")


def _pair(rows, entries, account_id, past):
    """{row id: (state, [entry ids], why)} for the rows an entry was found for, all on the row's own
    day, and {row id: entry id} for those left with the same amount (or the same person's debt entry,
    whatever its amount) a day or two off. `entries`
    are the owner's, on any account of theirs, not yet claimed by an earlier statement."""
    here = [t for t in entries if _effect(t, account_id)]
    free = {t["id"]: t for t in here}
    out = {}

    def claim(r, state, found, why=""):
        out[r["id"]] = (state, [t["id"] for t in found], why)
        for t in found:
            free.pop(t["id"], None)

    # What each payee is, from past merges and from this statement's own same-day, same-amount pairs.
    seen = {who: list(ts) for who, ts in past.items()}
    by_sum = {}
    for t in here:
        by_sum.setdefault((t["day"], _effect(t, account_id)), []).append(t)
    for r in rows:
        twins = by_sum.get((r["day"], r["amount_paise"]), [])
        if len({t["category_id"] for t in twins}) == 1:
            seen.setdefault(_who(r), []).append(twins[0])
    usual = {who: _usual(ts) for who, ts in seen.items()}

    def with_them(r, t):
        return t["kind"] in ledger.DEBT_KINDS and _same_person(r["payee"], t["person"] or "")

    def fits(r, t):
        """1: the category this payee usually is, or the person of a debt entry, -1: another
        category, 0: cannot say."""
        if with_them(r, t):
            return 1
        want = usual.get(_who(r))
        if not want or t["kind"] != "expense":
            return 0
        return 1 if t["category_id"] == want else -1

    def best(candidates):
        """Claim the closest pairs first; each row and entry once."""
        for _, rid, _, r, t, state, why in sorted(candidates, key=lambda c: c[:3]):
            if rid not in out and t["id"] in free:
                claim(r, state, [t], why)

    left = lambda: [r for r in rows if r["id"] not in out]
    # 1. The same day and amount, unless the payee is usually something else.
    best([(-fits(r, t), r["id"], t["id"], r, t, "matched", "") for r in left() for t in free.values()
          if t["day"] == r["day"] and _effect(t, account_id) == r["amount_paise"] and fits(r, t) >= 0])
    # 2. One payment, several entries that day (a split bill, interest and principal).
    for r in left():
        pool = [t for t in free.values() if t["day"] == r["day"] and _effect(t, account_id) * r["amount_paise"] > 0 and fits(r, t) >= 0]
        if len(pool) > 12:
            continue
        sums = [(abs(sum(_effect(t, account_id) for t in some) - r["amount_paise"]), n, some)
                for n in (2, 3) for some in itertools.combinations(pool, n)]
        off, _, some = min(sums, key=lambda s: s[:2], default=(None, 0, ()))
        if off == 0:
            claim(r, "matched", some)
        elif off is not None and off <= 100 and all(t["source"] == "bond" for t in some):
            claim(r, "conflict", some, "amount")
    # 3. One entry, several payments to the same payee that day.
    groups = {}
    for r in left():
        groups.setdefault((r["day"], _who(r)), []).append(r)
    for (day, _), some in groups.items():
        for n in range(len(some), 1, -1):
            for part in itertools.combinations(some[:8], n):
                hit = next((t for t in free.values() if t["day"] == day and fits(part[0], t) >= 0
                            and _effect(t, account_id) == sum(r["amount_paise"] for r in part)), None)
                if hit and not any(r["id"] in out for r in part):
                    for r in part:
                        claim(r, "matched", [hit])
    # 4. Nearly the same: the amount or the account differs.
    near = []
    for r in left():
        for t in entries:
            if t["day"] != r["day"] or (t["id"] not in free and _effect(t, account_id)):
                continue
            if t["account_id"] != account_id and t["kind"] != "transfer":
                # Logged on another account of theirs, the same day and amount.
                sign = 1 if t["kind"] in ledger.MONEY_IN else -1
                if sign * t["amount_paise"] == r["amount_paise"] and fits(r, t) > 0:
                    free[t["id"]] = t
                    near.append((6, r["id"], t["id"], r, t, "conflict", "account"))
                continue
            mine = _effect(t, account_id)
            if mine * r["amount_paise"] <= 0:
                continue
            off = abs(mine - r["amount_paise"]) / max(abs(mine), abs(r["amount_paise"]))
            fit = fits(r, t)
            if fit < 0:
                continue
            if off <= NEAR_SHARE or (fit > 0 and off <= 0.7):
                near.append((1 + off * 4 - fit, r["id"], t["id"], r, t, "conflict", "amount"))
    best(near)
    # 5. Another day, the same amount or the same person: never paired, only pointed out.
    maybe = []
    for r in left():
        for t in free.values():
            mine, apart, fit = _effect(t, account_id), _apart(r["day"], t["day"]), fits(r, t)
            if not apart or apart > (NEAR_DAYS if fit else 1) or fit < 0 or mine * r["amount_paise"] <= 0:
                continue
            if mine == r["amount_paise"] or with_them(r, t):
                maybe.append((mine != r["amount_paise"], apart * 2 - fit, r["id"], t["id"]))
    maybe.sort()
    nearby = {}
    for _, _, rid, tid in maybe:
        if rid not in nearby and tid not in nearby.values():
            nearby[rid] = tid
    return out, nearby


# ---------- filling in what only the bank has ----------

def _same_person(payee, name):
    """Deva and DEVAPRAS, Adrija and ADRIJA S: one starts with the other."""
    a, b = (re.sub(r"[^a-z]", "", s.casefold()) for s in (payee, name))
    return min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a))


def _title(payee):
    return payee if any(c.islower() for c in payee) and not payee.islower() else payee.title()


class _Fill:
    """Works out what a row only the bank has most likely is."""

    def __init__(self, conn, account, rows, past):
        self.conn, self.account, self.past = conn, account, past
        self.people = [p for p in db.people(conn) if p["id"] != account["person_id"]]
        self.accounts = ledger.accounts(conn)
        self.debtors = ledger.debt_people(conn)
        self.open = ledger.debts(conn)
        self.bonds = [dict(b) for b in conn.execute(
            """SELECT b.id, b.name, b.invested_paise, b.bought FROM bonds b JOIN holdings h ON h.id = b.holding_id
               WHERE h.person_id = ? AND b.purchase_entry_id IS NULL AND b.paid_from IS NULL""", (account["person_id"],))]
        self.places = [r["name"] for r in conn.execute("SELECT name FROM places WHERE person_id = ?", (account["person_id"],))]
        # A person's UPI handle shows under different names; a shop's counter code is cut short and shared.
        self.names = {}
        for r in rows:
            if r["handle"] and not re.match(r"gpay-|paytm|pkt-|mswipe", r["handle"]):
                self.names.setdefault(r["handle"], set()).add(r["payee"])

    def __call__(self, r):
        """{entry, ready, why}: `entry` as the form takes it; `ready` when it can be added as it is."""
        out = r["amount_paise"] < 0
        entry = {"kind": "expense" if out else "income", "amount": abs(r["amount_paise"]) / 100, "day": r["day"],
                 "account_id": self.account["id"], "to_account_id": None, "category_id": None, "person": "",
                 "note": _title(r["payee"]), "tags": []}
        names = {r["payee"]} | self.names.get(r["handle"], set())
        done = lambda why, ready=True, **more: {"entry": {**entry, **more}, "ready": ready, "why": why}

        if out:
            bond = next((b for b in self.bonds if b["invested_paise"] == -r["amount_paise"] and _apart(b["bought"], r["day"]) <= 5), None)
            if bond:
                return {**done(f"What {bond['name']} cost"), "bond": {"id": bond["id"], "name": bond["name"]}}
        cash = next((a for a in self.accounts if a["kind"] == "cash" and a["person_id"] == self.account["person_id"]), None)
        if r["payee"] == "ATM" and out and cash:
            return done("Cash taken out", kind="transfer", to_account_id=cash["id"], note="")
        other = next((p for p in self.people if any(_same_person(n, p["name"]) for n in names)), None)
        if other:
            theirs = [a for a in self.accounts if a["person_id"] == other["id"]]
            to = next((a for a in theirs if a["id"] == other["default_account_id"]), theirs[0] if theirs else None)
            if to:
                ends = (self.account["id"], to["id"]) if out else (to["id"], self.account["id"])
                return done(f"{'To' if out else 'From'} {other['name']}", kind="transfer", account_id=ends[0], to_account_id=ends[1], note="")
        owed = next((d for d in self.debtors if any(_same_person(n, d) for n in names)), None)
        if owed:
            # Paying back what is open is sure enough; anything else with them is asked.
            way = "borrowed" if out else "lent"
            left = sum(d["left_paise"] for d in self.open if d["kind"] == way and d["person"].lower() == owed.lower()
                       and d["owner_id"] == self.account["person_id"])
            if out and not left:
                return done(f"Is this {owed}, and what was it for?", ready=False, kind="lent", person=owed, note="")
            return done(f"Did {'you pay ' + owed if out else owed + ' pay you'} back? {ledger._inr(left)} is open with them",
                        ready=abs(r["amount_paise"]) <= left, kind="returned" if out else "repaid", person=owed, note="")
        before = self.past.get(_who(r), [])
        category = _usual(before) if out else None
        if category:
            return done("As before with this payee", category_id=category)
        first = lambda name: (name.casefold().split() or [""])[0]
        place = next((p for p in self.places if len(first(p)) >= 4 and first(p) == first(r["payee"])), None)
        if place:
            return done(f"{place} is one of your places in Wealth", ready=False, kind="to_wealth" if out else "from_wealth", note=place)
        if not out:
            line = self._salary(r)
            if line:
                category = self.conn.execute("SELECT id FROM categories WHERE person_id = ? AND kind = 'income' AND name IN (?, 'Salary') ORDER BY name != ?",
                                             (self.account["person_id"], line["label"], line["label"])).fetchone()
                said = f"; Plan has {ledger._inr(line['actual_paise'])}" if line["actual_paise"] not in (None, r["amount_paise"]) else ""
                return done(f"Looks like {line['label']}{said}", ready=False, category_id=category and category["id"],
                            note=line["label"], income_id=line["id"])
            return done("What was this?", ready=False)
        return done("Pick a category", ready=False)

    def _salary(self, r):
        """The income line a credit is likely for: about its size, near payday, not logged yet."""
        for line in income.incomes_for(self.conn, r["day"][:7], self.account["person_id"]):
            if not line["transaction_id"] and r["amount_paise"] >= 0.6 * line["expected_paise"] and r["amount_paise"] <= 2 * line["expected_paise"] \
                    and _apart(r["day"], income._payday_in(r["day"][:7], line["payday"]).isoformat()) <= 7:
                return line
        return None


# ---------- the review ----------

def _claimable(conn, statement, account):
    """The owner's entries, on any account, in the statement's months (and a little around it) that no
    merged statement has claimed: this account's own, or for an entry on another account, any."""
    rows = conn.execute(
        ledger._SELECT + """ WHERE t.status = 'confirmed' AND t.day BETWEEN ? AND ?
            AND (a.person_id = ? OR a2.person_id = ?)
            AND NOT EXISTS (SELECT 1 FROM statement_links l JOIN statement_rows r ON r.id = l.row_id
                            JOIN statements s ON s.id = r.statement_id WHERE l.transaction_id = t.id
                            AND (s.account_id = ? OR (t.kind != 'transfer' AND t.account_id != ?)))
            ORDER BY t.day, t.id""",
        (min(_shift(statement["first"], -NEAR_DAYS), statement["first"][:7] + "-01"),
         max(_shift(statement["last"], NEAR_DAYS), statement["last"][:7] + "-31"),
         account["person_id"], account["person_id"], account["id"], account["id"])).fetchall()
    return ledger._with_tags(conn, rows)


def _default(r, ids):
    """What happens to a row when nothing was chosen; None asks for a choice. The bank has the last
    word, but for an entry on another account: that one may be another payment."""
    fill = r["fill"]
    if r["state"] == "matched":
        return {"do": "mine", "entries": ids}
    if r["state"] == "conflict" and r["why"] != "account" and not r["stuck"]:
        return {"do": "bank", "entries": ids}
    if r["state"] == "new" and fill["ready"] and not r["near"]:
        return {"do": "bond", "bond_id": fill["bond"]["id"]} if "bond" in fill else {"do": "add", "entry": fill["entry"]}
    return None


def _take_bank(conn, entries, r, account_id, check=False):
    """Make entries say what the bank does, and the bond or holding that made them. With `check`
    nothing is written: only whether it could be."""
    paise, day = abs(r["amount_paise"]), r["day"]
    for t in entries:
        if (_effect(t, account_id) or (1 if t["kind"] in ledger.MONEY_IN else -1)) * r["amount_paise"] < 0:
            raise ValidationError("That entry goes the other way; edit it instead.")
    if all(t["source"] == "bond" for t in entries):
        return bonds.take_bank(conn, [t["id"] for t in entries], paise, day, account_id, check)
    if len(entries) > 1:
        raise ValidationError("The bank's figure can only go on one entry; change these in Spend instead.")
    t = entries[0]
    if t["source"] == "holding":
        return wealth.take_bank(conn, t, paise, day, account_id, check)
    if not check:
        ledger._write(conn, t["id"], ledger._clean_transaction(conn, {
            **_as_data(t), "amount": paise / 100, "day": day, **({} if t["kind"] == "transfer" else {"account_id": account_id})}, t["id"]))


def _load(conn, statement_id):
    s = conn.execute("""SELECT s.*, a.name AS account, a.person_id, p.name AS person FROM statements s
                        JOIN accounts a ON a.id = s.account_id LEFT JOIN people p ON p.id = a.person_id
                        WHERE s.id = ? AND s.merged_at IS NULL""", (statement_id,)).fetchone()
    return dict(s) if s else None


def review(conn, statement_id):
    """The open review: each row with its state, what was found or filled in and the choice in
    force, the entries only Budgy has, and where the balance ends up."""
    s = _load(conn, statement_id)
    if not s:
        return None
    account = {"id": s["account_id"], "person_id": s["person_id"]}
    saved = json.loads(s.pop("choices") or "{}")
    chosen, chosen_entries = saved.get("rows", {}), saved.get("entries", {})
    rows = [dict(r) for r in conn.execute("SELECT * FROM statement_rows WHERE statement_id = ? ORDER BY id", (statement_id,))]
    entries = _claimable(conn, s, account)
    by_id = {t["id"]: t for t in entries}
    past = _past(conn, s["account_id"])

    def standing(c):
        """A saved choice whose entries are all still there."""
        return c if c and all(i in by_id for i in c.get("entries", [])) else None

    # Rows decided by hand keep their entries out of the pairing of the rest, and teach it.
    choices = {r["id"]: standing(chosen.get(str(r["id"]))) for r in rows}
    learned = {who: list(ts) for who, ts in past.items()}
    paired, taken = {}, set()
    for r in rows:
        c = choices[r["id"]]
        if not c:
            continue
        ids = c.get("entries", [])
        taken.update(ids)
        ts = [by_id[i] for i in ids]
        if ids:
            same = sum(_effect(t, s["account_id"]) for t in ts) == r["amount_paise"] and all(t["day"] == r["day"] for t in ts)
            paired[r["id"]] = ("matched" if same else "conflict", ids, "")
        said = c.get("entry") or (ts[0] if len(ts) == 1 else None)
        if said and said.get("category_id"):
            learned.setdefault(_who(r), []).append({"kind": said["kind"], "category_id": int(said["category_id"])})
    found, nearby = _pair([r for r in rows if not choices[r["id"]]], [t for t in entries if t["id"] not in taken], s["account_id"], learned)
    paired.update(found)
    # This statement's own pairs teach its other rows too.
    for r in rows:
        state, ids, _ = paired.get(r["id"], ("new", [], ""))
        if not choices[r["id"]] and state == "matched" and len(ids) == 1:
            learned.setdefault(_who(r), []).append(by_id[ids[0]])
    fill = _Fill(conn, account, rows, learned)

    claimed = Counter()
    for r in rows:
        state, ids, why = paired.get(r["id"], ("new", [], ""))
        r["state"], r["entries"], r["why"] = state, [by_id[i] for i in ids], why
        r["fill"], r["near"], r["stuck"], r["blocked"] = fill(r), nearby.get(r["id"]), "", False
        if state == "conflict":
            try:
                _take_bank(conn, r["entries"], r, s["account_id"], check=True)
            except ValidationError as err:
                r["stuck"], r["blocked"] = str(err), True        # why the bank's cannot be taken
        r["chosen"] = bool(choices[r["id"]])
        r["choice"] = choices[r["id"]] or _default(r, ids)
        claimed.update(ids)

    only = []
    for t in entries:
        if not _effect(t, s["account_id"]) or t["id"] in claimed or not s["first"] <= t["day"] <= s["last"]:
            continue
        twin = next((o for o in entries if o["id"] != t["id"] and all(o[k] == t[k] for k in (
            "day", "amount_paise", "kind", "account_id", "category_id", "person", "note"))), None)
        only.append({**t, "twin": bool(twin), "choice": chosen_entries.get(str(t["id"])) or {"do": "keep"}})

    # Paid back more than is open with that person: the rest is owed the other way, but only on a yes.
    extra = _extra(conn, rows, only)
    for r in rows:
        r["extra"] = extra.get(r["id"])
        if r["extra"] and not r["chosen"]:
            r["choice"], x = None, r["extra"]
            r["stuck"] = (f"{x['person']} paid {ledger._inr(x['paise'])} more than you lent" if x["kind"] == "borrowed"
                          else f"{ledger._inr(x['paise'])} more than you owe {x['person']}")
            r["extra"] = None

    now = next((b["balance_paise"] for b in ledger.balances(conn, s["last"]) if b["id"] == s["account_id"]), 0)
    newer = conn.execute("SELECT 1 FROM statements WHERE account_id = ? AND merged_at IS NOT NULL AND last > ?",
                         (s["account_id"], s["last"])).fetchone()
    # What else a row could be paired with by hand: entries outside the statement's days, and those on
    # other accounts (cash, a wallet) that may really have been paid from this one.
    around = [t for t in entries if t["id"] not in claimed and (not s["first"] <= t["day"] <= s["last"] if _effect(t, s["account_id"])
                                                                else t["kind"] != "transfer" and t["account_id"] != s["account_id"])]
    s.update(rows=rows, only=only, around=around, unresolved=sum(1 for r in rows if not r["choice"]), now_paise=now,
             after_paise=now + sum(_change(r, by_id, s["account_id"]) for r in rows)
             - sum(_effect(t, s["account_id"]) for t in only if t["choice"]["do"] != "keep"),
             newer=bool(newer))
    return s


def _extra(conn, rows, only):
    """The part of each row's pay-back beyond what is open with that person, which
    `ledger.check_pools` would refuse: {row id: {paise, kind, person}}, `kind` being the entry it
    becomes instead (they paid too much: borrowed, you owe it; you did: lent). Worked out on paper,
    nothing written."""
    owners = {a["id"]: a["person_id"] for a in ledger.accounts(conn)}

    def part(t):
        """(pool, 0 for lent / borrowed or 1 for paid back, paise), or None for a non-debt entry."""
        if t.get("kind") not in ledger.DEBT_KINDS or not str(t.get("person") or "").strip() or not t.get("account_id"):
            return None
        way = "lent" if t["kind"] in ("lent", "repaid") else "borrowed"
        return (t["person"].strip().lower(), way, owners.get(int(t["account_id"]))), int(t["kind"] in ledger.BACK), t["amount_paise"]

    pools, names, grew = {}, {}, {}
    def add(t, sign=1, row=None):
        p = part(t)
        if not p:
            return
        key, back, paise = p
        pools.setdefault(key, [0, 0])[back] += sign * paise
        names.setdefault(key, t["person"].strip())
        if row is not None and back and sign * paise > 0:
            grew.setdefault(key, []).append((row, sign * paise))

    for t in conn.execute(f"""SELECT t.kind, t.person, t.account_id, t.amount_paise FROM transactions t
                              WHERE t.kind IN {ledger.DEBT_KINDS} AND t.status = 'confirmed'"""):
        add(dict(t))
    for r in rows:
        c = r["choice"] or {}
        if c.get("do") == "add":
            try:
                add({**c["entry"], "amount_paise": db.to_paise(c["entry"].get("amount"))}, row=r["id"])
            except (ValidationError, ValueError):
                pass
        elif c.get("do") == "edit" and r["entries"]:
            t = r["entries"][0]
            add(t, -1)
            try:
                add({**t, **c["entry"], "amount_paise": db.to_paise(c["entry"].get("amount"))}, row=r["id"])
            except (ValidationError, ValueError):
                pass
        elif c.get("do") == "bank" and len(r["entries"]) == 1:
            t = r["entries"][0]
            add(t, -1)
            add({**t, "amount_paise": abs(r["amount_paise"])}, row=r["id"] if abs(r["amount_paise"]) > t["amount_paise"] else None)
    for t in only:
        if t["choice"]["do"] == "delete":
            add(t, -1)

    out = {}
    for key, (owed, back) in pools.items():
        over = back - owed
        for row, paise in reversed(grew.get(key, [])):       # the latest payment is the one too many
            if over <= 0:
                break
            out[row] = {"paise": min(over, paise), "kind": "borrowed" if key[1] == "lent" else "lent", "person": names[key]}
            over -= paise
    return out


def _parts(entry, extra):
    """An entry as the form sends it, and the part beyond what was open as one of its own."""
    if not extra:
        return [entry]
    main = db.to_paise(entry.get("amount")) - extra["paise"]
    rest = {**entry, "kind": extra["kind"], "amount": extra["paise"] / 100, "note": entry.get("note") or "Paid back more than was open"}
    return ([{**entry, "amount": main / 100}] if main else []) + [rest]


def _change(r, by_id, account_id):
    """What a row's choice adds to the account's balance."""
    c = r["choice"]
    if not c or c["do"] in ("mine", "skip"):
        return 0
    if c["do"] == "bond":
        return r["amount_paise"]
    if c["do"] == "bank":
        return r["amount_paise"] - sum(_effect(by_id[i], account_id) for i in c["entries"])
    e = c["entry"]
    num = lambda v: int(v) if v not in (None, "") else None
    try:
        new = _effect({"kind": e.get("kind"), "account_id": num(e.get("account_id")), "to_account_id": num(e.get("to_account_id")),
                       "amount_paise": db.to_paise(e.get("amount"))}, account_id)
    except (ValidationError, ValueError):
        return 0
    return new - (_effect(by_id[c["entries"][0]], account_id) if c["do"] == "edit" else 0)


def choose(conn, statement_id, data):
    """Keep choices: {rows: {row id: choice or null}, entries: {entry id: choice}}.
    Each is checked as it is made. Returns the review as it now stands."""
    s = _load(conn, statement_id)
    if not s:
        return None
    data = db.as_object(data)
    saved = json.loads(s["choices"] or "{}")
    rows, entries = saved.setdefault("rows", {}), saved.setdefault("entries", {})
    known = {str(r["id"]): dict(r) for r in conn.execute("SELECT id, day, amount_paise FROM statement_rows WHERE statement_id = ?", (statement_id,))}
    for rid, c in db.as_object(data.get("rows") or {}).items():
        if rid not in known:
            raise ValidationError("That row is not in this statement; reload and try again.")
        if c is None:
            rows.pop(rid, None)
        else:
            rows[rid] = _clean_choice(conn, s, known[rid], db.as_object(c))
    for tid, c in db.as_object(data.get("entries") or {}).items():
        t = ledger.get_transaction(conn, db.clean_ref(conn, "transactions", tid, "That entry no longer exists."))
        entries[str(t["id"])] = _clean_entry_choice(conn, s, t, db.as_object(c))
    with conn:
        conn.execute("UPDATE statements SET choices = ? WHERE id = ?", (json.dumps(saved), statement_id))
    return review(conn, statement_id)


def _clean_choice(conn, s, r, c):
    do = db.clean_choice(c.get("do"), ROW_CHOICES, "That is not a way to resolve a row.")
    out = {"do": do}
    if do in ("mine", "bank", "edit"):
        ids = c.get("entries")
        if not isinstance(ids, list) or not ids:
            raise ValidationError("Choose which entry this row is.")
        out["entries"] = [db.clean_ref(conn, "transactions", i, "That entry no longer exists.") for i in ids]
        found = [ledger.get_transaction(conn, i) for i in out["entries"]]
        if do == "bank":
            _take_bank(conn, found, r, s["account_id"], check=True)
        if do == "edit" and (len(found) > 1 or _made_in_wealth(found[0])):
            raise ValidationError("This one is changed in Wealth; use the bank's figure or keep yours.")
    if do in ("add", "edit"):
        out["entry"] = _clean_entry(conn, s, r["amount_paise"], db.as_object(c.get("entry")), editing=out.get("entries", [None])[0])
    if do == "bond":
        out["bond_id"] = db.clean_ref(conn, "bonds", c.get("bond_id"), "That bond no longer exists.")
    return out


def _clean_entry(conn, s, amount, e, editing=None):
    """An entry for a row, as the form sends it, refused if it could not be saved or would not
    put the bank's amount through the account."""
    t = ledger._clean_transaction(conn, {**e, "source": "statement"}, editing)
    if _effect(t, s["account_id"]) != amount:
        raise ValidationError(f"The bank says {ledger._inr(abs(amount))} {'came into' if amount > 0 else 'left'} {s['account']}; "
                              "the entry has to say the same. Add any other part of it in Spend.")
    keep = {k: e[k] for k in ("kind", "amount", "day", "account_id", "to_account_id", "category_id", "person", "note", "tags", "links") if k in e}
    if e.get("income_id") and t["kind"] == "income":
        keep["income_id"] = db.clean_ref(conn, "incomes", e["income_id"], "That income line no longer exists.")
    return keep


def _clean_entry_choice(conn, s, t, c):
    do = db.clean_choice(c.get("do"), ENTRY_CHOICES, "Keep it, move it or delete it.")
    if do == "keep":
        return {"do": do}
    if t["source"] == "bond":
        raise ValidationError(ledger.BOND_MADE)
    if do == "delete":
        return {"do": do}
    if t["kind"] == "transfer" or t["source"] == "holding":
        raise ValidationError("Change which account this one used from Spend or Wealth.")
    to = db.clean_ref(conn, "accounts", c.get("account_id"), "Choose the account it was paid from.")
    owner = conn.execute("SELECT person_id FROM accounts WHERE id = ?", (to,)).fetchone()["person_id"]
    if to == s["account_id"] or owner != s["person_id"]:
        raise ValidationError("Choose another account of the same person.")
    return {"do": do, "account_id": to}


# ---------- merging ----------

def _as_data(t):
    """A stored entry as the form would send it."""
    return {"day": t["day"], "amount": t["amount_paise"] / 100, "kind": t["kind"], "account_id": t["account_id"],
            "to_account_id": t["to_account_id"], "category_id": t["category_id"], "note": t["note"], "status": t["status"],
            "person": t["person"], "tags": t["tags"], "links": t["links"], "source": t["source"]}


def _brief(t):
    """An entry in a few words, for the history of what a merge changed."""
    what = t["category"] or (f"{t['kind'].capitalize()} {t['person']}" if t["person"] else t["to_account"] and f"Moved to {t['to_account']}")
    return " · ".join(filter(None, (what, t["note"], ledger._inr(t["amount_paise"]), db.show_day(t["day"], year=False))))


def merge(conn, statement_id, data=None):
    """Carry out every choice, all or nothing, and close the review. With `fix_balance` the
    account's starting balance is moved so it ends on the bank's closing balance (never from a
    statement older than one already merged)."""
    fix = bool(db.as_object(data or {}).get("fix_balance", True))
    v = review(conn, statement_id)
    if not v:
        return None
    if v["unresolved"]:
        raise ValidationError(f"{v['unresolved']} {'row is' if v['unresolved'] == 1 else 'rows are'} still to resolve.")
    account_id = v["account_id"]
    written = Counter(i for r in v["rows"] if r["choice"]["do"] in ("bank", "edit") for i in r["choice"]["entries"])
    linked = Counter(i for r in v["rows"] for i in r["choice"].get("entries", []))
    if any(linked[i] > 1 for i in written):
        raise ValidationError("One entry was given to two bank rows with different figures. Pick another entry for one of them, or add it as new.")

    counts = Counter()
    with conn:
        for r in v["rows"]:
            c, was, ids = r["choice"], None, list(r["choice"].get("entries", []))
            extra, new = r["extra"], []
            if c["do"] in ("bank", "edit"):
                old = [ledger.get_transaction(conn, i) for i in ids]
                if c["do"] == "bank":
                    beyond = extra["paise"] if extra else 0
                    _take_bank(conn, old, {**r, "amount_paise": r["amount_paise"] - (beyond if r["amount_paise"] > 0 else -beyond)}, account_id)
                    if extra:
                        new = [{"kind": extra["kind"], "amount": beyond / 100, "day": r["day"], "account_id": account_id,
                                "person": extra["person"], "note": "Paid back more than was open"}]
                else:
                    first, *new = _parts({**_as_data(old[0]), **c["entry"]}, extra)
                    ledger._write(conn, ids[0], ledger._clean_transaction(conn, first, ids[0]))
                was = " + ".join(map(_brief, old))
            elif c["do"] == "add":
                new = _parts(c["entry"], extra)
            for e in new:
                ref = f"statement:{account_id}:{r['key']}" + (":extra" if extra and e is new[-1] else "")
                ids.append(ledger.insert_transaction(conn, ledger._clean_transaction(conn, {
                    **e, "source": "statement", "source_ref": ref, "raw_text": r["text"]})))
            if c["do"] == "add" and c["entry"].get("income_id"):
                _credited(conn, c["entry"]["income_id"], r, ids[0])
            if c["do"] == "bond":
                b = dict(conn.execute("SELECT * FROM bonds WHERE id = ?", (c["bond_id"],)).fetchone())
                if b["purchase_entry_id"]:
                    raise ValidationError(f"What {b['name']} cost is already in Spend; link the row to that entry instead.")
                bonds._purchase(conn, b["id"], {**b, "paid_from": account_id})
                ids = [conn.execute("SELECT purchase_entry_id FROM bonds WHERE id = ?", (b["id"],)).fetchone()[0]]
                bonds.take_bank(conn, ids, abs(r["amount_paise"]), r["day"], account_id)
            outcome = {"mine": "matched", "bank": "changed", "edit": "changed", "skip": "skipped"}.get(c["do"], "added")
            counts[outcome] += 1
            conn.execute("UPDATE statement_rows SET outcome = ?, was = ? WHERE id = ?", (outcome, was, r["id"]))
            conn.executemany("INSERT INTO statement_links (row_id, transaction_id) VALUES (?, ?)", [(r["id"], i) for i in ids])
        names = {a["id"]: a["name"] for a in ledger.accounts(conn)}
        others = []
        for t in v["only"]:
            do = t["choice"]["do"]
            if do == "keep":
                counts["kept"] += 1
                continue
            if do == "move":
                ledger._write(conn, t["id"], ledger._clean_transaction(conn, {**_as_data(t), "account_id": t["choice"]["account_id"]}, t["id"]))
                others.append({"did": f"Moved to {names.get(t['choice']['account_id'], 'another account')}", "what": _brief(t)})
            else:
                # Put into or out of a holding: only the entry goes, its value in Wealth stays.
                ledger.remove_entry(conn, t["id"])
                others.append({"did": "Deleted", "what": _brief(t)})
            counts["moved" if do == "move" else "deleted"] += 1
        try:
            ledger.check_pools(conn)
        except ValidationError as err:
            raise ValidationError(f"Nothing was merged. {err}") from None
        balance = next(b["balance_paise"] for b in ledger.balances(conn, v["last"]) if b["id"] == account_id)
        fixed = v["closing_paise"] - balance if fix and not v["newer"] else 0
        if fixed:
            conn.execute("UPDATE accounts SET opening_paise = opening_paise + ? WHERE id = ?", (fixed, account_id))
        conn.execute("UPDATE statements SET merged_at = ?, choices = NULL, summary = ? WHERE id = ?",
                     (_now(), json.dumps({"counts": counts, "others": others, "fixed_paise": fixed, "balance_paise": balance + fixed}), statement_id))
    snapshots.finish("statement")
    return {"id": statement_id, "counts": counts, "fixed_paise": fixed}


def _credited(conn, income_id, r, entry_id):
    """A salary credit is what the income line really brought that month: Plan follows the entry."""
    line = conn.execute("SELECT person_id, label FROM incomes WHERE id = ?", (income_id,)).fetchone()
    month = r["day"][:7]
    current = income._actuals(conn, month).get((line["person_id"], line["label"].lower()))
    if current and current["transaction_id"]:
        raise ValidationError(f"{line['label']} for {month} is already logged; link the row to that entry instead.")
    conn.execute("""INSERT INTO income_actuals (income_id, month, day, amount_paise, transaction_id) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT (income_id, month) DO UPDATE SET day = excluded.day, amount_paise = excluded.amount_paise,
                    transaction_id = excluded.transaction_id""",
                 (current["income_id"] if current else income_id, month, r["day"], r["amount_paise"], entry_id))


# ---------- the screen ----------

def listing(conn):
    """The open review, if any, and past merges, latest first, each row with its entries as they are now."""
    open_ = conn.execute("SELECT id FROM statements WHERE merged_at IS NULL ORDER BY id DESC LIMIT 1").fetchone()
    history = []
    for s in conn.execute("""SELECT s.*, a.name AS account, p.name AS person FROM statements s JOIN accounts a ON a.id = s.account_id
                             LEFT JOIN people p ON p.id = a.person_id WHERE s.merged_at IS NOT NULL ORDER BY s.merged_at DESC, s.id DESC LIMIT 24"""):
        s = {k: s[k] for k in s.keys() if k != "choices"}
        s["summary"] = json.loads(s["summary"])
        links = {}
        for l in conn.execute("""SELECT l.row_id, l.transaction_id FROM statement_links l JOIN statement_rows r ON r.id = l.row_id
                                 WHERE r.statement_id = ?""", (s["id"],)):
            links.setdefault(l["row_id"], []).append(l["transaction_id"])
        s["rows"] = [{**dict(r), "entries": [ledger.get_transaction(conn, i) for i in links.get(r["id"], [])]} for r in conn.execute(
            "SELECT id, day, amount_paise, payee, text, outcome, was FROM statement_rows WHERE statement_id = ? ORDER BY id", (s["id"],))]
        history.append(s)
    last = history[0]["account_id"] if history else None
    return {"open": review(conn, open_["id"]) if open_ else None, "history": history, "last_account_id": last,
            "snapshot": snapshots.latest("statement")}
