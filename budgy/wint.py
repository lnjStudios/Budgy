"""Wint Wealth's Master Report (.xlsx) read into a person's bonds there: the file wins.

Read with plain code, no model: the report's tables have fixed headings, found by their
names wherever they sit (each financial year repeats its table):

    Investment Summary   name, ISIN, units, paid, face value, bought, maturity, XIRR, frequencies
    Repayment Summary    every payout that landed: day, principal, interest before TDS, TDS
    Sell Summary         bonds sold: day, units, what they fetched
    Upcoming Cashflow    every payout still to come (a sold bond's last ones carry no ISIN)

From those each bond's terms are worked out: payouts fall on the maturity's day of the month
(a payout lands a day or two early; it belongs to the nearest such day), principal comes back
as the report shows (a sold bond keeps parts already saved when they agree with it), TDS is
the usual share held back, and the coupon, which the report never states, is the rate (with
the first period's start) that rebuilds the most payouts to the paisa through bonds.schedule.

sync() then makes Budgy agree with the file: missing bonds are added (a matured one too, for
the history), terms are rewritten, sales recorded, payouts on or after a bond's `in_bank_from`
marked landed with the real amounts (logging their entries), and ones Budgy marked landed
that the file does not show are taken back. Payouts before `in_bank_from` stay counted at
the schedule's amounts, as always. All of it happens or none of it does, and what changed is
kept as the bonds holding's last sync report.
"""

import calendar
import re
import sqlite3
import statistics
from collections import Counter
from datetime import date, datetime

from . import bonds, db, wealth
from .db import ValidationError

PLACE = "Wint Wealth"
ISIN = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")
SOURCE = "Wint Wealth report"
FREQUENCY = {"month": 1, "quarter": 3, "half": 6, "semi": 6, "year": 12, "annual": 12}
EVERY = re.compile(r"every\s*(\d+)\s*m")       # "Every 9M", "every 3 months"

# Each table by the headings it must have (lower case); columns are found by heading. The
# upcoming table has every heading the repayment one has, so it is tried first.
TABLES = {
    "upcoming": ("name of bond", "isin", "date", "principal repaid", "interest paid (before tds deduction)", "transactiontype"),
    "invest": ("bond name", "isin", "no. of units", "invested amount", "date of investment"),
    "repaid": ("date", "name of bond", "isin", "principal repaid", "interest paid (before tds deduction)"),
    "sold": ("date", "isin", "bond name", "sold amount"),
}


# ---------- reading the file ----------

def _col(ref):
    return re.match(r"[A-Z]+", ref).group(0)


def _num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _date(v):
    v = str(v or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d-%b-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            pass
    return None


def read(data):
    """The report's tables as lists of rows keyed by heading, and the day it was made."""
    found = {k: [] for k in TABLES}
    made = None
    for _, rows in bonds.xlsx_rows(data):
        heads, kind = None, None
        for cells in rows:
            texts = [t for _, t in cells]
            if texts[0].lower().startswith("date of report generation") and len(texts) > 1:
                made = _date(texts[1]) or made
            low = {t.lower() for t in texts}
            match = next((k for k, need in TABLES.items() if set(need) <= low), None)
            if match:
                kind, heads = match, {}
                for ref, t in cells:
                    heads.setdefault(t.lower(), _col(ref))   # the leftmost of a repeated heading
                continue
            if not kind:
                continue
            row = {h: next((t for ref, t in cells if _col(ref) == c), "") for h, c in heads.items()}
            name = row.get("bond name") or row.get("name of bond")
            # A bond's line has its ISIN; a sold bond's last upcoming payouts carry only name and date.
            # Totals, notes and disclaimers under a table have neither.
            if ISIN.fullmatch(row.get("isin", "")) or (kind == "upcoming" and name and _date(row.get("date"))):
                found[kind].append(row)
    if not found["invest"]:
        raise ValidationError("This does not look like Wint Wealth's Master Report: its Investment Summary was not found. "
                              "Download the Master Report (the consolidated sheet) under Reports in Wint.")
    return found, made


# ---------- working out each bond's terms ----------

def _snap(d, day):
    """The scheduled day a payout landing on `d` belongs to: the nearest `day` of a month."""
    best = None
    for k in (-1, 0, 1):
        m = d.month - 1 + k
        y, m = d.year + m // 12, m % 12 + 1
        c = date(y, m, min(day, calendar.monthrange(y, m)[1]))
        if best is None or abs((c - d).days) < abs((best - d).days):
            best = c
    return best


def _months(text, name):
    low = str(text or "").lower()
    every = EVERY.search(low)
    months = int(every.group(1)) if every else next((m for word, m in FREQUENCY.items() if word in low), None)
    if months not in bonds.FREQUENCIES:
        raise ValidationError(f"{name}: interest paid \"{text}\" is not a frequency Budgy keeps; not read (add it by hand)")
    return months


def _paise(rupees):
    return round((rupees or 0) * 100)


def _parts(face_total, events, maturity, existing):
    """Principal back as [[day, % of face]]. Days the report does not reach (a sold bond's later
    ones) come as one part at maturity, unless parts already saved agree with what it shows."""
    known = [[d, round(p / face_total * 100, 6)] for d, p in sorted(events.items())]
    total = sum(p for _, p in known)
    if existing and abs(sum(p for _, p in existing) - 100) < 0.001:
        saved = {d: p for d, p in existing}
        if all(abs(saved.get(d, -1) - p) < 0.01 for d, p in known):
            return existing
    parts = [x[:] for x in known]
    if 100 - total > 0.0001:
        last = maturity.isoformat()
        if parts and parts[-1][0] == last:
            parts[-1][1] += 100 - total
        else:
            parts.append([last, 100 - total])
    if parts:
        parts[-1][1] = round(parts[-1][1] + 100 - sum(p for _, p in parts), 6)
    return parts


def _fit(terms, observed, existing):
    """The coupon and first period's start that rebuild the most payouts to the paisa."""
    units, face = terms["units"], terms["face_paise"]
    parts = [(date.fromisoformat(d), p) for d, p in terms["parts"]]
    first = date.fromisoformat(terms["first_payout"])

    def out_unit(day):   # face per unit still out on `day`
        return face - sum(face * p / 100 for d, p in parts if d <= day)

    dues = sorted(observed)
    rates = []
    for prev, due in zip(dues, dues[1:]):
        days = (due - prev).days
        if days > 0 and out_unit(prev) > 0 and observed[due]["interest"] > 0:
            rates.append(observed[due]["interest"] / units * 36500 / (out_unit(prev) * days))
    if not rates and observed.get(first, {}).get("interest"):
        days = (first - bonds.add_months(first, -terms["months"])).days
        rates.append(observed[first]["interest"] / units * 36500 / (face * days))
    if not rates:
        return existing.get("coupon") or 0, existing.get("period_start") or bonds.add_months(first, -terms["months"]).isoformat()
    est = round(statistics.median(rates), 2)
    coupons = {round(est + j / 100, 2) for j in range(-15, 16)} | ({existing["coupon"]} if existing.get("coupon") else set())
    default = bonds.add_months(first, -terms["months"])
    starts = {default}
    if observed.get(first, {}).get("interest") and est:
        days = round(observed[first]["interest"] / units * 36500 / (face * est))
        starts |= {date.fromordinal(first.toordinal() - days + k) for k in range(-3, 4)}
    if existing.get("period_start"):
        starts.add(date.fromisoformat(existing["period_start"]))
    best, best_score = None, None
    for c in sorted(coupons):
        if c <= 0:
            continue
        for s in sorted(starts):
            if s >= first:
                continue
            rows = {r["due"]: r["interest_paise"] for r in bonds.schedule({**terms, "coupon": c, "period_start": s.isoformat()})}
            exact, off = 0, 0
            for due, o in observed.items():
                got = rows.get(due.isoformat())
                diff = 10 ** 6 if got is None else abs(got - o["interest"])
                exact += diff == 0
                off += diff
            mine = c == existing.get("coupon") and s.isoformat() == existing.get("period_start")
            score = (exact, -off, mine, s == default, -abs(c - est))
            if best_score is None or score > best_score:
                best, best_score = (c, s.isoformat()), score
    return best


def terms(row, repaid, upcoming, sold, existing=None):
    """One bond's terms (the bond form's values) from the report, the payouts it shows
    {due: {...}}, its sale, and notes on anything not worked out exactly."""
    existing = existing or {}
    notes = []
    units = int(_num(row["no. of units"]) or 0)
    maturity = _date(row.get("maturity date"))
    bought = _date(row["date of investment"])
    face_total = _paise(_num(row.get("face value")))
    if not units or not maturity or not bought or not face_total:
        raise ValidationError(f"{row['bond name']}: units, face value, purchase or maturity date is missing in the report.")
    day = maturity.day
    observed = {}
    for r, landed in [(r, True) for r in repaid] + [(r, False) for r in upcoming]:
        when = _date(r["date"])
        if not when:
            continue
        due = _snap(when, day)
        o = observed.setdefault(due, {"interest": 0, "tds": 0, "principal": 0, "landed": None})
        o["interest"] += _paise(_num(r.get("interest paid (before tds deduction)")))
        o["tds"] += _paise(_num(r.get("tds deducted") or r.get("tds")))
        o["principal"] += _paise(_num(r.get("principal repaid")))
        if landed:
            o["landed"] = when.isoformat()
    events = {d.isoformat(): o["principal"] for d, o in observed.items() if o["principal"]}
    parts = _parts(face_total, events, maturity, existing.get("parts"))
    if not observed:
        raise ValidationError(f"{row['bond name']}: the report shows no payouts for it, so its schedule cannot be worked out.")
    first = min(observed)
    shares = [round(o["tds"] / o["interest"] * 100) for o in observed.values() if o["interest"]]
    tds = Counter(shares).most_common(1)[0][0] if shares else 10
    b = {"units": units, "face_paise": round(face_total / units), "months": _months(row.get("frequency of interest payment"), row["bond name"]),
         "first_payout": first.isoformat(), "parts": parts, "tds": tds}
    coupon, start = _fit(b, observed, existing)
    rows = {r["due"]: r for r in bonds.schedule({**b, "coupon": coupon, "period_start": start})}
    off = [d for d, o in observed.items() if rows.get(d.isoformat(), {}).get("interest_paise") != o["interest"]]
    if off:
        gap = max(abs((rows.get(d.isoformat(), {}).get("interest_paise") or 0) - observed[d]["interest"]) for d in off)
        notes.append(f"coupon {coupon:g}% worked out from its payouts; the schedule is off Wint's on {len(off)} of "
                     f"{len(observed)} by up to ₹{gap / 100:,.2f} (payouts logged use Wint's figures)")
    sale = None
    if sold:
        n = sum(int(_num(s.get("no of units")) or 0) for s in sold)
        if n == units:
            sale = {"day": max(_date(s["date"]) for s in sold).isoformat(),
                    "paise": sum(_paise(_num(s.get("sold amount"))) for s in sold)}
            later = [d for d in observed if d.isoformat() > sale["day"]]
            sale["paid_until"] = max(later).isoformat() if later else None
        else:
            notes.append(f"{n} of {units} units sold: a part sale is not handled; change the bond by hand")
    form = {
        "name": row["bond name"][:60], "isin": row.get("isin", ""), "units": units, "face": b["face_paise"] / 100,
        "invested": _num(row["invested amount"]), "bought": bought.isoformat(), "coupon": coupon, "months": b["months"],
        "first_payout": b["first_payout"], "period_start": start, "principal": "parts",
        "parts": [{"day": d, "percent": p} for d, p in parts], "tds": tds,
        "yield": _num(str(row.get("xirr", "")).rstrip("%")),
    }
    return form, observed, sale, notes


# ---------- making Budgy agree ----------

def _place(conn, person_id):
    """The person's Wint place: one named like it, else a new one."""
    for p in wealth.places(conn, person_id):
        if "wint" in p["name"].lower():
            return p["id"]
    return wealth.add_place(conn, {"name": PLACE, "kind": "platform", "person_id": person_id})["id"]


def _state(conn, place_id, person_id, today):
    out = {}
    for b in bonds._bonds(conn, "WHERE place_id = ? AND person_id = ?", (place_id, person_id)):
        v = bonds.view(conn, b, today)
        out[b["id"]] = {"name": b["name"], "isin": b["isin"], "units": b["units"], "out": v["out_paise"],
                        "sold": b.get("sold_on"), "matured": v["matured"], "coupon": b["coupon"],
                        "invested": b["invested_paise"], "parts": b["parts"], "tds": b["tds"],
                        "first_payout": b["first_payout"], "period_start": b["period_start"],
                        "landed": {p["due"]: dict(p) for p in conn.execute("SELECT * FROM bond_payouts WHERE bond_id = ?", (b["id"],))}}
    return out


def _inr(paise):
    return f"₹{paise / 100:,.2f}".replace(".00", "")


def _account(conn, person_id, place_bonds):
    if place_bonds:
        return place_bonds[0]["account_id"]
    row = conn.execute("SELECT default_account_id FROM people WHERE id = ?", (person_id,)).fetchone()
    if row and row[0]:
        return row[0]
    row = conn.execute("SELECT id FROM accounts WHERE person_id = ? ORDER BY id LIMIT 1", (person_id,)).fetchone()
    if not row:
        raise ValidationError("This person has no Spend account for payouts to land in; add one in Plan first.")
    return row[0]


def sync(conn, person_id, data, today=None):
    """Read the report into the person's Wint bonds; returns the report of what changed."""
    today = today or db.today()
    person_id = db.clean_ref(conn, "people", person_id, "Choose whose bonds these are.")
    found, made = read(data)
    if made and made > today:
        raise ValidationError("This report is dated after today; check the computer's date.")
    place_id = _place(conn, person_id)
    place_bonds = bonds._bonds(conn, "WHERE place_id = ? AND person_id = ?", (place_id, person_id))
    account = _account(conn, person_id, place_bonds)
    start = min((b["in_bank_from"] for b in place_bonds), default=(made or today).isoformat())
    before = _state(conn, place_id, person_id, today)
    holding_before = sum(v["out"] for v in before.values())

    by_isin = Counter(r.get("isin") for r in found["invest"])
    changes, warnings, plans = [], [], []
    rows = []
    for row in found["invest"]:
        if by_isin[row.get("isin")] > 1:
            warnings.append(f"{row['bond name']} was bought more than once; not read (keep it by hand)")
        else:
            rows.append(row)
    matched = _match(rows, place_bonds)
    orphans = _orphans(found, rows)
    for row in rows:
        isin = row["isin"]
        mine = matched.get(isin)
        repaid = [r for r in found["repaid"] if r.get("isin") == isin]
        upcoming = [r for r in found["upcoming"] if r.get("isin") == isin] + orphans.get(isin, [])
        sold = [r for r in found["sold"] if r.get("isin") == isin]
        try:
            form, observed, sale, notes = terms(row, repaid, upcoming, sold, mine)
        except ValidationError as err:
            warnings.append(str(err))
            continue
        plans.append((row, mine, form, observed, sale, notes))
    if not plans:
        raise ValidationError("No bond in the report could be read. " + " ".join(warnings))

    # All or nothing: work on the database, and put it back as it was if anything fails.
    keep = sqlite3.connect(":memory:")
    conn.commit()
    conn.backup(keep)
    try:
        for row, mine, form, observed, sale, notes in plans:
            _apply(conn, row, mine, form, observed, sale, notes, place_id, person_id, account, start, today, changes, warnings)
        names = {p[1]["id"] for p in plans if p[1]}
        for b in place_bonds:
            if b["id"] not in names:
                warnings.append(f"{b['name']} is in Budgy but not in Wint's report; left as it is")
    except Exception:
        keep.backup(conn)
        raise
    finally:
        keep.close()

    after = _state(conn, place_id, person_id, today)
    rows = _rows(before, after)
    holding = conn.execute("""SELECT h.id FROM holdings h WHERE h.place_id = ? AND h.person_id = ? AND h.asset_class = 'bonds'
                              AND EXISTS (SELECT 1 FROM bonds WHERE holding_id = h.id)""", (place_id, person_id)).fetchone()
    report = {"source": SOURCE, "as_of": (made or today).isoformat(),
              "before_paise": holding_before, "after_paise": sum(v["out"] for v in after.values()),
              "rows": rows, "changes": changes, "warnings": warnings}
    # A sync that changed nothing leaves the last report as it was.
    unchanged = not changes and all(r["status"] == "same" for r in rows)
    if holding and not unchanged:
        wealth.store_report(conn, holding["id"], report)
    return {**report, "holding_id": holding and holding["id"], "unchanged": unchanged}


def _match(rows, place_bonds):
    """Each report row's bond in Budgy, by ISIN; at most one row per bond. Two bonds can share a
    name (Rupeek Capital twice, under two ISINs), so a name only finds a bond saved without an
    ISIN and not taken already, bought the same day first."""
    out, taken = {}, set()
    for row in rows:
        b = next((b for b in place_bonds if b["isin"] == row["isin"]), None)
        if b:
            out[row["isin"]] = b
            taken.add(b["id"])
    for row in rows:
        if row["isin"] in out:
            continue
        bought = _date(row["date of investment"])
        same = [b for b in place_bonds if b["id"] not in taken and not b["isin"]
                and b["name"].lower() == row["bond name"].lower()]
        same.sort(key=lambda b: (b["bought"] != (bought and bought.isoformat()), b["id"]))
        if same:
            out[row["isin"]] = same[0]
            taken.add(same[0]["id"])
    return out


def _orphans(found, rows):
    """A sold bond's last upcoming payouts carry only its name: each goes to one bond of that
    name (by ISIN), a sold one first, then the one whose payout day it lands nearest."""
    sold = {r.get("isin") for r in found["sold"]}
    out = {}
    for r in found["upcoming"]:
        when = _date(r.get("date"))
        same = [x for x in rows if x["bond name"].lower() == r.get("name of bond", "").lower()]
        if r.get("isin") or not when or not same:
            continue

        def gap(x):
            m = _date(x.get("maturity date"))
            return abs((_snap(when, m.day) - when).days) if m else 99

        best = min(same, key=lambda x: (x["isin"] not in sold, gap(x)))
        out.setdefault(best["isin"], []).append(r)
    return out


def _apply(conn, row, mine, form, observed, sale, notes, place_id, person_id, account, start, today, changes, warnings):
    name = form["name"]
    for n in notes:
        warnings.append(f"{name}: {n}")
    base = {**form, "place_id": place_id, "person_id": person_id}
    if mine:
        base.update(account_id=mine["account_id"], paid_from=mine["paid_from"] or "", in_bank_from=mine["in_bank_from"],
                    note=mine["note"])
    else:
        bought_tracked = form["bought"] >= start
        base.update(account_id=account, paid_from=account if bought_tracked else "", in_bank_from=start, note="")
    in_bank = base["in_bank_from"]
    redone, sale_settled = {}, False
    wanted = {d.isoformat(): o for d, o in observed.items() if o["landed"] and d.isoformat() >= in_bank}

    if mine:
        bond_id = mine["id"]
        # What a merged bank statement has settled stays as the bank had it.
        if bonds.at_bank(conn, mine["purchase_entry_id"]):
            base.update(invested=mine["invested_paise"] / 100, bought=mine["bought"])
        sale_settled = bonds.at_bank(conn, mine["sale_entry_id"])
        if mine.get("sold_on") and not sale and not sale_settled:
            bonds.unsell(conn, bond_id)
            changes.append(f"{name}: sale taken back (not in the report)")
        # Payouts marked landed that the report shows otherwise, or not at all, are taken back
        # (the ones it shows otherwise are logged again below, as it has them).
        for p in conn.execute("SELECT * FROM bond_payouts WHERE bond_id = ? AND due >= ?", (bond_id, in_bank)).fetchall():
            if bonds.at_bank(conn, p["interest_entry_id"], p["principal_entry_id"]):
                continue
            w = wanted.get(p["due"])
            if not w or (w["landed"], w["interest"], w["tds"]) != (p["day"], p["interest_paise"], p["tds_paise"]):
                bonds.undo(conn, p["id"])
                if not w:
                    changes.append(f"{name}: payout of {db.show_day(p['due'])} taken back (not in the report)")
                else:
                    redone[p["due"]] = p
        old = bonds.get(conn, bond_id, today)
        bonds.update(conn, bond_id, base, today)
        new = bonds.get(conn, bond_id, today)
        diff = _diff(old, new)
        if diff:
            changes.append(f"{name}: {'; '.join(diff)}")
    else:
        bond_id = bonds.add(conn, base, today)["id"]
        changes.append(f"{name}: added ({form['units']} unit{'' if form['units'] == 1 else 's'}, {_inr(round(form['invested'] * 100))} paid on "
                       f"{db.show_day(form['bought'])})" + (f", {_inr(round(form['invested'] * 100))} taken from its account"
                                                            if base["paid_from"] else ""))
    # Payouts already in the bank before Budgy: Wint's real figures replace the schedule's.
    earlier = sum(bonds.record(conn, bond_id, d.isoformat(), o["interest"], o["tds"], today)
                  for d, o in sorted(observed.items())
                  if o["landed"] and d.isoformat() < in_bank and _in_schedule(conn, bond_id, d.isoformat(), today))
    if earlier:
        changes.append(f"{name}: {earlier} earlier payout{'s' if earlier > 1 else ''} set to Wint's figures")
    landed = {p["due"] for p in conn.execute("SELECT due FROM bond_payouts WHERE bond_id = ?", (bond_id,))}
    schedule = {r["due"]: r for r in bonds.get(conn, bond_id, today)["payouts"]}
    for due, o in sorted(wanted.items()):
        if due in landed:
            continue
        s = schedule.get(due)
        if not s or s["status"] != "waiting":
            warnings.append(f"{name}: the payout of {db.show_day(due)} has no place in its schedule; not logged")
            continue
        if abs(s["principal_paise"] - o["principal"]) > form["units"]:
            warnings.append(f"{name}: {db.show_day(due)} brought {_inr(o['principal'])} of principal, the schedule says "
                            f"{_inr(s['principal_paise'])}")
        bonds.payout(conn, bond_id, {"due": due, "day": o["landed"], "interest": o["interest"] / 100,
                                     "tds": o["tds"] / 100, "principal": s["principal_paise"] / 100}, today)
        lands = _inr(o["interest"] - o["tds"] + s["principal_paise"])
        was = redone.get(due)
        if was:
            fixed = [f"landed {db.show_day(o['landed'])}, not {db.show_day(was['day'])}" if was["day"] != o["landed"] else "",
                     f"interest {_inr(o['interest'])}, not {_inr(was['interest_paise'])}" if was["interest_paise"] != o["interest"] else "",
                     f"TDS {_inr(o['tds'])}, not {_inr(was['tds_paise'])}" if was["tds_paise"] != o["tds"] else ""]
            changes.append(f"{name}: payout of {db.show_day(due)} corrected: {', '.join(f for f in fixed if f)}")
        else:
            changes.append(f"{name}: payout of {db.show_day(o['landed'])} logged, {lands} in the bank")
    if sale and not sale_settled:
        b = conn.execute("SELECT sold_on, sold_paise, sold_paid_until FROM bonds WHERE id = ?", (bond_id,)).fetchone()
        if (b["sold_on"], b["sold_paise"], b["sold_paid_until"]) != (sale["day"], sale["paise"], sale["paid_until"]):
            bonds.sell(conn, bond_id, sale["day"], sale["paise"], sale["paid_until"], today)
            logged = sale["day"] >= in_bank
            changes.append(f"{name}: sold on {db.show_day(sale['day'])} for {_inr(sale['paise'])}"
                           + (", logged back to its account" if logged else ""))


def _in_schedule(conn, bond_id, due, today):
    return any(r["due"] == due and r["status"] == "before" for r in bonds.get(conn, bond_id, today)["payouts"])


FIELDS = (("units", "units", str), ("invested_paise", "paid", _inr), ("bought", "bought", db.show_day),
          ("coupon", "coupon", lambda c: f"{c:g}%"), ("months", "paid", lambda m: bonds.FREQUENCIES[m].lower()),
          ("first_payout", "first payout", db.show_day), ("period_start", "interest from", db.show_day),
          ("tds", "TDS", lambda t: f"{t:g}%"), ("isin", "ISIN", str), ("name", "name", str))


def _diff(old, new):
    out = [f"{label} {fmt(old[k])} → {fmt(new[k])}" for k, label, fmt in FIELDS if old[k] != new[k]]
    if old["parts"] != new["parts"]:
        show = lambda parts: ", ".join(f"{p:g}% {db.show_day(d)}" for d, p in parts)
        out.append(f"principal back {show(old['parts'])} → {show(new['parts'])}")
    return out


def _rows(before, after):
    """One line per bond: units held and principal out before and after, and what happened to it."""
    held = lambda v: 0 if v["sold"] else v["units"]
    rows = []
    for bond_id in sorted(set(before) | set(after), key=lambda i: (after.get(i) or before[i])["name"]):
        a, b = after.get(bond_id), before.get(bond_id)
        x = a or b
        if not b:
            status = "added, sold" if a["sold"] else "added, matured" if a["matured"] else "added"
        elif not a:
            status = "removed"
        elif a["sold"] and not b["sold"]:
            status = "sold"
        elif a["matured"] and not b["matured"]:
            status = "matured"
        elif (held(b), b["out"]) != (held(a), a["out"]):
            status = "changed"
        else:
            status = "same"        # terms or payouts may have changed; the changes list says so
        rows.append({"name": x["name"], "detail": x["isin"], "status": status,
                     "before_qty": b and held(b), "after_qty": a and held(a),
                     "before_paise": b and b["out"], "after_paise": a and a["out"]})
    return rows
