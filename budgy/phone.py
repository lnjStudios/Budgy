"""The payment form for a person's phone: one HTML page (phone_form.html) filled with their own
accounts, categories and usual day, to paste into the Web View of a MacroDroid Custom Scene
(docs/phone-popup.md). The page reads the bank's alert, asks what it was, and posts to the
household's Telegram group by itself; voice.py reads that like any note.

The bot's token (connections "bot") goes into the copied page's bot-token line: the one route that
hands a secret out, because the phone needs it. The preview never carries it, so it sends nothing.

Updating over Wi-Fi: while Budgy runs, a second port (LINK_PORT, every address) serves only these
pages, each person's behind a secret link (`link`, kept with the secrets). The phone's "Budgy update"
macro fetches it into a MacroDroid variable, and the scene holds SCENE_LOADER, pasted once, which
shows whatever was fetched last. The app itself stays on 127.0.0.1.

Pushing: Budgy calls the phone (`PUSH`): its own app, which listens on APP_PORT, else MacroDroid's HTTP
server, which runs the same Budgy update macro the QR runs. It carries no link: the phone fetches with the one it saved from its own
QR, so a push that reaches the wrong phone (two phones whose addresses the router swapped) only
refreshes that phone's own form. Where the phone is: a name or address typed in Prefs (`set_address`: one the router
or Tailscale resolves), else the address it last fetched its form from (`pulled` notes it), so a
phone whose address the router changes is found again after its next fetch. `push` gives the phone PUSH_TIMEOUT to answer and
PULL_WAIT to fetch, then gives up. The server pushes once as it starts to phones whose form changed since
the last one they picked up (`push_changed`), and tells Budgy's app on the others to take fresh figures; Prefs has Sync to phone.

Set up MacroDroid: the owner's own MacroDroid export, kept as data/<db>-content/Budgy.mdr, handed out
(the scene loader in it refreshed) as a download here or, by its own secret link on that port, to a
phone scanning its QR.
"""

import base64
import hmac
import json
import re
import hashlib
import ipaddress
import secrets
import socket
import textwrap
import threading
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from . import connections, db, income, ledger, reminders, telegram, usual
from .db import ValidationError

TEMPLATE = Path(__file__).with_name("phone_form.html")
LOGO = Path(__file__).parent / "static" / "logo.svg"
SCRIPT = re.compile(r"<script>(.*)</script>", re.S)
TOKEN_SLOT = 'content="PASTE-THE-BOT-TOKEN-HERE"'
TOKEN = re.compile(r"\d{5,}:[\w-]{30,}")   # a bot token: nothing in it MacroDroid or HTML would read
# MacroDroid rewrites the text it is given (variables in braces or brackets, perhaps \n), so the
# script travels as base64, which has nothing to rewrite, and this runs it. A fault is shown.
LOADER = """<script type="text/plain" id="code">
%s
</script>
<script>
try {
  const bytes = Uint8Array.from(atob(document.getElementById("code").textContent), (c) => c.charCodeAt(0));
  new Function(new TextDecoder().decode(bytes))();
} catch (err) {
  document.getElementById("title").textContent = "The form did not start: " + err.message;
}
</script>"""


LINK_PORT = 8767
CONTENT = "-content"    # data/<db>-content: the owner's dev files; Budgy.mdr in it is the MacroDroid setup
MDR_NAME = "Budgy.mdr"
SCENE = "Budgy form"
SCENE_COLOR = 0xFF22262E - (1 << 32)   # the page's --bg as Android's signed ARGB: the status bar MacroDroid paints over the page
LINKS = "phone_links"   # in the secrets file: person id -> the key in their update link
MARK = "BUDGY:"         # starts every page the link sends, so the macro keeps only a good fetch
# Scanned on the phone, the sync QR opens this on MacroDroid's own HTTP server (as Budgy-Terminator's
# budgy-close does), handing the Budgy update macro the person's update link.
SYNC = "http://localhost:8080/budgy-update?link="
# What the macro should accept as a link: only a home-network address on LINK_PORT, so a web page that
# calls the phone's localhost cannot point the scene at a page of its own.
SAFE_LINK = r"^http://(192\.168|10|172\.(1[6-9]|2\d|3[01]))(\.\d{1,3}){2,3}:%d/phone/[\w-]+$"
# Pasted once into the scene. MacroDroid fills in the two variables; the page arrives as base64, so
# there is nothing in it for MacroDroid to rewrite. A brace is never written out in the script.
SCENE_LOADER = """<!doctype html>
<!-- Budgy's scene loader, made in Prefs > Automation > Automate Phone. Paste it into the form scene's Web View
     once: it shows the form the Budgy update macro last fetched into budgy_page, with the bank's alert. -->
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<style>body { margin: 0; background: #22262e; color: #eef1f5; font: 17px/1.4 system-ui, sans-serif; }
p { padding: 60px 26px; text-align: center; }</style>
</head>
<body>
<textarea id="page" hidden>{v=budgy_page}</textarea><textarea id="alert" hidden>{v=alert}</textarea>
<p id="say"></p>
<script>
(() => {
  const brace = String.fromCharCode(123);
  const page = document.getElementById("page").value.trim();
  if (!page.startsWith("%s")) {
    document.getElementById("say").textContent = !page || page.startsWith(brace)
      ? "No form yet. Run the Budgy update macro while Budgy runs on the laptop." : page;
    return;
  }
  const bytes = Uint8Array.from(atob(page.slice(%d)), (c) => c.charCodeAt(0));
  const quiet = (text) => text.replace(/&/g, "&amp;").replace(/</g, "&lt;");
  const html = new TextDecoder().decode(bytes).replace(brace + "v=alert}", quiet(document.getElementById("alert").value));
  // Once the loader is parsed, open() starts the document afresh with the form.
  addEventListener("DOMContentLoaded", () => { document.open(); document.write(html); document.close(); });
})();
</script>
</body>
</html>
""" % (MARK, len(MARK))


def details(conn, person_id):
    """What the page is built from."""
    person = next((p for p in db.people(conn) if p["id"] == person_id), None)
    if not person:
        raise ValidationError("Choose whose phone the form is for.")
    accounts = [a for a in ledger.accounts(conn) if a["person_id"] == person_id]
    if not accounts:
        raise ValidationError(f"{person['name']} has no account yet. Add one in Plan first.")
    chat = connections.get("telegram", "chat_id") if telegram.logged_in() else None
    if chat in (None, "me"):
        raise ValidationError("The phone posts through a bot, which needs a group. Pick a group in Telegram, just above.")
    items = usual.listing(conn, person_id)
    default = next((a["name"] for a in accounts if a["id"] == person["default_account_id"]), accounts[0]["name"])
    return {
        "name": person["name"], "chat": str(chat), "account": default,
        "accounts": [a["name"] for a in accounts],
        # In the order set in Prefs > Categories, as every form offers them.
        "kinds": [c["name"] for c in ledger.categories(conn, person_id) if c["kind"] == "expense" and not c["fixed"]],
        # Picking a category takes its usual amount and account.
        "usual": [{"label": u["label"], "kind": u["category"], "amount": u["amount_paise"] / 100, "account": u["account"], "days": u["days"]}
                  for u in items],
        # Suggestions, baked in (the phone cannot ask Budgy): their tags, most used first, and
        # names money was lent to or borrowed from, latest first.
        "tags": [t["name"] for t in sorted(ledger.lists(conn, person_id)["tags"], key=lambda t: -t["entries"])],
        "people": ledger.debt_people(conn),
        "open": _open(conn, person_id),
    }


def _open(conn, person_id):
    """What is still open with each person on the person's own accounts, as of this sync, for
    Got back / Paid back: {"lent": [{name, left}], "borrowed": [...]}, oldest first. Review checks
    the pay-back against what is open when it arrives."""
    out = {"lent": {}, "borrowed": {}}
    for d in ledger.debts(conn, person_id):
        pool = out[d["kind"]].setdefault(d["person"].casefold(), {"name": d["person"], "left": 0})
        pool["left"] += d["left_paise"] / 100
    return {kind: list(pools.values()) for kind, pools in out.items()}


def form(conn, person_id, copy=False):
    """The page for one person's phone; `copy` puts the saved bot token in it (the preview goes without)."""
    data = json.dumps(details(conn, person_id), ensure_ascii=False)
    page = TEMPLATE.read_text(encoding="utf-8").replace("<!--LOGO-->", LOGO.read_text(encoding="utf-8").strip())
    token = connections.get("bot", "token") if copy else None
    if token:
        if not TOKEN.fullmatch(token):
            raise ValidationError("The saved bot token does not look like one from BotFather. Change it under Automate Phone.")
        page = page.replace(TOKEN_SLOT, f'content="{token}"')

    def packed(m):
        code = base64.b64encode(m[1].replace('"DETAILS"', data).encode()).decode()
        return LOADER % "\n".join(textwrap.wrap(code, 100))
    return {"html": SCRIPT.sub(packed, page), "token": bool(token)}


def _key(person_id, make=True):
    keys = connections.get(LINKS, "keys") or {}
    if str(person_id) not in keys and make:
        keys[str(person_id)] = secrets.token_urlsafe(24)
        connections.put(LINKS, keys=keys)
    return keys.get(str(person_id))


def lan_address():
    """This computer's address on the Wi-Fi: the one a route out would leave from (nothing is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            address = s.getsockname()[0]
    except OSError:
        address = None
    if not address or address.startswith("127."):
        raise ValidationError("This computer is not on a network, so a phone cannot reach it.")
    return address


def link(conn, person_id):
    """The address the person's Budgy update macro fetches. Checks the form can be made first."""
    details(conn, person_id)
    return {"url": f"http://{lan_address()}:{LINK_PORT}/phone/{_key(person_id)}"}


def _whose(key):
    """The person whose link carries this key, or None."""
    keys = connections.get(LINKS, "keys") or {}
    return next((int(p) for p, k in keys.items() if hmac.compare_digest(k, key)), None)


def pulled(conn, key, seen=None):
    """What the update link sends: MARK and the copied page as base64. None for a key nobody has.
    `seen`: the address the phone asked from, kept as where to reach it next time. `received` once it has it."""
    person = _whose(key)
    if person is None:
        return None
    page = form(conn, person, copy=True)["html"]
    if seen and _home(seen):
        _meta(conn, f"phone.seen.{person}", seen)
    return MARK + base64.b64encode(page.encode()).decode()


# ---------- today's figures, for Budgy's own app (budgy-app/) ----------

def tailscale_address():
    """This computer's own Tailscale address, or None (nothing is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("100.100.100.100", 1))
            address = s.getsockname()[0]
    except OSError:
        return None
    return address if ipaddress.ip_address(address) in TAILSCALE else None


def glance(conn, key, seen=None, today=None):
    """What the app's home shows, for the person whose link this is: free to spend, the month, the latest
    entries, reminders. None for a key nobody has. It goes over plain HTTP, so a phone asking from the
    Wi-Fi is told only the reminders, the day's limit and the Tailscale address to ask the rest at, unless this computer has none.
    `form`: the hash of their form as it is now, so the app fetches it only when it changed."""
    person = _whose(key)
    if person is None:
        return None
    if seen and _home(seen) and _meta(conn, f"phone.seen.{person}") != seen:
        _meta(conn, f"phone.seen.{person}", seen)     # where to push to next time
    at = tailscale_address()
    today = today or db.today()
    p = income.plan(conn, today.year, today.month, who=person, today=today)
    try:
        page = _digest(form(conn, person, copy=True)["html"])
    except ValidationError:
        page = None      # no account or group yet: no form
    ahead = db.remind_ahead(conn)
    soon = []
    for r in reminders.listing(conn, person, today):
        day = date.fromisoformat(r["due_day"] if r["due"] else r["next_day"])
        kind = next(k for k in ("commitment_id", "income_id", "id") if r.get(k))
        soon.append({"key": f"{kind}:{r[kind]}:{day}", "title": r["title"], "amount_paise": r.get("amount_paise"), "day": day.isoformat(),
                     # When it starts to show: an income is never asked for early.
                     "from": (day if kind == "income_id" else day - timedelta(days=ahead)).isoformat()})
    if at and not (seen and ipaddress.ip_address(seen) in TAILSCALE):
        return {"tailscale": f"{at}:{LINK_PORT}", "day": today.isoformat(), "form": page,
                "limit_paise": p["today_paise"] if p["baseline_paise"] else None, "reminders": soon}
    m = ledger.month_summary(conn, today.year, today.month, today=today, who=person)
    return {
        "person": next(q["name"] for q in db.people(conn) if q["id"] == person), "day": today.isoformat(), "form": page,
        # None: no income in Plan, so no daily figure.
        "plan": {k: p[k] for k in ("left_paise", "free_paise", "spent_today_paise", "days_left")} if p["baseline_paise"] else None,
        "spent_today_paise": p["spent_today_paise"],
        "everyday_paise": m["total_paise"] - m["fixed_paise"], "fixed_paise": m["fixed_paise"],
        "entries": [{"day": t["day"], "kind": t["kind"], "name": t["note"] or t["person"] or t["category"] or "", "category": t["category"],
                     "account": t["account"], "amount_paise": t["amount_paise"]}
                    for t in m["transactions"] if t["status"] == "confirmed"][:30],
        "reminders": soon,
        "notes": _notes(conn, person, today),
    }


def _notes(conn, person_id, today):
    """What became of each message this person's phone sent since last month: the app adds what it sent
    but Budgy has not counted yet. Told by a hash of the text: [hash, waiting | counted | dropped]. One read
    and waiting for you also says what it comes to, [..., spent, left] in paise as `Figures.effect` has them:
    the phone may only have guessed what a voice note or a bill says."""
    y, m = ledger.prev_month(today.year, today.month)
    out = []
    for r in conn.execute("""SELECT text, status, proposals FROM inbox WHERE sender_key = ? AND kind = 'note'
                             AND text IS NOT NULL AND sent_at >= ? ORDER BY message_id""", (f"person:{person_id}", f"{y:04d}-{m:02d}-01")):
        found = json.loads(r["proposals"] or "[]")
        counted = any(p["state"] == "approved" for p in found)
        note = [hashlib.sha256(r["text"].encode()).hexdigest()[:16],
                "counted" if counted else "dropped" if r["status"] == "done" else "waiting"]
        known = [p for p in found if p["state"] == "open" and p["amount"]]
        if note[1] == "waiting" and known:
            total = lambda *kinds: sum(round(p["amount"] * 100) for p in known if p["kind"] in kinds)
            note += [total("expense"), total("repaid") - total("expense", "lent")]
        out.append(note)
    return out


# ---------- pushing to the phone ----------

PUSH = "http://%s/budgy-update"   # Budgy's app answers it, and MacroDroid's or Tasker's HTTP trigger of that name
ASKED = "Budgy-Asked"             # a header on the call when someone pressed Sync to phone: the app then shows itself doing it
APP_PORT = 8768                   # Budgy's own app (budgy-app/, Bell.kt)
PHONE_PORT = 8080                 # MacroDroid's own default, and what Budgy's Tasker project listens on
PUSH_TIMEOUT = 5                  # seconds for the phone to answer at all
PULL_WAIT = 30                    # then for it to fetch the form
SCAN_WAIT = 90                    # Sync to phone's sheet: long enough to scan its QR instead
# What may be typed: an address or a name (pixel-7.lan, a Tailscale name), a port after it if MacroDroid's is not 8080.
ADDRESS = re.compile(r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*(:\d{2,5})?")
TAILSCALE = ipaddress.ip_network("100.64.0.0/10")


def _home(ip):
    """A phone is only ever reached at home: a private Wi-Fi address, or one on your Tailscale network."""
    try:
        ip = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return ip.version == 4 and not ip.is_loopback and not ip.is_link_local and (ip.is_private or ip in TAILSCALE)
_fetched = {}                     # person id -> set when their phone fetches its form
_fetched_lock = threading.Lock()


def _event(person_id):
    with _fetched_lock:
        return _fetched.setdefault(person_id, threading.Event())


def _meta(conn, key, value=None):
    if value is None:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row and row["value"]
    with conn:
        conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))


def _digest(page):
    return hashlib.sha256(page.encode()).hexdigest()


def received(conn, key, sent):
    """The phone has all of what `pulled` gave it: remember that, and wake a push waiting for it."""
    if (person := _whose(key)) is not None:
        _meta(conn, f"phone.has.{person}", _digest(base64.b64decode(sent.removeprefix(MARK)).decode()))
        _event(person).set()


def set_address(conn, person_id, data):
    """Where to reach the phone when the address it last fetched from is not enough: an address or a
    name your router or Tailscale resolves, port optional. Empty: the last-seen address only."""
    db.clean_ref(conn, "people", person_id, "Choose whose phone it is.")
    address = str(db.as_object(data).get("address") or "").strip().removeprefix("http://").rstrip("/")
    if address and not ADDRESS.fullmatch(address):
        raise ValidationError("Type the phone's name or address, like pixel-7.lan or 192.168.1.23, nothing else.")
    host = address.rsplit(":", 1)[0]
    if address and re.fullmatch(r"[\d.]+", host) and not _home(host):
        raise ValidationError("That is not an address on your Wi-Fi or Tailscale.")
    _meta(conn, f"phone.address.{person_id}", address)
    return {"person_id": person_id, "address": address}


def phones(conn):
    """Where each person's phone is reached and how the last push went: {person id: {address (typed),
    seen (where it last fetched from), last}}."""
    out = {}
    for p in db.people(conn):
        last = _meta(conn, f"phone.pushed.{p['id']}")
        out[p["id"]] = {"address": _meta(conn, f"phone.address.{p['id']}") or "", "seen": _meta(conn, f"phone.seen.{p['id']}") or "",
                        "last": json.loads(last) if last else None}
    return out


def _reach(target):
    """Where to call a typed name or address, or a seen one, if it is at home: Budgy's app, then MacroDroid."""
    host, _, port = target.partition(":")
    try:
        ips = {a[4][0] for a in socket.getaddrinfo(host, None, socket.AF_INET)}
    except OSError:
        return []
    ip = next((i for i in sorted(ips) if _home(i)), None)
    return [f"{ip}:{APP_PORT}", f"{ip}:{port or PHONE_PORT}"] if ip else []


def _ring(p, call):
    """What on the phone answered at any of its addresses: "app" (Budgy's own), "other" (MacroDroid or Tasker) or None."""
    for target in dict.fromkeys(t for t in (p.get("address"), p.get("seen")) if t):
        for host in _reach(target):
            try:
                call(PUSH % host, PUSH_TIMEOUT)
                return "app" if host.endswith(f":{APP_PORT}") else "other"
            except OSError:
                continue
    return None


def _call(url, timeout, asked=False):
    with urllib.request.urlopen(urllib.request.Request(url, headers={ASKED: "1"} if asked else {}), timeout=timeout) as answer:   # noqa: S310 (a home-Wi-Fi address only)
        answer.read(1000)


def push(conn, person_id, fetch=None, wait=PULL_WAIT, scan=False):
    """Ask the person's phone to fetch its form now: the typed name or address first, then where it
    last fetched from. {ok, said, by}: ok once the phone fetched it, `by` what answered (_ring). `scan`: Sync to phone's sheet, whose
    QR may be scanned instead, so a phone not seen yet or not answering is waited for all the same."""
    p = phones(conn).get(person_id) or {}
    known = p.get("address") or p.get("seen")
    if not known and not scan:
        raise ValidationError("Budgy has not seen this phone yet: scan Sync to phone on it once, or type its name or address.")
    details(conn, person_id)              # the form can be made at all
    fetched = _event(person_id)
    fetched.clear()
    answered = _ring(p, fetch or (lambda url, timeout: _call(url, timeout, asked=scan)))
    if not answered and not scan:
        ok, said = False, "The phone did not answer: is it on this Wi-Fi (or Tailscale), with Budgy's app, Tasker or MacroDroid on it?"
    elif not answered:
        ok = fetched.wait(wait)
        said = "Phone form updated" if ok else ("Not scanned, and the phone did not answer: is it on this Wi-Fi?"
                                               if known else "Not scanned yet.")
    else:
        ok = fetched.wait(wait)
        said = "Phone form updated" if ok else ("The phone answered but did not fetch its form: scan Sync to phone once more.")
    _meta(conn, f"phone.pushed.{person_id}", json.dumps({"at": datetime.now().isoformat(timespec="minutes"), "ok": ok, "said": said}))
    return {"ok": ok, "said": said, "by": answered}


def push_changed(conn, fetch=None, wait=PULL_WAIT):
    """Push to every phone Budgy can reach whose form differs from the one it last fetched. {person id: result}.
    The others are only rung, whether they answer or not: Budgy's app then takes today's figures."""
    out = {}
    for person_id, p in phones(conn).items():
        if not (p["address"] or p["seen"]):
            continue
        try:
            page = form(conn, person_id, copy=True)["html"]
        except ValidationError:
            continue
        if _meta(conn, f"phone.has.{person_id}") != _digest(page):
            out[person_id] = push(conn, person_id, fetch=fetch, wait=wait)
        else:
            _ring(p, fetch or _call)
    return out


def sync(conn, person_id):
    """The QR Prefs shows for a phone to scan: the update link, carried to the Budgy update macro. Budgy's own app
    scans the same one, and takes this computer's Tailscale address too, to connect from anywhere."""
    url = link(conn, person_id)["url"]
    at = tailscale_address()
    scan = SYNC + quote(url, safe="") + (f"&away={at}:{LINK_PORT}" if at else "")
    return {"url": url, "scan": scan, "safe": SAFE_LINK % LINK_PORT,
            "svg": _qr(scan)}


def _qr(text):
    import segno
    return segno.make_qr(text, error="m").svg_inline(border=3, dark="#000", light="#fff", omitsize=True)


def mdr_file():
    """The MacroDroid export kept as data/<db>-content/Budgy.mdr."""
    path = db.sibling_path(CONTENT) / MDR_NAME
    if not path.is_file():
        raise ValidationError(f"Put your MacroDroid export in {path.parent} as {MDR_NAME} first.")
    return path


def mdr():
    """That export, its form scene holding today's SCENE_LOADER in the page's colour, as the bytes to download."""
    source = mdr_file()
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValidationError(f"{source.name} is not a MacroDroid export Budgy can read.")
    for scene in data.get("sharedScenes") or []:
        description = scene.get("sceneDescription") or {}
        config = description.get("sceneConfig") or {}
        if config.get("name") != SCENE:
            continue
        config["backgroundColor"] = SCENE_COLOR
        for item in (description.get("itemList") or {}).get("items") or []:
            web = item.get("sceneWebViewConfig")
            if web and web.get("contentType") == "HTML":
                web["url"] = SCENE_LOADER
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()


def setup_file(name):
    """What a phone's automation app imports, as bytes: MacroDroid's macros or Tasker's project. None for any other name."""
    from . import tasker     # it needs this module's names
    made = {MDR_NAME: mdr, tasker.NAME: tasker.project}.get(name)
    return made and made()


def setup_sync(name):
    """For the Set up sheets: a QR of that file's download link."""
    if setup_file(name) is None:
        raise ValidationError("Choose Tasker or MacroDroid.")
    key = connections.get(LINKS, "mdr")
    if not key:
        key = secrets.token_urlsafe(24)
        connections.put(LINKS, mdr=key)
    url = f"http://{lan_address()}:{LINK_PORT}/setup/{key}/{name}"
    return {"url": url, "svg": _qr(url)}


def pulled_setup(key, name):
    """That file for the link's key; None for any other key."""
    mine = connections.get(LINKS, "mdr")
    return setup_file(name) if mine and hmac.compare_digest(mine, key) else None


# ---------- Budgy's own app ----------

APP = "https://raw.githubusercontent.com/lnjStudios/Budgy/app-release/"     # where `budgy-app/run.sh release` puts it


def app_release(fetch=None):
    """The newest version of the app on GitHub, with a QR to download it: {name, url, svg}."""
    try:
        latest = json.loads((fetch or _read)(APP + "latest.json"))
        url = APP + quote(latest["file"])
    except (OSError, ValueError, KeyError):
        raise ValidationError("GitHub did not answer. Check the internet and try again.")
    return {"name": latest.get("name", ""), "url": url, "svg": _qr(url)}


def _read(url):
    with urllib.request.urlopen(url, timeout=10) as answer:   # noqa: S310 (APP only)
        return answer.read(10_000)
