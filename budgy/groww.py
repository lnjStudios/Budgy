"""Groww: read stock holdings into Wealth.

Uses Groww's Trade API, which needs a paid Trading API subscription on the account
(about ₹499 a month when this was written). Built from Groww's documentation alone:
it has not been run against the live API yet.

Logging in needs no browser. Budgy trades the saved API key for an access token itself:

    TOTP secret saved -> a TOTP code made here -> POST /v1/token/api/access (key_type "totp")
    API secret saved  -> sha256(secret + timestamp) -> the same call (key_type "approval");
                         Groww wants that key approved on its API keys page each day

The token is kept with the secrets until it expires (around 6 AM) and fetched again after.

Holdings carry no price, so their value comes from one last-price read per 50 stocks
(NSE, then BSE for any NSE does not know). A stock with no price counts at what was paid
for it. Stocks become one holding ("Stocks") under Groww with each stock in holding_items,
the same as Kite. Groww's mutual funds are not in the Trade API, so they stay typed by hand.

Read only. A Groww API key can place orders, so the limit lives here: `_fetch`, the only
code that talks to Groww, refuses every call that is not in READ_ONLY.
"""

import base64
import hashlib
import hmac
import json
import re
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from . import connections, db, wealth
from .db import ValidationError

API = "https://api.groww.in"
MARK = "Synced from Groww"
PLACES = re.compile(r"groww", re.I)   # places whose stocks Groww reports
LTP_BATCH = 50          # Groww's limit per last-price call

# Every call Budgy may make to Groww. Exact paths only (query strings travel apart).
# Nothing here places, changes or cancels an order, or touches margin or funds.
READ_ONLY = {
    ("POST", "/v1/token/api/access"),   # trade the API key (with a TOTP code or checksum) for an access token
    ("GET", "/v1/holdings/user"),       # stocks in the demat account
    ("GET", "/v1/live-data/ltp"),       # last traded prices, to value them
}


class TokenError(ValidationError):
    """Groww no longer accepts the access token."""


def _fetch(method, path, headers=None, body=None, query=None):
    if (method, path) not in READ_ONLY:
        raise ValidationError(f"Budgy only reads from Groww; it refused {method} {path}.")
    url = API + path + ("?" + urllib.parse.urlencode(query, safe=",") if query else "")
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={
        "Accept": "application/json", "X-API-VERSION": "1.0",
        **({"Content-Type": "application/json"} if data else {}), **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            reply = json.load(response)
    except urllib.error.HTTPError as err:
        try:
            error = json.load(err).get("error") or {}
        except (ValueError, AttributeError):
            error = {}
        message = error.get("message") or f"error {err.code}"
        if err.code in (401, 403):
            raise TokenError(f"Groww refused the login ({message}).")
        raise ValidationError(f"Groww said: {message}")
    except (urllib.error.URLError, TimeoutError):
        raise ValidationError("Could not reach Groww. Check the internet connection and try again.")
    # Answers come as {"status": "SUCCESS", "payload": {...}}; the token call may answer flat.
    return reply.get("payload", reply) if isinstance(reply, dict) else reply


def totp(secret, now=None):
    """The 6-digit code an authenticator app shows for this secret (RFC 6238: SHA-1, 30 s)."""
    key = "".join(str(secret).split()).upper()
    try:
        raw = base64.b32decode(key + "=" * (-len(key) % 8))
    except ValueError:
        raise ValidationError("That Groww TOTP secret is not the text shown under its QR code; copy it again.")
    step = int((now if now is not None else time.time()) // 30)
    digest = hmac.new(raw, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    return f"{(struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def state():
    """Whether the key and a way to log in (TOTP secret or API secret) are saved."""
    return {"configured": bool(connections.get("groww", "api_key")
                               and (connections.get("groww", "totp_secret") or connections.get("groww", "api_secret")))}


def _next_six(now):
    # Groww's tokens lapse at 6 AM; used when a login answer gives no expiry.
    six = now.replace(hour=6, minute=0, second=0, microsecond=0)
    return six if now < six else six + timedelta(days=1)


def _login(now, fetch):
    if not state()["configured"]:
        raise ValidationError("Save the Groww API key and its TOTP secret (or API secret) in Prefs > Categories first.")
    key = connections.get("groww", "api_key")
    totp_secret, api_secret = connections.get("groww", "totp_secret"), connections.get("groww", "api_secret")
    if totp_secret:
        body = {"key_type": "totp", "totp": totp(totp_secret, now.timestamp())}
    else:
        stamp = str(int(now.timestamp()))
        body = {"key_type": "approval", "timestamp": stamp,
                "checksum": hashlib.sha256(f"{api_secret}{stamp}".encode()).hexdigest()}
    try:
        answer = fetch("POST", "/v1/token/api/access", headers={"Authorization": f"Bearer {key}"}, body=body)
    except TokenError as err:
        hint = "" if totp_secret else " Approve the key on Groww's API keys page for today, then try again."
        raise ValidationError(f"{err} Check the key, and that the Trading API subscription is active.{hint}")
    token = (answer or {}).get("token")
    if not token:
        raise ValidationError("Groww's login answer carried no token.")
    try:
        until = datetime.fromisoformat(str(answer.get("expiry"))).replace(tzinfo=None)
    except ValueError:
        until = None
    if not until or until <= now:   # missing, or a time zone read wrong: never log in on every read
        until = _next_six(now)
    connections.put("groww", access_token=token, token_until=until.isoformat(timespec="seconds"))
    return token


def _token(now, fetch, fresh=False):
    until = connections.get("groww", "token_until")
    if not fresh and connections.get("groww", "access_token") and until and datetime.fromisoformat(until) > now:
        return connections.get("groww", "access_token")
    return _login(now, fetch)


def _read(path, now, fetch, query=None):
    """A GET with a valid token. A token Groww refuses is replaced once, then the error stands."""
    for fresh in (False, True):
        headers = {"Authorization": f"Bearer {_token(now, fetch, fresh)}"}
        try:
            return fetch("GET", path, headers=headers, query=query)
        except TokenError as err:
            connections.put("groww", access_token=None, token_until=None)
            if fresh:
                raise ValidationError(f"{err} Check that the Trading API subscription is active.")


def _holdings(now, fetch):
    return (_read("/v1/holdings/user", now, fetch) or {}).get("holdings") or []


def _prices(symbols, now, fetch):
    """Last price per trading symbol: NSE first, BSE for any NSE did not answer."""
    found = {}
    for exchange in ("NSE", "BSE"):
        wanted = [s for s in symbols if s not in found]
        for i in range(0, len(wanted), LTP_BATCH):
            batch = wanted[i:i + LTP_BATCH]
            answer = _read("/v1/live-data/ltp", now, fetch,
                           query={"segment": "CASH", "exchange_symbols": ",".join(f"{exchange}_{s}" for s in batch)})
            for s in batch:
                price = (answer or {}).get(f"{exchange}_{s}")
                if isinstance(price, (int, float)) and price > 0:
                    found[s] = price
    return found


def _stock_items(rows, prices):
    # `quantity` is taken as the whole holding; Groww also lists the parts (T+1, pledged, locked).
    out = []
    for r in rows:
        qty, symbol = r.get("quantity") or 0, r["trading_symbol"]
        if qty <= 0:
            continue
        price = prices.get(symbol)
        out.append({"name": symbol, "code": r.get("isin") or "", "detail": "" if price else "no price, at cost",
                    "quantity": qty, "value_paise": round(qty * (price or r["average_price"]) * 100),
                    "invested_paise": round(qty * r["average_price"] * 100)})
    return out


def check(now=None, fetch=_fetch):
    """For Verify: log in and read the holdings. Writes no holdings."""
    if not state()["configured"]:
        return {"ok": False, "message": "Save the Groww API key and its TOTP secret (or API secret) first."}
    now = now or datetime.now()
    try:
        _token(now, fetch, fresh=True)
        count = len(_holdings(now, fetch))
    except ValidationError as err:
        return {"ok": False, "message": str(err)}
    return {"ok": True, "message": f"Connected to Groww. Readable: {count} stocks."}


def sync(conn, person_id=None, now=None, fetch=_fetch):
    """Fetch holdings, price them and record today's value, for `person_id` (remembered for next time)."""
    now = now or datetime.now()
    if person_id is not None:
        connections.put("groww", person_id=person_id)
    person_id = connections.get("groww", "person_id") or conn.execute("SELECT MIN(id) FROM people").fetchone()[0]
    rows = _holdings(now, fetch)
    prices = _prices(sorted({r["trading_symbol"] for r in rows if (r.get("quantity") or 0) > 0}), now, fetch)
    items = _stock_items(rows, prices)
    merged = wealth.save_synced(conn, "Groww", "Stocks", "stocks", person_id, items, now.date().isoformat(), MARK, absorb=PLACES)
    return {"count": len(items), "value_paise": sum(i["value_paise"] for i in items),
            "unpriced": sum(1 for i in items if i["detail"]), "merged": merged}


def message(result):
    """What a sync did, in a sentence for the toast."""
    from .kite import merged_note
    text = f"Groww: {result['count']} stocks updated." + merged_note(result.get("merged"))
    return text + (f" {result['unpriced']} had no price and count at what was paid." if result["unpriced"] else "")
