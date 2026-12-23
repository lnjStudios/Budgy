"""A CAS PDF (Consolidated Account Statement) as the value of a holding that no broker API reads.

Read on this computer by casparser, which knows all four kinds: CAMS and KFintech (mutual
fund folios, detailed or summary) and NSDL and CDSL (each demat account: shares, funds held
in demat, and the fund folios too). Nothing is sent to a model; the PDF is read in memory
and not kept.

A fund holding takes every fund in the statement, a stocks holding every share, and the
person's other hand-typed holdings of that type are taken in (the statement covers them). A bonds
holding is only checked against it (`check_bonds`): its value comes from each bond's
schedule, which is more exact than a CAS's price, so nothing is written. A CAS lists
everything held under the PAN, wherever it was bought, so lines already synced from Kite or
Groww into another of the person's holdings are left out (same ISIN, and the same folio
where both carry one), else they would count twice.
"""

import json
import re
from datetime import date, datetime

from . import db, groww, kite, wealth
from .db import ValidationError

MARK = "Synced from CAS"
MAX_BYTES = 15 * 1024 * 1024
WORDS = {"mf": "mutual funds", "stocks": "shares", "bonds": "bonds"}
BROKER_MARKS = (kite.MARK, groww.MARK)


def _parse(pdf, password):
    import casparser   # heavy; only when a CAS is read
    from casparser.exceptions import CASParseError, IncorrectPasswordError
    try:
        return casparser.read_cas_pdf(pdf, password).model_dump()
    except IncorrectPasswordError:
        raise ValidationError("Wrong password. An NSDL or CDSL CAS opens with your PAN in capitals; "
                              "a CAMS or KFintech one with the password you chose when asking for it.")
    except CASParseError as err:
        raise ValidationError(f"This does not read as a CAS from CAMS, KFintech, NSDL or CDSL ({err}).")
    except Exception as err:   # a PDF casparser trips over: say so rather than fail the request
        raise ValidationError(f"The CAS could not be read ({type(err).__name__}: {err}).")


def _paise(v):
    return None if v is None else round(float(v) * 100)


def _folio(v):
    """'1234567 / 89' and '1234567/89' are the same folio; the check digits after / are dropped."""
    return re.sub(r"\D", "", str(v or "").split("/")[0])


def _item(name, code, detail, quantity, value, cost):
    value = _paise(value) or 0
    cost = _paise(cost)
    return {"name": str(name or code or "?")[:120], "code": code or "", "detail": detail if cost is not None else
            (f"{detail} · no cost in CAS" if detail else "no cost in CAS"),
            "quantity": float(quantity or 0), "value_paise": value,
            "invested_paise": value if cost is None else cost, "_cost": cost is not None}


def items(data, asset_class):
    """The statement's lines for a fund ("mf"), stocks or bonds holding, with whether each had a cost."""
    out = []
    if data.get("folios") is not None:   # CAMS / KFintech: funds only
        if asset_class != "mf":
            raise ValidationError("A CAMS or KFintech CAS lists mutual funds only. "
                                  f"For {'bonds' if asset_class == 'bonds' else 'shares'}, use the NSDL or CDSL CAS.")
        for folio in data["folios"]:
            for s in folio.get("schemes") or []:
                if not s.get("close"):
                    continue          # sold off: the folio stays on the statement with nothing in it
                v = s.get("valuation") or {}
                out.append(_item(s.get("scheme"), s.get("isin"), f"Folio {folio.get('folio')}",
                                 s["close"], v.get("value"), v.get("cost")))
        return out
    for account in data.get("accounts") or []:   # NSDL / CDSL: one block per demat account, plus fund folios
        where = str(account.get("name") or "").title()
        if asset_class == "mf":
            for m in account.get("mutual_funds") or []:
                if m.get("balance"):
                    out.append(_item(m.get("name"), m.get("isin"), f"Folio {m['folio']}" if m.get("folio") else where,
                                     m["balance"], m.get("value"), m.get("total_cost")))
        elif asset_class == "bonds":
            for b in account.get("bonds") or []:
                if b.get("num_bonds"):
                    out.append(_item(str(b.get("name") or "").title(), b.get("isin"), where,
                                     b["num_bonds"], b.get("value"), None))
        else:
            for e in account.get("equities") or []:
                if e.get("num_shares"):
                    out.append(_item(e.get("symbol") or e.get("name"), e.get("isin"), where,
                                     e["num_shares"], e.get("value"), None))
    return out


def _day(data, today):
    """The statement's valuation day: the latest fund valuation, else the period's end; never after today."""
    days = [v["date"] for f in data.get("folios") or [] for s in f.get("schemes") or []
            if isinstance((v := s.get("valuation") or {}).get("date"), date)]
    if not days:
        end = str((data.get("statement_period") or {}).get("to") or "")
        for fmt in ("%d-%b-%Y", "%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%B-%Y"):
            try:
                days.append(datetime.strptime(end, fmt).date())
                break
            except ValueError:
                pass
    return min(max(days), today) if days else today


def _synced_keys(conn, person_id, asset_class, holding_id):
    """ISINs (and ISIN + folio) already in the person's broker-synced holdings of this type."""
    rows = conn.execute(
        f"""SELECT i.code, i.detail FROM holding_items i JOIN holdings h ON h.id = i.holding_id
            WHERE h.person_id = ? AND h.asset_class = ? AND h.id != ? AND h.note IN ({",".join("?" * len(BROKER_MARKS))})""",
        (person_id, asset_class, holding_id, *BROKER_MARKS)).fetchall()
    keys = {}
    for r in rows:
        if r["code"]:
            keys.setdefault(r["code"], set()).add(_folio(r["detail"][6:]) if r["detail"].startswith("Folio ") else "")
    return keys


def _already_synced(item, keys):
    folios = keys.get(item["code"])
    if folios is None:
        return False
    mine = _folio(item["detail"][6:]) if item["detail"].startswith("Folio ") else ""
    return not mine or "" in folios or mine in folios


def read(pdf, password, parse=_parse):
    """The statement, read by casparser (or `parse` in tests)."""
    if not pdf:
        raise ValidationError("Choose the CAS PDF.")
    if not pdf.startswith(b"%PDF"):
        raise ValidationError("That file is not a PDF. A CAS comes as a PDF.")
    if len(pdf) > MAX_BYTES:
        raise ValidationError("That PDF is over 15 MB; a CAS is far smaller. Check it is the right file.")
    if not str(password or "").strip():
        raise ValidationError("Enter the PDF's password.")
    return parse(pdf, str(password).strip())


def sync(conn, holding_id, data, today=None, take_in=()):
    """Read the statement into the holding: its value on the statement's day and its lines.
    `take_in`: the person's other hand-typed holdings of the type, which the CAS covers."""
    today = today or db.today()
    h = conn.execute("SELECT h.*, p.name AS place FROM holdings h JOIN places p ON p.id = h.place_id WHERE h.id = ?",
                     (holding_id,)).fetchone()
    if not h:
        raise ValidationError("That holding no longer exists.")
    if h["asset_class"] not in WORDS:
        raise ValidationError("A CAS fills in a mutual fund, stocks or bonds holding.")
    if h["note"] in BROKER_MARKS:
        raise ValidationError(f"{h['name']} is {h['note'][0].lower()}{h['note'][1:]}; use its sync instead.")
    day = _day(data, today).isoformat()
    last = conn.execute("SELECT MAX(day) FROM snapshots WHERE holding_id = ?", (holding_id,)).fetchone()[0]
    if last and day < last:
        raise ValidationError(f"This CAS is from {db.show_day(day)}, older than {h['name']}'s last value "
                              f"({db.show_day(last)}). Download a fresh one.")
    lines = items(data, h["asset_class"])
    keys = _synced_keys(conn, h["person_id"], h["asset_class"], holding_id)
    if h["asset_class"] == "bonds":   # bonds kept with their terms are counted from those already
        keys.update({r[0]: {""} for r in conn.execute(
            "SELECT b.isin FROM bonds b JOIN holdings x ON x.id = b.holding_id WHERE x.person_id = ? AND b.isin != ''",
            (h["person_id"],))})
    kept = [i for i in lines if not _already_synced(i, keys)]
    if not kept and lines:
        raise ValidationError("Everything in this CAS is already in other holdings (synced from Kite or Groww, or bonds kept with their terms).")
    if not lines:
        raise ValidationError(f"No {WORDS[h['asset_class']]} were found in this CAS.")
    costed = all(i["_cost"] for i in kept)
    for i in kept:
        del i["_cost"]
    with conn:
        conn.execute("UPDATE holdings SET note = ? WHERE id = ?", (MARK, holding_id))
    taken = wealth.save_synced(conn, h["place"], h["name"], h["asset_class"], h["person_id"], kept, day, MARK,
                               invested=costed, take_in=take_in)
    value = sum(i["value_paise"] for i in kept)
    message = f"{h['name']}: {len(kept)} {WORDS[h['asset_class']]} from the CAS of {db.show_day(day)}, ₹{value / 100:,.0f}."
    if len(kept) < len(lines):
        message += f" {len(lines) - len(kept)} left out: already in other holdings."
    if taken:
        message += kite.merged_note(taken)
    if not costed:
        message += " Some lines carry no cost, so its gain is not shown."
    return {"message": message, "holding_id": holding_id, "count": len(kept), "value_paise": value, "day": day,
            "warnings": [str(w) for w in data.get("parse_warnings") or []][:10]}


FREQUENCY = {"month": 1, "quarter": 3, "half": 6, "semi": 6, "year": 12, "annual": 12}


def _date(v):
    if isinstance(v, date):
        return v.isoformat()
    for fmt in ("%d-%b-%Y", "%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%B-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(str(v or "").strip(), fmt).date().isoformat()
        except ValueError:
            pass
    return ""


def _found_bond(b, place_id):
    """A bond in the CAS but not in Budgy, as the bond form's values (what a CAS does not say is left empty)."""
    from . import bonds
    months = next((m for word, m in FREQUENCY.items() if word in str(b.get("coupon_frequency") or "").lower()), None)
    maturity = _date(b.get("maturity_date"))
    form = bonds._form(None, {
        "name": str(b.get("name") or b.get("isin") or "Bond").title(), "isin": b.get("isin"),
        "units": int(b["num_bonds"]) if b.get("num_bonds") else None,
        "face_value": float(b["face_value"]) if b.get("face_value") else None,
        "coupon": float(b["coupon_rate"]) if b.get("coupon_rate") else None, "coupon_worked_out": False,
        "months": months, "parts": [{"day": maturity, "percent": 100}] if maturity else []})
    return {**form, "place_id": place_id, "value_paise": _paise(b.get("value"))}


def check_bonds(conn, holding_id, data, today=None):
    """Compare a bonds holding's owner's bonds with the depository CAS, by ISIN. Saves nothing.

    {day, matched, differ (units differ), found (in the CAS, not in Budgy: form values for
    Add), missing (in Budgy with principal out on that day, not in the CAS)}. All of the
    person's bonds count, wherever bought, since the CAS lists every demat account."""
    today = today or db.today()
    h = conn.execute("SELECT * FROM holdings WHERE id = ?", (holding_id,)).fetchone()
    if not h or not conn.execute("SELECT 1 FROM bonds WHERE holding_id = ?", (holding_id,)).fetchone():
        raise ValidationError("That bonds holding no longer exists.")
    if data.get("folios") is not None:
        raise ValidationError("A CAMS or KFintech CAS lists mutual funds only. Bonds are in the NSDL or CDSL CAS.")
    day = _day(data, today).isoformat()
    in_cas = {}
    for account in data.get("accounts") or []:
        for b in account.get("bonds") or []:
            if b.get("isin") and b.get("num_bonds"):
                got = in_cas.setdefault(b["isin"], {**b, "num_bonds": 0})
                got["num_bonds"] += b["num_bonds"]
    mine = [dict(r) for r in conn.execute(
        """SELECT b.name, b.isin, b.units, b.parts FROM bonds b JOIN holdings h ON h.id = b.holding_id
           WHERE h.person_id = ?""", (h["person_id"],))]
    out = {"day": day, "matched": [], "differ": [], "found": [], "missing": []}
    for b in mine:
        if json.loads(b["parts"])[-1][0] < day:
            continue                       # matured before the statement: rightly not in it
        c = in_cas.pop(b["isin"], None) if b["isin"] else None
        line = {"name": b["name"], "isin": b["isin"], "units": b["units"]}
        if not c:
            out["missing"].append(line)
        elif int(c["num_bonds"]) == b["units"]:
            out["matched"].append({**line, "value_paise": _paise(c.get("value"))})
        else:
            out["differ"].append({**line, "cas_units": int(c["num_bonds"])})
    out["found"] = [_found_bond(b, h["place_id"]) for b in in_cas.values()]
    return out
