"""Bonds: each one's terms, the payout schedule worked out from them, and payouts as they land.

A bond sits under a holding of the bonds type, one per platform and person (made when the
first bond goes there). That holding's value is the principal still out across its bonds,
written as snapshots from the bonds on every change, never typed. Bonds do not go up and
down with a market: they earn interest, plus the gap between what was paid and the face
value that comes back.

    schedule()   every payout from the first one that is yours to maturity: the day it is
                 due, interest before TDS, TDS, principal and what lands. Interest for a
                 period is worked out per unit on what is still out (days / 365, rounded to
                 the paisa), then times the units, as issuers do.
    Payouts due before `in_bank_from` are already in the bank (from before Budgy, or not
    tracked to the penny): counted as received at the scheduled amounts and never logged.
    Later ones wait for "Got it" (payout()), which takes what really landed and logs it in
    Spend: interest after TDS as income ("Bond interest"), principal as money back from
    investments (`from_wealth`: neither income nor spending, so net worth does not move).
    undo() takes both back; deleting either entry in Spend does the same.
    sell() ends a bond before maturity: payouts after the sale are the buyer's (but for any still
    owed to you up to `sold_paid_until`, when the sale came after a record date), the principal
    still out leaves the holding that day, and what it fetched comes back to the payout account
    as `from_wealth` (from `in_bank_from` on; earlier sales are already in the bank). unsell(),
    or deleting that entry, takes it back. A platform's report sells bonds this way (wint.py).
    read_files() sends files (a platform's reports, a pricing sheet, the bond's documents,
    screenshots) to Gemini and returns the terms it finds, to fill the form.
"""

import base64
import calendar
import io
import json
import re
import time
import zipfile
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from . import ai, connections, db, ledger, prompts
from .db import ValidationError

FREQUENCIES = {1: "Monthly", 3: "Quarterly", 6: "Half-yearly", 9: "Every 9 months", 12: "Yearly"}
INTEREST_CATEGORY = "Bond interest"
MAX_FILES = 8
MAX_UPLOAD = 20 * 1024 * 1024
SHEET_ROWS = 200          # rows of each sheet sent to Gemini (a pricing sheet's daily prices run to a thousand)
SHEET_CHARS = 30_000


# ---------- the schedule ----------

def _day(iso):
    return date.fromisoformat(iso)


def add_months(day, n):
    """The same day `n` months on, or the month's last day when it has fewer (31 Jan + 1 = 28 Feb)."""
    m = day.month - 1 + n
    y, m = day.year + m // 12, m % 12 + 1
    return date(y, m, min(day.day, calendar.monthrange(y, m)[1]))


def _paise(amount):
    return int(Decimal(amount).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def schedule(b):
    """Every payout of bond `b` (its stored terms, `parts` as a list), oldest first."""
    parts = [(_day(d), Decimal(str(p))) for d, p in b["parts"]]
    maturity = parts[-1][0]
    first, months = _day(b["first_payout"]), b["months"]
    dues, k = set(), 0
    while (d := add_months(first, k * months)) < maturity:
        dues.add(d)
        k += 1
    dues |= {d for d, _ in parts} | {maturity}
    # Principal back per unit on each part day; the last takes what rounding left over.
    face = b["face_paise"]
    back, given = {}, 0
    for i, (d, pct) in enumerate(parts):
        back[d] = face - given if i == len(parts) - 1 else _paise(face * pct / 100)
        given += back[d]
    coupon, tds, units = Decimal(str(b["coupon"])), Decimal(str(b["tds"])), b["units"]
    out, prev, rows = face, _day(b["period_start"]), []
    for d in sorted(dues):
        interest = _paise(out * coupon * (d - prev).days / Decimal(36500)) * units
        held = _paise(interest * tds / 100)
        principal = back.get(d, 0) * units
        out -= back.get(d, 0)
        rows.append({"due": d.isoformat(), "interest_paise": interest, "tds_paise": held,
                     "principal_paise": principal, "lands_paise": interest - held + principal,
                     "out_paise": out * units})
        prev = d
    return rows


def _row(r):
    b = dict(r)
    b["parts"] = json.loads(b["parts"])
    return b


def _bonds(conn, where="", args=()):
    return [_row(r) for r in conn.execute(
        f"""SELECT * FROM (SELECT b.*, h.place_id, h.person_id FROM bonds b JOIN holdings h ON h.id = b.holding_id)
            {where} ORDER BY bought, id""", args)]


def view(conn, b, today=None):
    """A bond with its schedule, each payout marked `before` (already in the bank, counted
    at the scheduled amounts), `got` (marked landed: what really came) or `waiting`, and
    what it adds up to."""
    today = (today or db.today()).isoformat()
    got = {p["due"]: dict(p) for p in conn.execute("SELECT * FROM bond_payouts WHERE bond_id = ?", (b["id"],))}
    sold = b.get("sold_on")
    until = max(sold, b.get("sold_paid_until") or sold) if sold else None
    rows = []
    for s in schedule(b):
        if sold and s["due"] > until:
            break                               # the buyer's from here
        if sold and s["due"] > sold and s["principal_paise"]:   # principal after the sale goes to the buyer
            s = {**s, "principal_paise": 0, "lands_paise": s["interest_paise"] - s["tds_paise"]}
        p = got.get(s["due"])
        if p and s["due"] < b["in_bank_from"]:   # already in the bank, with the platform's real figures (record())
            rows.append({**s, "status": "before", "interest_paise": p["interest_paise"], "tds_paise": p["tds_paise"],
                         "lands_paise": p["interest_paise"] - p["tds_paise"] + s["principal_paise"]})
        elif p:
            rows.append({**s, "status": "got", "payout_id": p["id"], "day": p["day"],
                         "interest_paise": p["interest_paise"], "tds_paise": p["tds_paise"],
                         "principal_paise": p["principal_paise"],
                         "lands_paise": p["interest_paise"] - p["tds_paise"] + p["principal_paise"],
                         "expected_paise": s["lands_paise"]})
        else:
            rows.append({**s, "status": "before" if s["due"] < b["in_bank_from"] else "waiting",
                         "late": s["due"] <= today})
    done = [r for r in rows if r["status"] != "waiting"]
    waiting = [r for r in rows if r["status"] == "waiting"]
    back = sum(r["principal_paise"] for r in done)
    out = b["units"] * b["face_paise"] - back
    sold_out = out if sold else 0               # principal still out when it was sold, which the sale ends
    if sold:
        out = 0
    interest = sum(r["interest_paise"] for r in done)
    return {
        **b,
        "frequency": FREQUENCIES[b["months"]],
        "maturity": b["parts"][-1][0],
        "payouts": rows,
        "out_paise": out,
        # What was paid for the principal still out (its share of the price): the face value
        # is what comes back, this is the money of yours still in it.
        "locked_paise": round(b["invested_paise"] * out / (b["units"] * b["face_paise"])) if out else 0,
        "interest_paise": interest,
        "tds_paise": sum(r["tds_paise"] for r in done),
        "back_paise": back,
        # What it has made so far: interest (TDS is tax paid, so before it) and the face value
        # coming back (or what it was sold for) against what was paid for it.
        "earned_paise": interest + back + out + (b.get("sold_paise") or 0) - b["invested_paise"],
        "sold_out_paise": sold_out,
        "next": waiting[0] if waiting else None,
        "left": {"count": len(waiting), "interest_paise": sum(r["interest_paise"] for r in waiting),
                 "lands_paise": sum(r["lands_paise"] for r in waiting)},
        "matured": not waiting and out == 0,
    }


def by_holding(conn, today=None):
    """{holding_id: {bonds (held: not matured or sold, by maturity), ended (matured or sold, latest
    first), next payout across them (a sold bond can still owe one), how many are due, totals}}. `totals` counts every bond ever held there, matured and sold too: what was put in,
    principal still out (face value, and what was paid for it: `locked_paise`), interest that came (before TDS, and the TDS in it), and everything that
    reached the bank (interest after TDS, principal back, what sales fetched)."""
    out = {}
    for b in _bonds(conn):
        v = view(conn, b, today)
        h = out.setdefault(b["holding_id"], {"bonds": [], "ended": [], "next": None, "due": 0, "totals": {
            "invested_paise": 0, "out_paise": 0, "locked_paise": 0, "interest_paise": 0, "tds_paise": 0, "banked_paise": 0}})
        t = h["totals"]
        t["invested_paise"] += b["invested_paise"]
        t["out_paise"] += v["out_paise"]
        t["locked_paise"] += v["locked_paise"]
        t["interest_paise"] += v["interest_paise"]
        t["tds_paise"] += v["tds_paise"]
        t["banked_paise"] += v["interest_paise"] - v["tds_paise"] + v["back_paise"] + (b.get("sold_paise") or 0)
        # Sold counts as ended at once, though a payout may still be owed (sold after its record
        # date): that payout stays next and due like any other.
        (h["ended"] if v["matured"] or b.get("sold_on") else h["bonds"]).append(v)
        if v["matured"]:
            continue
        h["due"] += sum(1 for r in v["payouts"] if r["status"] == "waiting" and r["late"])
        if v["next"] and (h["next"] is None or v["next"]["due"] < h["next"]["due"]):
            h["next"] = {**v["next"], "bond_id": v["id"], "name": v["name"]}
    for h in out.values():
        h["bonds"].sort(key=lambda v: (v["maturity"], v["name"]))
        h["ended"].sort(key=lambda v: (v.get("sold_on") or v["maturity"], v["name"]), reverse=True)
        h["ended"].sort(key=lambda v: v["matured"])   # sold ones still owed a payout first
    return out


def _rebuild(conn, holding_id):
    """Write the holding's snapshots from its bonds: on each day one is bought or principal
    comes back, the principal still out. With no bonds left, the holding goes too."""
    conn.execute("DELETE FROM snapshots WHERE holding_id = ?", (holding_id,))
    bonds = _bonds(conn, "WHERE holding_id = ?", (holding_id,))
    if not bonds:
        conn.execute("DELETE FROM holdings WHERE id = ?", (holding_id,))
        return
    moves = {}
    for b in bonds:
        moves[b["bought"]] = moves.get(b["bought"], 0) + b["units"] * b["face_paise"]
        v = view(conn, b)
        for r in v["payouts"]:
            if r["status"] != "waiting" and r["principal_paise"]:
                day = r["day"] if r["status"] == "got" else r["due"]
                moves[day] = moves.get(day, 0) - r["principal_paise"]
        if b.get("sold_on"):
            moves[b["sold_on"]] = moves.get(b["sold_on"], 0) - v["sold_out_paise"]
    value = 0
    for day in sorted(moves):
        value += moves[day]
        conn.execute("INSERT INTO snapshots (holding_id, day, value_paise, invested_paise) VALUES (?, ?, ?, NULL)",
                     (holding_id, day, max(value, 0)))


def _holding_for(conn, place_id, person_id):
    """The bonds holding at this platform for this person, made the first time. Only one that
    already has bonds is reused: a hand-typed bonds holding keeps its own values."""
    row = conn.execute(
        """SELECT h.id FROM holdings h WHERE h.place_id = ? AND h.person_id = ? AND h.asset_class = 'bonds'
           AND EXISTS (SELECT 1 FROM bonds WHERE holding_id = h.id) ORDER BY h.id LIMIT 1""",
        (place_id, person_id)).fetchone()
    if row:
        return row["id"]
    return conn.execute("INSERT INTO holdings (place_id, person_id, name, asset_class, note) VALUES (?, ?, 'Bonds', 'bonds', '')",
                        (place_id, person_id)).lastrowid


# ---------- adding and changing ----------

def _number(value, what, low, high, whole=False):
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise ValidationError(f"Enter {what} as a number.")
    if whole and n != int(n):
        raise ValidationError(f"Enter {what} as a whole number.")
    if not low <= n <= high:
        raise ValidationError(f"Keep {what} between {low:g} and {high:g}.")
    return int(n) if whole else n


def _clean(conn, data, today):
    data = db.as_object(data)
    b = {
        "place_id": db.clean_ref(conn, "places", data.get("place_id"), "Choose the platform it is held on."),
        "person_id": db.clean_ref(conn, "people", data.get("person_id"), "Choose whose it is."),
        "name": db.clean_name(data.get("name"), "bond", 60),
        "isin": re.sub(r"\s", "", str(data.get("isin") or "")).upper(),
        "units": _number(data.get("units"), "the units", 1, 1_000_000, whole=True),
        "face_paise": db.to_paise(data.get("face"), "face value per unit"),
        "invested_paise": db.to_paise(data.get("invested"), "amount paid"),
        "bought": db.clean_day(data.get("bought")),
        "coupon": _number(data.get("coupon"), "the interest rate", 0, 40),
        "months": _number(data.get("months"), "how often interest is paid", 1, 12, whole=True),
        "first_payout": db.clean_day(data.get("first_payout")),
        "tds": _number(data.get("tds") if data.get("tds") not in (None, "") else 10, "TDS", 0, 40),
        "yield": None if data.get("yield") in (None, "") else _number(data.get("yield"), "the yield", 0, 40),
        "account_id": db.clean_ref(conn, "accounts", data.get("account_id"), "Choose the account payouts land in."),
        "paid_from": db.clean_ref(conn, "accounts", data.get("paid_from"), "That account no longer exists.", required=False),
        "in_bank_from": db.clean_day(data.get("in_bank_from") or today.isoformat()),
        "note": str(data.get("note") or "").strip(),
    }
    if b["isin"] and not re.fullmatch(r"[A-Z0-9]{12}", b["isin"]):
        raise ValidationError("An ISIN is 12 letters and digits, like INE0MYJ07138.")
    if b["months"] not in FREQUENCIES:
        raise ValidationError("Interest is paid every 1, 3, 6, 9 or 12 months.")
    if len(b["note"]) > 200:
        raise ValidationError("Keep the note under 200 characters.")
    first = _day(b["first_payout"])
    if b["first_payout"] <= b["bought"]:
        raise ValidationError("The first payout that is yours comes after the day you bought it.")
    start = data.get("period_start")
    b["period_start"] = db.clean_day(start) if start not in (None, "") else add_months(first, -b["months"]).isoformat()
    if b["period_start"] >= b["first_payout"]:
        raise ValidationError("Interest for the first payout is counted from a day before it.")

    # Principal back: all of it at maturity, or in parts (a % of the face value on each day).
    if data.get("principal") == "parts":
        raw = data.get("parts")
        if not isinstance(raw, list) or not raw:
            raise ValidationError("Add the days principal comes back on, and how much each time.")
        parts = []
        for p in raw:
            p = db.as_object(p)
            parts.append([db.clean_day(p.get("day")), _number(p.get("percent"), "each part", 0.01, 100)])
        parts.sort()
        if len({d for d, _ in parts}) < len(parts):
            raise ValidationError("Two parts are on the same day; put them together.")
        if abs(sum(p for _, p in parts) - 100) > 0.001:
            raise ValidationError(f"The parts add up to {sum(p for _, p in parts):g}% of the face value; they should make 100%.")
    else:
        parts = [[db.clean_day(data.get("maturity")), 100]]
    if parts[0][0] <= b["bought"] or parts[0][0] <= b["period_start"]:
        raise ValidationError("Principal comes back after you bought it. If some came back before, "
                              "enter the face value per unit as it was when you bought.")
    if parts[-1][0] < b["first_payout"]:
        raise ValidationError("It matures before its first payout; check the dates.")
    if (_day(parts[-1][0]) - first).days > 50 * 366:
        raise ValidationError("That maturity is too far away.")
    b["parts"] = parts
    return b


def preview(conn, data, today=None):
    """The schedule a form would make, without saving anything."""
    today = today or db.today()
    data = db.as_object(data)
    b = _clean(conn, {**data, "place_id": data.get("place_id") or _any(conn, "places"),
                      "person_id": data.get("person_id") or _any(conn, "people"),
                      "account_id": data.get("account_id") or _any(conn, "accounts"), "name": data.get("name") or "Bond"}, today)
    rows = schedule(b)
    for r in rows:
        r["status"] = "before" if r["due"] < b["in_bank_from"] else "waiting"
    left = [r for r in rows if r["status"] == "waiting"]
    return {"payouts": rows, "maturity": b["parts"][-1][0], "period_start": b["period_start"],
            "interest_paise": sum(r["interest_paise"] for r in rows),
            "left_lands_paise": sum(r["lands_paise"] for r in left)}


def _any(conn, table):
    row = conn.execute(f"SELECT MIN(id) FROM {table}").fetchone()
    return row[0]


def _entry(conn, **t):
    """Log an entry made by a bond, without committing (the caller's transaction does)."""
    return ledger.insert_transaction(conn, ledger._clean_transaction(conn, {**t, "source": "bond"}))


def _purchase(conn, bond_id, b):
    """Keep the entry for money that left Spend to buy it in step with the bond (the same entry,
    so a bank statement merged with it stays linked)."""
    row = conn.execute("SELECT purchase_entry_id FROM bonds WHERE id = ?", (bond_id,)).fetchone()
    entry = row and row["purchase_entry_id"]
    if entry and b["paid_from"]:
        conn.execute("UPDATE transactions SET amount_paise = ?, day = ?, account_id = ?, note = ? WHERE id = ?",
                     (b["invested_paise"], b["bought"], b["paid_from"], f"Bought {b['name']}", entry))
        return
    if entry:
        conn.execute("DELETE FROM transactions WHERE id = ?", (entry,))
        entry = None
    if b["paid_from"]:
        entry = _entry(conn, kind="to_wealth", amount=b["invested_paise"] / 100, day=b["bought"],
                       account_id=b["paid_from"], note=f"Bought {b['name']}")
    conn.execute("UPDATE bonds SET purchase_entry_id = ? WHERE id = ?", (entry, bond_id))


COLUMNS = ("holding_id", "name", "isin", "units", "face_paise", "invested_paise", "bought", "coupon", "months",
           "first_payout", "period_start", "parts", "tds", "yield", "account_id", "paid_from", "in_bank_from", "note")


def _stored(b, holding_id):
    return {**{k: b[k] for k in COLUMNS if k in b}, "holding_id": holding_id, "parts": json.dumps(b["parts"])}


def add(conn, data, today=None):
    b = _clean(conn, data, today or db.today())
    b["place_id"] = db.place_for(conn, b["place_id"], b["person_id"])   # held at one of the owner's places
    with conn:
        holding_id = _holding_for(conn, b["place_id"], b["person_id"])
        row = _stored(b, holding_id)
        bond_id = conn.execute(f"INSERT INTO bonds ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
                               [row[k] for k in COLUMNS]).lastrowid
        _purchase(conn, bond_id, b)
        _rebuild(conn, holding_id)
    return get(conn, bond_id, today)


def get(conn, bond_id, today=None):
    found = _bonds(conn, "WHERE id = ?", (bond_id,))
    return view(conn, found[0], today) if found else None


def update(conn, bond_id, data, today=None):
    old = get(conn, bond_id, today)
    if not old:
        return None
    b = _clean(conn, data, today or db.today())
    b["place_id"] = db.place_for(conn, b["place_id"], b["person_id"])   # held at one of the owner's places
    # Payouts already marked landed have to stay where they are in the new schedule, with the
    # principal they brought back: principal always follows the schedule.
    principal = {s["due"]: s["principal_paise"] for s in schedule(b)}
    # Figures recorded for payouts already in the bank stay only while the new terms keep them.
    for p in conn.execute("SELECT id, due, principal_paise FROM bond_payouts WHERE bond_id = ? AND due < ? "
                          "AND interest_entry_id IS NULL AND principal_entry_id IS NULL", (bond_id, b["in_bank_from"])).fetchall():
        if principal.get(p["due"]) != p["principal_paise"]:
            with conn:
                conn.execute("DELETE FROM bond_payouts WHERE id = ?", (p["id"],))
    for p in conn.execute("SELECT due, principal_paise FROM bond_payouts WHERE bond_id = ? AND NOT (due < ? AND "
                          "interest_entry_id IS NULL AND principal_entry_id IS NULL) ORDER BY due", (bond_id, b["in_bank_from"])):
        if p["due"] not in principal or p["due"] < b["in_bank_from"]:
            raise ValidationError(f"That moves the payout of {db.show_day(p['due'])}, which you marked as landed. "
                                  "Undo it first, then change the bond.")
        if principal[p["due"]] != p["principal_paise"]:
            raise ValidationError(f"The payout of {db.show_day(p['due'])} brought back {ledger._inr(p['principal_paise'])} "
                                  f"of principal, but these terms say {ledger._inr(principal[p['due']])}. Undo it first, then change the bond.")
    with conn:
        holding_id = _holding_for(conn, b["place_id"], b["person_id"]) \
            if (b["place_id"], b["person_id"]) != _place_person(conn, old["holding_id"]) else old["holding_id"]
        row = _stored(b, holding_id)
        conn.execute(f"UPDATE bonds SET {', '.join(f'{k} = ?' for k in COLUMNS)} WHERE id = ?",
                     [row[k] for k in COLUMNS] + [bond_id])
        _purchase(conn, bond_id, b)
        _rebuild(conn, holding_id)
        if holding_id != old["holding_id"]:
            _rebuild(conn, old["holding_id"])
    return get(conn, bond_id, today)


def _place_person(conn, holding_id):
    h = conn.execute("SELECT place_id, person_id FROM holdings WHERE id = ?", (holding_id,)).fetchone()
    return (h["place_id"], h["person_id"]) if h else None


def delete(conn, bond_id):
    b = get(conn, bond_id)
    if not b:
        return False
    if conn.execute("SELECT 1 FROM bond_payouts WHERE bond_id = ? AND (interest_entry_id IS NOT NULL "
                    "OR principal_entry_id IS NOT NULL)", (bond_id,)).fetchone():
        raise ValidationError("Payouts of this bond are logged in Spend. Undo them first, or keep it: "
                              "once it has matured it drops off the lists by itself.")
    with conn:
        _drop_sale(conn, bond_id)
        if b["purchase_entry_id"]:
            conn.execute("UPDATE bonds SET purchase_entry_id = NULL WHERE id = ?", (bond_id,))
            conn.execute("DELETE FROM transactions WHERE id = ?", (b["purchase_entry_id"],))
        conn.execute("DELETE FROM bonds WHERE id = ?", (bond_id,))
        _rebuild(conn, b["holding_id"])
    return True


# ---------- payouts ----------

def _interest_category(conn, account_id):
    """The account owner's "Bond interest" income category, made the first time."""
    owner = conn.execute("SELECT person_id FROM accounts WHERE id = ?", (account_id,)).fetchone()["person_id"]
    row = conn.execute("SELECT id FROM categories WHERE person_id = ? AND kind = 'income' AND name = ?",
                       (owner, INTEREST_CATEGORY)).fetchone()   # names compare without case
    if row:
        return row["id"]
    sort = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM categories WHERE person_id = ?", (owner,)).fetchone()[0]
    return conn.execute("INSERT INTO categories (person_id, name, kind, sort) VALUES (?, ?, 'income', ?)",
                        (owner, INTEREST_CATEGORY, sort)).lastrowid


def payout(conn, bond_id, data, today=None):
    """Mark one scheduled payout as landed with what really came, logging it in Spend.
    Interest and TDS can differ from the schedule (issuers round their own way); principal
    cannot: if the issuer paid back a different amount, the bond's parts are wrong, so they
    are changed first."""
    b = get(conn, bond_id, today)
    if not b:
        return None
    data = db.as_object(data)
    due = db.clean_day(data.get("due"))
    s = next((r for r in b["payouts"] if r["due"] == due), None)
    if not s or s["status"] != "waiting":
        raise ValidationError("That payout is not waiting to land; reload and try again.")
    day = db.clean_day(data.get("day"))
    interest = db.to_paise(data.get("interest", 0) or 0, "interest", allow_zero=True)
    held = db.to_paise(data.get("tds", 0) or 0, "TDS", allow_zero=True)
    principal = s["principal_paise"] if data.get("principal") in (None, "") \
        else db.to_paise(data.get("principal"), "principal", allow_zero=True)
    if held > interest:
        raise ValidationError("The TDS cannot be more than the interest.")
    if principal != s["principal_paise"]:
        raise ValidationError(f"The schedule says {ledger._inr(s['principal_paise'])} of principal comes back with this payout. "
                              "If it was different, change when principal comes back on the bond first.")
    if not interest - held + principal:
        raise ValidationError("Nothing landed? Enter what came into the bank.")
    account_id = db.clean_ref(conn, "accounts", data.get("account_id") or b["account_id"], "Choose the account it landed in.")
    with conn:
        interest_entry = principal_entry = None
        if interest - held:
            interest_entry = _entry(conn, kind="income", amount=(interest - held) / 100, day=day, account_id=account_id,
                                    category_id=_interest_category(conn, account_id), note=b["name"])
        if principal:
            principal_entry = _entry(conn, kind="from_wealth", amount=principal / 100, day=day, account_id=account_id,
                                     note=f"{b['name']} principal")
        payout_id = conn.execute(
            """INSERT INTO bond_payouts (bond_id, due, day, interest_paise, tds_paise, principal_paise,
                                         interest_entry_id, principal_entry_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (bond_id, due, day, interest, held, principal, interest_entry, principal_entry)).lastrowid
        for part, entry in (("interest", interest_entry), ("principal", principal_entry)):
            conn.execute("UPDATE transactions SET source_ref = ? WHERE id = ?", (f"bond:{payout_id}:{part}", entry))
        _rebuild(conn, b["holding_id"])
    return get(conn, bond_id, today)


def record(conn, bond_id, due, interest, tds, today=None):
    """What a payout already in the bank (due before `in_bank_from`) really was, from a platform's
    report: shown and counted instead of the schedule's figures, never logged in Spend. Kept only
    where it differs from the schedule; principal follows the schedule. True when the figures changed."""
    b = get(conn, bond_id, today)
    s = next((r for r in b["payouts"] if r["due"] == due), None) if b else None
    if not s or s["status"] != "before":
        raise ValidationError("Only a payout already in the bank before Budgy can be recorded this way.")
    if (s["interest_paise"], s["tds_paise"]) == (interest, tds):
        return False
    planned = next(r for r in schedule(b) if r["due"] == due)
    if (planned["interest_paise"], planned["tds_paise"]) == (interest, tds):   # as scheduled: no record needed
        with conn:
            conn.execute("DELETE FROM bond_payouts WHERE bond_id = ? AND due = ?", (bond_id, due))
        return True
    with conn:
        conn.execute("""INSERT INTO bond_payouts (bond_id, due, day, interest_paise, tds_paise, principal_paise)
                        VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (bond_id, due) DO UPDATE SET
                        interest_paise = excluded.interest_paise, tds_paise = excluded.tds_paise""",
                     (bond_id, due, due, interest, tds, s["principal_paise"]))
    return True


def undo(conn, payout_id):
    """Take back a payout marked as landed, and its entries."""
    p = conn.execute("""SELECT p.*, b.holding_id FROM bond_payouts p JOIN bonds b ON b.id = p.bond_id
                        WHERE p.id = ?""", (payout_id,)).fetchone()
    if not p:
        return False
    with conn:
        conn.execute("DELETE FROM bond_payouts WHERE id = ?", (payout_id,))
        conn.execute("DELETE FROM transactions WHERE id IN (?, ?)", (p["interest_entry_id"], p["principal_entry_id"]))
        conn.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM transaction_tags)")
        _rebuild(conn, p["holding_id"])
    return True


def sell(conn, bond_id, day, paise, paid_until=None, today=None):
    """The bond was sold on `day` for `paise` (all its units). Payouts marked landed after the
    sale (but for ones still owed up to `paid_until`) have to be taken back first."""
    b = get(conn, bond_id, today)
    if not b:
        return None
    if day <= b["bought"]:
        raise ValidationError(f"{b['name']} was bought on {db.show_day(b['bought'])}; a sale comes after.")
    until = max(day, paid_until or day)
    late = conn.execute("SELECT due FROM bond_payouts WHERE bond_id = ? AND due > ? ORDER BY due LIMIT 1",
                        (bond_id, until)).fetchone()
    if late:
        raise ValidationError(f"The payout of {db.show_day(late['due'])} on {b['name']} is marked landed, "
                              "but it comes after the sale. Undo it first.")
    with conn:
        _drop_sale(conn, bond_id)
        entry = None
        if day >= b["in_bank_from"]:
            entry = _entry(conn, kind="from_wealth", amount=paise / 100, day=day, account_id=b["account_id"],
                           note=f"Sold {b['name']}")
            conn.execute("UPDATE transactions SET source_ref = ? WHERE id = ?", (f"bond-sale:{bond_id}", entry))
        conn.execute("UPDATE bonds SET sold_on = ?, sold_paise = ?, sold_paid_until = ?, sale_entry_id = ? WHERE id = ?",
                     (day, paise, paid_until if paid_until and paid_until > day else None, entry, bond_id))
        _rebuild(conn, b["holding_id"])
    return get(conn, bond_id, today)


def _drop_sale(conn, bond_id):
    row = conn.execute("SELECT sale_entry_id FROM bonds WHERE id = ?", (bond_id,)).fetchone()
    conn.execute("UPDATE bonds SET sold_on = NULL, sold_paise = NULL, sold_paid_until = NULL, sale_entry_id = NULL WHERE id = ?",
                 (bond_id,))
    if row and row["sale_entry_id"]:
        conn.execute("DELETE FROM transactions WHERE id = ?", (row["sale_entry_id"],))


def unsell(conn, bond_id):
    """Take a sale back: the bond is held again, and the sale's entry goes."""
    b = conn.execute("SELECT holding_id, sold_on FROM bonds WHERE id = ?", (bond_id,)).fetchone()
    if not b or not b["sold_on"]:
        return False
    with conn:
        _drop_sale(conn, bond_id)
        _rebuild(conn, b["holding_id"])
    return True


def entry_deleted(conn, txn_id):
    """Deleting a bond's entry in Spend: a payout's undoes that payout, a sale's the sale (True);
    what a bond cost is changed on the bond instead."""
    sold = conn.execute("SELECT id FROM bonds WHERE sale_entry_id = ?", (txn_id,)).fetchone()
    if sold:
        return unsell(conn, sold["id"])
    if conn.execute("SELECT 1 FROM bonds WHERE purchase_entry_id = ?", (txn_id,)).fetchone():
        raise ValidationError("This is what a bond cost. Change \"Paid from\" on the bond in Wealth > Platforms, or delete the bond.")
    p = conn.execute("SELECT id FROM bond_payouts WHERE ? IN (interest_entry_id, principal_entry_id)", (txn_id,)).fetchone()
    return undo(conn, p["id"]) if p else False


# ---------- what the bank says ----------

def at_bank(conn, *entry_ids):
    """Whether a merged bank statement has any of these entries: their figures are settled then,
    and a platform's report no longer changes them."""
    return any(conn.execute("SELECT 1 FROM statement_links WHERE transaction_id = ?", (i,)).fetchone() for i in entry_ids if i)


def take_bank(conn, entry_ids, paise, day, account_id, check=False):
    """Put a bank row's amount, day and account on the bond these entries came from (a payout's
    interest and principal, what it cost, or its sale) and on the entries. In a payout the
    interest takes the difference: TDS stays, and principal follows the bond's terms. Refuses what
    the bond cannot hold; with `check` nothing is written. Runs inside the caller's transaction."""
    ids = set(entry_ids)
    one = next(iter(ids))
    amounts = {one: paise}
    p = conn.execute("SELECT * FROM bond_payouts WHERE ? IN (interest_entry_id, principal_entry_id)", (one,)).fetchone()
    found = _bonds(conn, "WHERE id = ?", (p["bond_id"],)) if p else _bonds(conn, "WHERE ? IN (purchase_entry_id, sale_entry_id)", (one,))
    if not found or not ids <= ({p["interest_entry_id"], p["principal_entry_id"]} if p else {one}):
        raise ValidationError("These entries are not one payment of one bond; pair them one at a time.")
    b = found[0]
    if p:
        principal = p["principal_paise"] if p["principal_entry_id"] in ids else 0
        net = paise - principal
        if (net <= 0) if p["interest_entry_id"] in ids else net:
            raise ValidationError(f"{b['name']} brings back {ledger._inr(p['principal_paise'])} of principal here by its terms. "
                                  "If the bank is right, change when principal comes back on the bond first.")
        amounts = {p["interest_entry_id"]: net, p["principal_entry_id"]: principal}
        change = ("UPDATE bond_payouts SET interest_paise = ?, day = ? WHERE id = ?",
                  (net + p["tds_paise"] if p["interest_entry_id"] in ids else p["interest_paise"],
                   day if principal or not p["principal_entry_id"] else p["day"], p["id"]))
    elif b["purchase_entry_id"] == one:
        if day >= min(b["first_payout"], b["parts"][0][0], b["sold_on"] or "9999"):
            raise ValidationError(f"{b['name']} pays out or is sold before {db.show_day(day)}; check its dates first.")
        change = ("UPDATE bonds SET invested_paise = ?, bought = ?, paid_from = ? WHERE id = ?", (paise, day, account_id, b["id"]))
    else:
        until = b["sold_paid_until"] if b["sold_paid_until"] and b["sold_paid_until"] > day else None
        if day <= b["bought"] or conn.execute("SELECT 1 FROM bond_payouts WHERE bond_id = ? AND due > ?", (b["id"], until or day)).fetchone():
            raise ValidationError(f"{b['name']} was bought or paid out after {db.show_day(day)}; check its dates first.")
        change = ("UPDATE bonds SET sold_paise = ?, sold_on = ?, sold_paid_until = ? WHERE id = ?", (paise, day, until, b["id"]))
    if check:
        return
    conn.execute(*change)
    conn.executemany("UPDATE transactions SET amount_paise = ?, day = ?, account_id = ? WHERE id = ?",
                     [(amounts[i], day, account_id, i) for i in ids])
    _rebuild(conn, b["holding_id"])


# ---------- reading files with Gemini ----------

MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RELS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PRIVATE = {"name", "phone", "phone number", "mobile", "mobile number", "email", "e-mail", "email id", "pan",
           "address", "client id", "dp id", "date of birth"}
DATE_FORMATS = set(range(14, 23)) | set(range(27, 37)) | set(range(45, 48)) | set(range(50, 59))


def _date_styles(z):
    """Which cell styles show a number as a date."""
    try:
        root = ET.fromstring(z.read("xl/styles.xml"))
    except KeyError:
        return set()
    custom = {}
    for f in root.iter(f"{MAIN}numFmt"):
        code = re.sub(r'"[^"]*"|\[[^\]]*\]', "", f.get("formatCode", "")).lower()
        custom[int(f.get("numFmtId"))] = "d" in code or "y" in code
    xfs = root.find(f"{MAIN}cellXfs")
    styles = set()
    for i, xf in enumerate(xfs if xfs is not None else []):
        fmt = int(xf.get("numFmtId", 0))
        if fmt in DATE_FORMATS or custom.get(fmt):
            styles.add(i)
    return styles


def xlsx_rows(data):
    """A workbook's visible sheets: [(sheet name, [[(cell ref, text), ...] per row])], dates as YYYY-MM-DD."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        book = ET.fromstring(z.read("xl/workbook.xml"))
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    except (zipfile.BadZipFile, KeyError, ET.ParseError):
        raise ValidationError("That Excel file could not be read. Save it again as .xlsx and retry.")
    targets = {r.get("Id"): r.get("Target") for r in rels}
    strings = []
    if "xl/sharedStrings.xml" in z.namelist():
        strings = ["".join(t.text or "" for t in si.iter(f"{MAIN}t"))
                   for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(f"{MAIN}si")]
    dated = _date_styles(z)
    out = []
    for sheet in book.iter(f"{MAIN}sheet"):
        if sheet.get("state") in ("hidden", "veryHidden"):
            continue
        target = targets.get(sheet.get(f"{RELS}id"), "")
        path = target.lstrip("/") if target.startswith("/") else "xl/" + target
        try:
            root = ET.fromstring(z.read(path))
        except (KeyError, ET.ParseError):
            continue
        rows = []
        for row in root.iter(f"{MAIN}row"):
            cells = []
            for c in row.findall(f"{MAIN}c"):
                v, kind = c.find(f"{MAIN}v"), c.get("t")
                if kind == "inlineStr":
                    text = "".join(t.text or "" for t in c.iter(f"{MAIN}t"))
                elif v is None or v.text is None:
                    continue
                elif kind == "s":
                    text = strings[int(v.text)]
                elif kind in (None, "n") and int(c.get("s", 0)) in dated:
                    try:
                        text = (date(1899, 12, 30) + timedelta(days=float(v.text))).isoformat()
                    except (ValueError, OverflowError):
                        text = v.text
                else:
                    text = v.text
                text = " ".join(text.split())
                if text:
                    cells.append((c.get("r"), text))
            if cells:
                rows.append(cells)
        out.append((sheet.get("name"), rows))
    return out


def xlsx_text(data):
    """A workbook's visible sheets as plain rows ("A1=... | B1=..."), dates written out, rows
    naming the investor (name, phone, email, PAN) left out, long sheets cut short."""
    out = []
    for name, rows in xlsx_rows(data):
        lines, size, cut = [], 0, False
        for cells in rows:
            if cells[0][1].lower().rstrip(": ") in PRIVATE and len(cells) <= 3:
                continue
            line = " | ".join(f"{ref}={text}" for ref, text in cells)
            if len(lines) >= SHEET_ROWS or size + len(line) > SHEET_CHARS:
                cut = True
                break
            lines.append(line)
            size += len(line)
        if lines:
            out.append(f"--- sheet: {name}{' (cut short)' if cut else ''}\n" + "\n".join(lines))
    return "\n".join(out)


FILE_TYPES = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
              ".webp": "image/webp"}
TEXT_TYPES = (".csv", ".txt")

def prompt(today, places):
    """The prompt and its answer's schema live in budgy/prompts/bond_files.*."""
    return prompts.text("bond_files", today=today, places=", ".join(places) or "none")


def read_files(conn, files, fetch=None, today=None):
    """Send the files to Gemini; return {bonds: [form values], warnings}. Nothing is saved."""
    if not isinstance(files, list) or not files:
        raise ValidationError("Choose at least one file.")
    if len(files) > MAX_FILES:
        raise ValidationError(f"Choose up to {MAX_FILES} files at a time.")
    key = connections.get("gemini", "api_key")
    if not key:
        raise ValidationError("Add the Gemini API key in Prefs > Automation to read files.")
    today = (today or db.today()).isoformat()
    places = [r["name"] for r in conn.execute("SELECT DISTINCT name FROM places ORDER BY name")]
    parts = [{"text": prompt(today, places)}]
    for f in files:
        f = db.as_object(f)
        name = str(f.get("name") or "file")
        try:
            raw = base64.b64decode(str(f.get("data") or ""), validate=True)
        except ValueError:
            raise ValidationError(f"{name} could not be read.")
        ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
        if ext == ".xlsx":
            parts.append({"text": f"=== {name} (spreadsheet, as rows)\n{xlsx_text(raw)}"})
        elif ext in TEXT_TYPES:
            parts.append({"text": f"=== {name}\n{raw.decode('utf-8', errors='replace')[:SHEET_CHARS * 2]}"})
        elif ext in FILE_TYPES:
            parts.append({"text": f"=== {name}"})
            parts.append({"inline_data": {"mime_type": FILE_TYPES[ext], "data": base64.b64encode(raw).decode()}})
        elif ext == ".xls":
            raise ValidationError(f"{name} is an old .xls file; open it and save it as .xlsx.")
        else:
            raise ValidationError(f"{name}: use Excel (.xlsx), CSV, PDF or a screenshot.")
    url = ai.GEMINI_URL.format(model=ai.gemini_model())
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseMimeType": "application/json", "responseSchema": prompts.schema("bond_files"), "temperature": 0}}
    send = fetch or (lambda url, body, key: ai.gemini_http(url, body, key, timeout=120))   # files take longer than a note
    try:
        status, text = send(url, body, key)
        for wait in ai.RETRY_WAITS:
            if status not in ai.BUSY:
                break
            time.sleep(wait)
            status, text = send(url, body, key)
    except ai.ProviderError as e:
        raise ValidationError(str(e))
    if status == 429:
        raise ValidationError("Gemini's free-tier limit is used up for now; try again later.")
    if status != 200:
        raise ValidationError(f"Gemini could not read them ({status}: {ai.why(text)}).")
    try:
        found = json.loads(json.loads(text)["candidates"][0]["content"]["parts"][0]["text"])
    except (ValueError, KeyError, IndexError, TypeError):
        raise ValidationError("Gemini's reply could not be read; try again.")
    return {"bonds": [_form(conn, b) for b in found.get("bonds") or [] if isinstance(b, dict) and b.get("name")],
            "warnings": [str(w) for w in found.get("warnings") or []][:20]}


def _form(conn, g):
    """Gemini's bond as the form's values; anything malformed is left empty for you to fill."""
    def day(v):
        try:
            return datetime.strptime(str(v), "%Y-%m-%d").date().isoformat()
        except ValueError:
            return ""

    def num(v):
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 else ""

    parts = [{"day": day(p.get("day")), "percent": num(p.get("percent"))}
             for p in g.get("parts") or [] if isinstance(p, dict)]
    parts = [p for p in parts if p["day"] and p["percent"] != ""]
    place = None
    if g.get("platform"):
        wanted = str(g["platform"]).lower()
        place = next((r["id"] for r in conn.execute("SELECT id, name FROM places")
                      if r["name"].lower() in wanted or wanted in r["name"].lower()), None)
    months = g.get("months") if g.get("months") in FREQUENCIES else ""
    isin = re.sub(r"\s", "", str(g.get("isin") or "")).upper()
    return {
        "name": str(g.get("name"))[:60], "isin": isin if re.fullmatch(r"[A-Z0-9]{12}", isin) else "",
        "place_id": place or "", "units": num(g.get("units")), "face": num(g.get("face_value")),
        "invested": num(g.get("invested")), "bought": day(g.get("bought")), "coupon": num(g.get("coupon")),
        "coupon_worked_out": bool(g.get("coupon_worked_out")), "months": months,
        "first_payout": day(g.get("first_payout")), "period_start": day(g.get("period_start")),
        "principal": "parts" if len(parts) > 1 else "maturity",
        "maturity": parts[-1]["day"] if parts else "", "parts": parts if len(parts) > 1 else [],
        "tds": num(g.get("tds")), "yield": num(g.get("yield")), "notes": str(g.get("notes") or "")[:200],
    }
