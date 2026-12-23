"""Zerodha Kite: read stock and mutual fund holdings into Wealth.

Uses a Kite Connect app of your own (the free personal kind is enough). Kite makes
you log in once a day in the browser; after that Budgy can fetch holdings:

    Sync button -> /kite/login -> Kite's login page -> /kite/callback -> holdings saved

Stocks become one holding ("Stocks") under Zerodha Kite and funds one holding
("Mutual funds") under Zerodha Coin, each with today's value and what was put in.
Each stock and fund is kept in holding_items (latest sync only), so Wealth can list them.
Shares bought through smallcase sit in the same demat account, so they are part of
the Stocks total: do not also keep them as a separate holding.

Read only. A Kite Connect key can place orders, so the limit lives here: `_fetch`, the
only code that talks to Kite, refuses every call that is not in READ_ONLY.
"""

import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from . import connections, db, wealth
from .db import ValidationError

API = "https://api.kite.trade"
LOGIN = "https://kite.zerodha.com/connect/login?v=3&api_key="
MARK = "Synced from Kite"
PLACES = re.compile(r"zerodha|kite|\bcoin\b", re.I)   # places whose stocks and funds Kite reports

# Every call Budgy may make to Kite. Exact matches only. Nothing here places, changes
# or cancels an order, GTT, alert or fund transfer.
READ_ONLY = {
    ("POST", "/session/token"),     # trade the login's request token for the day's access token
    ("GET", "/user/profile"),       # who is logged in (Verify)
    ("GET", "/portfolio/holdings"),  # stocks in the demat account
    ("GET", "/mf/holdings"),        # mutual funds on Coin
}


class TokenError(ValidationError):
    """Kite no longer accepts the day's access token (it lapses around 6 AM)."""


def _fetch(method, path, headers=None, form=None):
    if (method, path) not in READ_ONLY:
        raise ValidationError(f"Budgy only reads from Kite; it refused {method} {path}.")
    data = urllib.parse.urlencode(form).encode() if form else None
    request = urllib.request.Request(API + path, data=data, method=method,
                                     headers={"X-Kite-Version": "3", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)["data"]
    except urllib.error.HTTPError as err:
        try:
            body = json.load(err)
        except ValueError:
            body = {}
        message = body.get("message") or f"error {err.code}"
        if body.get("error_type") == "TokenException":
            raise TokenError(f"Kite's login has lapsed ({message}). Log in again.")
        raise ValidationError(f"Kite said: {message}")
    except (urllib.error.URLError, TimeoutError):
        raise ValidationError("Could not reach Kite. Check the internet connection and try again.")


def state(today=None):
    """Whether the keys are saved, and whether today's login has been done."""
    today = (today or db.today()).isoformat()
    configured = bool(connections.get("kite", "api_key") and connections.get("kite", "api_secret"))
    return {"configured": configured,
            "linked": configured and connections.get("kite", "token_day") == today}


def begin(person_id, then="sync"):
    """Remember whose holdings these are, and return Kite's login address.

    `then` ("sync" or "check") comes back to the callback through Kite's redirect_params,
    so logging in from Verify only checks and does not write holdings."""
    key = connections.get("kite", "api_key")
    if not key or not connections.get("kite", "api_secret"):
        raise ValidationError("Save the Kite API key and secret in Prefs > Categories first.")
    if person_id is not None:
        connections.put("kite", person_id=person_id)
    then = "check" if then == "check" else "sync"
    return LOGIN + urllib.parse.quote(key) + "&redirect_params=" + urllib.parse.quote(f"then={then}")


def finish(request_token, today=None, fetch=_fetch):
    """Trade the token Kite sent back for an access token that lasts the day."""
    key, secret = connections.get("kite", "api_key"), connections.get("kite", "api_secret")
    checksum = hashlib.sha256(f"{key}{request_token}{secret}".encode()).hexdigest()
    session = fetch("POST", "/session/token",
                    form={"api_key": key, "request_token": request_token, "checksum": checksum})
    connections.put("kite", access_token=session["access_token"], token_day=(today or db.today()).isoformat())


def _auth():
    return {"Authorization": f"token {connections.get('kite', 'api_key')}:{connections.get('kite', 'access_token')}"}


def _read(path, fetch):
    """A GET with the day's token. A lapsed token is forgotten so the next click logs in again."""
    try:
        return fetch("GET", path, headers=_auth())
    except TokenError:
        connections.put("kite", token_day=None)
        raise


def check(today=None, fetch=_fetch):
    """For Verify: is Kite reachable with today's login, and what can be read? Saves nothing."""
    now = state(today)
    if not now["configured"]:
        return {"ok": False, "needs_login": False, "message": "Save the Kite API key and secret first."}
    if not now["linked"]:
        return {"ok": False, "needs_login": True,
                "message": "Keys are saved. Kite needs today's login before the connection can be checked."}
    try:
        profile = _read("/user/profile", fetch)
        stocks = _read("/portfolio/holdings", fetch)
    except TokenError as err:
        return {"ok": False, "needs_login": True, "message": str(err)}
    try:
        funds = f"{len(_read('/mf/holdings', fetch))} mutual funds"
    except TokenError as err:
        return {"ok": False, "needs_login": True, "message": str(err)}
    except ValidationError as err:
        funds = f"mutual funds could not be read ({err})"
    who = profile.get("user_name") or profile.get("user_shortname") or "your account"
    return {"ok": True, "needs_login": False,
            "message": f"Connected as {who} ({profile.get('user_id', '?')}). Readable: {len(stocks)} stocks, {funds}."}


def _stock_items(rows):
    # quantity is what has reached the demat (T+2); t1_quantity is bought but not yet delivered.
    out = []
    for r in rows:
        qty = r["quantity"] + r.get("t1_quantity", 0)
        out.append({"name": r["tradingsymbol"], "code": r.get("isin") or "", "detail": r.get("exchange") or "",
                    "quantity": qty, "value_paise": round(qty * r["last_price"] * 100),
                    "invested_paise": round(qty * r["average_price"] * 100)})
    return out


def _fund_items(rows):
    return [{"name": r.get("fund") or r["tradingsymbol"], "code": r["tradingsymbol"],
             "detail": f"Folio {r['folio']}" if r.get("folio") else "",
             "quantity": r["quantity"], "value_paise": round(r["quantity"] * r["last_price"] * 100),
             "invested_paise": round(r["quantity"] * r["average_price"] * 100)} for r in rows]


def sync(conn, today=None, fetch=_fetch):
    """Fetch holdings and record today's value. Needs today's login to have been done."""
    today = today or db.today()
    if not state(today)["linked"]:
        raise ValidationError("Log in to Kite first; its access lasts one day.")
    person_id = connections.get("kite", "person_id") or conn.execute("SELECT MIN(id) FROM people").fetchone()[0]
    day = today.isoformat()
    out = {"stocks": None, "funds": None, "funds_error": None, "merged": []}

    stocks = _stock_items(_read("/portfolio/holdings", fetch))
    out["merged"] += wealth.save_synced(conn, "Zerodha Kite", "Stocks", "stocks", person_id, stocks, day, MARK, absorb=PLACES)
    out["stocks"] = {"count": len(stocks), "value_paise": sum(i["value_paise"] for i in stocks)}

    # Some Kite apps are not allowed to read mutual funds; stocks should still land.
    try:
        funds = _fund_items(_read("/mf/holdings", fetch))
    except TokenError:
        raise
    except ValidationError as err:
        out["funds_error"] = str(err)
    else:
        out["merged"] += wealth.save_synced(conn, "Zerodha Coin", "Mutual funds", "mf", person_id, funds, day, MARK, absorb=PLACES)
        out["funds"] = {"count": len(funds), "value_paise": sum(i["value_paise"] for i in funds)}
    return out


def message(result):
    """What a sync did, in a sentence for the toast."""
    parts = [f"{result['stocks']['count']} stocks"]
    if result["funds"]:
        parts.append(f"{result['funds']['count']} funds")
    text = "Kite: " + " and ".join(parts) + " updated." + merged_note(result.get("merged"))
    return text + (f" Mutual funds were not read ({result['funds_error']})." if result["funds_error"] else "")


def merged_note(names):
    """The heads-up when a sync took in holdings typed by hand."""
    if not names:
        return ""
    listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return (f" {listed} {'is' if len(names) == 1 else 'are'} now part of the sync, "
            "so they are off the list; what you typed stays in the history.")
