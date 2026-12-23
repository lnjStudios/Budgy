"""The salaried plan: a fixed monthly income baseline, the commitments that come
out of it, and what is left to spend.

    baseline  -  needs (rent, EMI, bills)  -  wants (Netflix, YouTube Premium)
              -  investments (SIP, RD)  =  free to spend

Everything is worked out on calendar months. Every commitment is filed under the
fixed-costs category (`db.fixed_category`, one per person); spending logged there is treated as a
commitment being paid, so it is not counted a second time against "free to spend".
"""

import calendar
import sqlite3
from datetime import date, timedelta

from . import db, goals, ledger, wealth
from .db import ValidationError
from .ledger import days_elapsed, month_bounds, owner_filter

COMMITMENT_KINDS = ("need", "want", "invest")
EVERY_DAYS = (7, 366)   # how far apart a commitment every few days may be


def _person_filter(who, column="person_id"):
    return (f" AND {column} = ?", [who]) if who is not None else ("", [])


# ---------- income baseline ----------

def _clean_income(conn, data):
    data = db.as_object(data)
    i = {
        "person_id": db.clean_ref(conn, "people", data.get("person_id"), "Choose whose income this is."),
        "label": db.clean_name(data.get("label") or "Salary", "income"),
        "monthly_paise": db.to_paise(data.get("amount"), "monthly amount"),
        "payday": db.clean_day_of_month(data.get("payday"), required=True),
        "effective_from": db.clean_month(data.get("effective_from")),
        "account_id": db.clean_ref(conn, "accounts", data.get("account_id"), "Choose the account it is credited to.",
                                   required=False),
    }
    if i["account_id"] and conn.execute("SELECT person_id FROM accounts WHERE id = ?",
                                        (i["account_id"],)).fetchone()[0] != i["person_id"]:
        raise ValidationError("Choose one of their own accounts for it to be credited to.")
    return i


def set_income(conn, data):
    """Add an income line, or a new figure for an existing one from a given month."""
    i = _clean_income(conn, data)
    with conn:
        conn.execute(
            """INSERT INTO incomes (person_id, label, monthly_paise, payday, effective_from, account_id)
               VALUES (:person_id, :label, :monthly_paise, :payday, :effective_from, :account_id)
               ON CONFLICT (person_id, label, effective_from)
               DO UPDATE SET monthly_paise = excluded.monthly_paise, payday = excluded.payday,
                             account_id = excluded.account_id""", i)
        i["landed"] = _land_actuals(conn, i)
    return i


def update_income(conn, income_id, data):
    if not conn.execute("SELECT 1 FROM incomes WHERE id = ?", (income_id,)).fetchone():
        return None
    i = _clean_income(conn, data)
    try:
        with conn:
            conn.execute(
                """UPDATE incomes SET person_id = :person_id, label = :label,
                   monthly_paise = :monthly_paise, payday = :payday,
                   effective_from = :effective_from, account_id = :account_id WHERE id = :id""", {**i, "id": income_id})
            i["landed"] = _land_actuals(conn, i)
    except sqlite3.IntegrityError:
        raise ValidationError("There is already a figure for that income starting that month.")
    return i


def set_account(conn, income_id, data):
    """Where an income line is credited (Plan's "Mark as salary account", or the account picked
    when a figure is saved): set on the row and the line's later rows, which then land the figures
    typed while it had none (`_land_actuals`). An empty account_id: not tracked in Accounts."""
    line = conn.execute("SELECT * FROM incomes WHERE id = ?", (income_id,)).fetchone()
    if not line:
        return None
    data = db.as_object(data)
    account_id = db.clean_ref(conn, "accounts", data.get("account_id"), "Choose the account it is credited to.", required=False)
    account = account_id and conn.execute("SELECT name, person_id FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if account and account["person_id"] != line["person_id"]:
        raise ValidationError("Choose one of their own accounts for it to be credited to.")
    rows = conn.execute("SELECT * FROM incomes WHERE person_id = ? AND lower(label) = lower(?) AND effective_from >= ? ORDER BY effective_from",
                        (line["person_id"], line["label"], line["effective_from"])).fetchall()
    landed = 0
    with conn:
        for r in rows:
            conn.execute("UPDATE incomes SET account_id = ? WHERE id = ?", (account_id, r["id"]))
            landed += _land_actuals(conn, {**dict(r), "account_id": account_id})
    return {"income_id": income_id, "account_id": account_id, "account": account and account["name"], "landed": landed}


def _land_actuals(conn, i):
    """Figures typed for a line while it had no account count only in Plan; once it has one, each
    gets its income entry there: an unclaimed income entry of the same amount a few days around is
    linked (a salary logged by hand or from a statement), else one is made on the figure's day.
    Only months this row of the line is in force. Returns how many were landed. No commit."""
    if not i["account_id"]:
        return 0
    later = conn.execute("""SELECT MIN(effective_from) FROM incomes WHERE person_id = ? AND lower(label) = lower(?)
                            AND effective_from > ?""", (i["person_id"], i["label"], i["effective_from"])).fetchone()[0]
    waiting = conn.execute(
        """SELECT a.income_id, a.month, a.day, a.amount_paise FROM income_actuals a JOIN incomes l ON l.id = a.income_id
           WHERE l.person_id = ? AND lower(l.label) = lower(?) AND a.transaction_id IS NULL AND a.amount_paise > 0
             AND a.month >= ? AND (? IS NULL OR a.month < ?)""",
        (i["person_id"], i["label"], i["effective_from"], later, later)).fetchall()
    for a in waiting:
        found = conn.execute(
            """SELECT id FROM transactions WHERE kind = 'income' AND status = 'confirmed' AND account_id = ? AND amount_paise = ?
                 AND day BETWEEN date(?, '-3 days') AND date(?, '+3 days')
                 AND id NOT IN (SELECT transaction_id FROM income_actuals WHERE transaction_id IS NOT NULL)
               ORDER BY abs(julianday(day) - julianday(?)) LIMIT 1""",
            (i["account_id"], a["amount_paise"], a["day"], a["day"], a["day"])).fetchone()
        txn = found[0] if found else ledger.insert_transaction(conn, ledger._clean_transaction(conn, {
            "amount": a["amount_paise"] / 100, "day": a["day"], "kind": "income", "account_id": i["account_id"],
            "category_id": _income_category(conn, i["person_id"], i["label"]), "note": i["label"]}))
        conn.execute("UPDATE income_actuals SET transaction_id = ? WHERE income_id = ? AND month = ?", (txn, a["income_id"], a["month"]))
    return len(waiting)


def delete_income(conn, income_id):
    """Remove one figure. Its months' actuals move to another figure of the same line, if any;
    with the last one gone they go, but the entries they logged stay (the money did come)."""
    row = conn.execute("SELECT person_id, label FROM incomes WHERE id = ?", (income_id,)).fetchone()
    if not row:
        return False
    with conn:
        other = conn.execute("""SELECT id FROM incomes WHERE person_id = ? AND label = ? AND id != ?
                                ORDER BY effective_from DESC""", (row["person_id"], row["label"], income_id)).fetchone()
        if other:
            conn.execute("UPDATE OR IGNORE income_actuals SET income_id = ? WHERE income_id = ?", (other[0], income_id))
        return conn.execute("DELETE FROM incomes WHERE id = ?", (income_id,)).rowcount > 0


def _actuals(conn, month):
    """{(person_id, label lowercased): actual} for `month`. An actual that logged an entry is
    worth what the entry says now (it may have been edited in Spend)."""
    return {(r["person_id"], r["label"].lower()): dict(r) for r in conn.execute(
        """SELECT o.person_id, o.label, a.income_id, a.day, a.transaction_id,
                  COALESCE(t.amount_paise, a.amount_paise) AS amount_paise
           FROM income_actuals a JOIN incomes o ON o.id = a.income_id
           LEFT JOIN transactions t ON t.id = a.transaction_id
           WHERE a.month = ?""", (month,))}


def incomes_for(conn, month, who=None):
    """The figure in force for each income line in `month` (YYYY-MM), with what really came in
    that month once entered (`actual_paise`, else None) and `expected_paise`: the actual, or
    the baseline until then."""
    own, args = _person_filter(who, "i.person_id")
    lines = [dict(r) for r in conn.execute(
        f"""SELECT i.id, i.person_id, p.name AS person, i.label, i.monthly_paise,
                   i.payday, i.effective_from, i.account_id, a.name AS account
            FROM incomes i JOIN people p ON p.id = i.person_id
            LEFT JOIN accounts a ON a.id = i.account_id
            WHERE i.effective_from = (
                SELECT MAX(effective_from) FROM incomes
                WHERE person_id = i.person_id AND label = i.label AND effective_from <= ?){own}
            ORDER BY i.person_id, i.monthly_paise DESC""", (month, *args))]
    actuals = _actuals(conn, month)
    for line in lines:
        a = actuals.get((line["person_id"], line["label"].lower()))
        line["actual_paise"] = a and a["amount_paise"]
        line["actual_day"] = a and a["day"]
        line["transaction_id"] = a and a["transaction_id"]
        line["expected_paise"] = line["monthly_paise"] if a is None else a["amount_paise"]
    return lines


def _payday_in(month, payday):
    y, m = int(month[:4]), int(month[5:])
    return date(y, m, min(payday, calendar.monthrange(y, m)[1]))


def _income_category(conn, person_id, label):
    """The person's income category for this line: one named like it, else Salary, else made."""
    for name in (label, "Salary"):
        row = conn.execute("SELECT id FROM categories WHERE person_id = ? AND kind = 'income' AND name = ?",
                           (person_id, name)).fetchone()   # names compare without case
        if row:
            return row["id"]
    sort = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM categories WHERE person_id = ?", (person_id,)).fetchone()[0]
    return conn.execute("INSERT INTO categories (person_id, name, kind, sort) VALUES (?, ?, 'income', ?)",
                        (person_id, label, sort)).lastrowid


def set_actual(conn, income_id, data, today=None):
    """What an income line really brought in a month (`month`, `amount`; an empty amount clears
    it, back to the baseline). The first time, with an account set on the line, it is also logged
    as an income entry there on payday (today, if payday is still to come); later changes
    change that entry, clearing deletes it."""
    line = conn.execute("SELECT * FROM incomes WHERE id = ?", (income_id,)).fetchone()
    if not line:
        return None
    data = db.as_object(data)
    today = today or db.today()
    month = db.clean_month(data.get("month") or today.strftime("%Y-%m"))
    current = _actuals(conn, month).get((line["person_id"], line["label"].lower()))
    amount = data.get("amount")
    if amount in (None, ""):
        if current:
            with conn:
                conn.execute("DELETE FROM income_actuals WHERE income_id = ? AND month = ?", (current["income_id"], month))
                if current["transaction_id"]:
                    conn.execute("DELETE FROM transactions WHERE id = ?", (current["transaction_id"],))
                    conn.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM transaction_tags)")
        return {"income_id": income_id, "month": month, "amount_paise": None}
    paise = db.to_paise(amount, f"{line['label'].lower()} credited", allow_zero=True)
    if paise > 10_000_000_00:
        raise ValidationError("That amount is too large to be a single entry.")

    def log(day):
        """An income entry for it, when the line has an account and something came."""
        if not (line["account_id"] and paise):
            return None
        return ledger.insert_transaction(conn, ledger._clean_transaction(conn, {
            "amount": paise / 100, "day": day, "kind": "income", "account_id": line["account_id"],
            "category_id": _income_category(conn, line["person_id"], line["label"]), "note": line["label"]}))

    with conn:
        if current:
            day, txn_id = current["day"], current["transaction_id"]
            if txn_id and paise:
                conn.execute("UPDATE transactions SET amount_paise = ? WHERE id = ?", (paise, txn_id))
            elif txn_id:   # nothing came after all: no entry (unlinked first, or the actual goes with it)
                conn.execute("UPDATE income_actuals SET transaction_id = NULL WHERE income_id = ? AND month = ?",
                             (current["income_id"], month))
                conn.execute("DELETE FROM transactions WHERE id = ?", (txn_id,))
                txn_id = None
            else:
                txn_id = log(day)
            conn.execute("UPDATE income_actuals SET amount_paise = ?, transaction_id = ? WHERE income_id = ? AND month = ?",
                         (paise, txn_id, current["income_id"], month))
        else:
            # Logged on payday, or today if that is still to come, within the month.
            first, last = f"{month}-01", _payday_in(month, 31).isoformat()
            day = min(_payday_in(month, line["payday"]).isoformat(), max(today.isoformat(), first), last)
            txn_id = log(day)
            conn.execute("""INSERT INTO income_actuals (income_id, month, day, amount_paise, transaction_id)
                            VALUES (?, ?, ?, ?, ?)""", (income_id, month, day, paise, txn_id))
    return {"income_id": income_id, "month": month, "day": day, "amount_paise": paise, "transaction_id": txn_id}


# ---------- commitments ----------

def _clean_every(value):
    low, high = EVERY_DAYS
    message = f"Enter how many days apart it goes out, from {low} to {high}, like 28."
    try:
        days = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValidationError(message)
    if not low <= days <= high:
        raise ValidationError(message)
    return days


def _clean_commitment(conn, data):
    data = db.as_object(data)
    person_id = db.clean_ref(conn, "people", data.get("person_id"), "Choose whose commitment this is.")
    # A day of the month (or any day), or every so many days from a due date.
    every = data.get("repeat") == "days" or (data.get("repeat") is None and data.get("every_days") not in (None, ""))
    return {
        "person_id": person_id,
        "name": db.clean_name(data.get("name"), "commitment"),
        "amount_paise": db.to_paise(data.get("amount"), "amount"),
        "kind": db.clean_choice(data.get("kind", "need"), COMMITMENT_KINDS,
                                "A commitment is a need, a want or an investment."),
        "day_of_month": None if every else db.clean_day_of_month(data.get("day_of_month")),
        "every_days": _clean_every(data.get("every_days")) if every else None,
        "due_from": db.clean_day(data.get("due_from")) if every else None,
        "remind": 0 if str(data.get("remind", "1")).lower() in ("0", "false", "no") else 1,
        "category_id": db.fixed_category(conn, person_id),
        "account_id": _own_account(conn, data.get("account_id"), person_id),
    }


def _own_account(conn, value, person_id):
    """An optional account of the person's own (where a commitment is usually paid from)."""
    account_id = db.clean_ref(conn, "accounts", value, "That account no longer exists.", required=False)
    if account_id and conn.execute("SELECT person_id FROM accounts WHERE id = ?", (account_id,)).fetchone()[0] != person_id:
        raise ValidationError("Choose one of their own accounts to pay it from.")
    return account_id


def add_commitment(conn, data):
    c = _clean_commitment(conn, data)
    with conn:
        cur = conn.execute(
            """INSERT INTO commitments (person_id, name, amount_paise, kind, day_of_month, every_days, due_from,
                                        remind, category_id, account_id)
               VALUES (:person_id, :name, :amount_paise, :kind, :day_of_month, :every_days, :due_from,
                       :remind, :category_id, :account_id)""", c)
    return {**c, "id": cur.lastrowid}


def update_commitment(conn, commitment_id, data):
    if not conn.execute("SELECT 1 FROM commitments WHERE id = ?", (commitment_id,)).fetchone():
        return None
    c = _clean_commitment(conn, data)
    if c["every_days"] and conn.execute("SELECT 1 FROM holdings WHERE commitment_id = ?", (commitment_id,)).fetchone():
        raise ValidationError("This pays off a loan in Wealth, and an EMI goes out on a day of the month.")
    with conn:
        conn.execute(
            """UPDATE commitments SET person_id = :person_id, name = :name,
               amount_paise = :amount_paise, kind = :kind, day_of_month = :day_of_month,
               every_days = :every_days, due_from = :due_from, remind = :remind, account_id = :account_id,
               category_id = :category_id WHERE id = :id""", {**c, "id": commitment_id})
    return {**c, "id": commitment_id}


def delete_commitment(conn, commitment_id):
    with conn:
        return conn.execute("DELETE FROM commitments WHERE id = ?", (commitment_id,)).rowcount > 0


def commitments(conn, who=None):
    own, args = _person_filter(who, "c.person_id")
    return [dict(r) for r in conn.execute(
        f"""SELECT c.id, c.person_id, p.name AS person, c.name, c.amount_paise, c.kind,
                   c.day_of_month, c.every_days, c.due_from, c.remind, c.category_id, g.name AS category,
                   c.account_id, a.name AS account
            FROM commitments c JOIN people p ON p.id = c.person_id
            LEFT JOIN categories g ON g.id = c.category_id LEFT JOIN accounts a ON a.id = c.account_id
            WHERE 1 = 1{own} ORDER BY c.kind DESC, c.amount_paise DESC""", args)]


# ---------- when a commitment is due ----------

def payments(conn, month):
    """{commitment id: payment} for the commitments marked paid for `month` (YYYY-MM)."""
    return {r["commitment_id"]: dict(r) for r in conn.execute(
        """SELECT commitment_id, month, day, amount_paise, transaction_id
           FROM commitment_payments WHERE month = ?""", (month,))}


def _latest_cycle_payments(conn):
    """{commitment id: its latest payment} for commitments every few days (keyed by due date)."""
    return {r["commitment_id"]: dict(r) for r in conn.execute(
        """SELECT commitment_id, month, day, amount_paise, transaction_id FROM commitment_payments p
           WHERE length(month) = 10 AND month = (SELECT MAX(month) FROM commitment_payments
                                                  WHERE commitment_id = p.commitment_id AND length(month) = 10)""")}


def _cycle_due(c, latest, today):
    """The due date a commitment every few days waits for.

    From due_from, unless a payment since covered it or a later one: then the period after that
    payment's due date, or after the day it was paid when that was later (a plan renewed late
    starts on the day it is renewed). One left unpaid until the next came round is dropped, as a
    monthly one is when its month ends, so it is never more than one period overdue."""
    step = timedelta(days=c["every_days"])
    due = date.fromisoformat(c["due_from"])
    if latest and latest["month"] >= c["due_from"]:
        due = max(date.fromisoformat(latest["month"]), date.fromisoformat(latest["day"])) + step
    while due + step <= today:
        due += step
    return due


def _times_in(due, every, first, last):
    """How many dates of a schedule every `every` days through `due` fall between two days."""
    first, last = date.fromisoformat(first), date.fromisoformat(last)
    start = due + timedelta(days=every * -((due - first).days // every))   # the first on or after `first`
    return 0 if start > last else (last - start).days // every + 1


def monthly_average(c):
    """What a commitment costs in an average month, in paise."""
    return round(c["amount_paise"] * 365.25 / 12 / c["every_days"]) if c["every_days"] else c["amount_paise"]


def reminders(conn, who, today, ahead):
    """Commitments with remind on and a date, as reminders: each shows `ahead` days before its
    next due date and stays until it is paid. A monthly one paid this month waits for next month's
    day (so next month's rent on the 1st can show at the end of this one); `month` is what Pay pays."""
    ym = today.strftime("%Y-%m")
    nxt = date(today.year + today.month // 12, today.month % 12 + 1, 1)
    paid = {ym: payments(conn, ym), nxt.strftime("%Y-%m"): payments(conn, nxt.strftime("%Y-%m"))}
    latest = _latest_cycle_payments(conn)
    out = []
    for c in commitments(conn, who):
        if not c["remind"]:
            continue
        month = None
        if c["every_days"]:
            due = _cycle_due(c, latest.get(c["id"]), today)
        elif c["day_of_month"]:
            if c["id"] not in paid[ym]:
                due, month = date(today.year, today.month, min(c["day_of_month"], calendar.monthrange(today.year, today.month)[1])), ym
            elif c["id"] not in paid[nxt.strftime("%Y-%m")]:
                due, month = _next_on(c["day_of_month"], nxt), nxt.strftime("%Y-%m")
            else:
                continue
        else:
            continue
        days_to = (due - today).days
        out.append({"commitment_id": c["id"], "title": f"Pay {c['name']}", "person_id": c["person_id"],
                    "person": c["person"], "amount_paise": c["amount_paise"], "day_of_month": c["day_of_month"],
                    "every_days": c["every_days"], "month": month, "due": days_to <= ahead,
                    "due_day": due.isoformat(), "next_day": due.isoformat(), "days_to": days_to})
    # Each income line until this month's actual is entered: due from payday (the figure is
    # only known once it lands), never early.
    for i in incomes_for(conn, ym, who):
        if i["actual_paise"] is not None:
            continue
        due = _payday_in(ym, i["payday"])
        days_to = (due - today).days
        out.append({"income_id": i["id"], "title": f"Enter {i['label']} credited", "person_id": i["person_id"],
                    "person": i["person"], "amount_paise": i["monthly_paise"], "payday": i["payday"], "month": ym,
                    "due": days_to <= 0, "due_day": due.isoformat(), "next_day": due.isoformat(), "days_to": days_to})
    return out


# ---------- paying a commitment ----------


def pay(conn, commitment_id, data, today=None):
    """Mark a commitment paid for a month.

    With an account, it is also logged as an entry under the fixed-costs category (so it is
    not everyday spending), or for an investment (a SIP) as money put into Wealth (`to_wealth`,
    source 'commitment'), which is not spending at all. Without one ("already logged") it is only marked. An EMI linked to
    a loan in Wealth lowers what is owed on it (`wealth.pay_down`).
    """
    c = conn.execute("SELECT * FROM commitments WHERE id = ?", (commitment_id,)).fetchone()
    if not c:
        return None
    data = db.as_object(data)
    today = today or db.today()
    day = db.clean_day(data.get("day") or today.isoformat())
    if c["every_days"]:   # paid for the due date it waits for, not a month
        month = _cycle_due(c, _latest_cycle_payments(conn).get(commitment_id), today).isoformat()
    else:
        month = db.clean_month(data.get("month") or day[:7])
    amount = data.get("amount")
    paise = db.to_paise(amount, "amount paid") if amount not in (None, "") else c["amount_paise"]
    if conn.execute("SELECT 1 FROM commitment_payments WHERE commitment_id = ? AND month = ?",
                    (commitment_id, month)).fetchone():
        raise ValidationError(f"{c['name']} is already marked paid for that {'date' if c['every_days'] else 'month'}.")
    txn_id = None
    if data.get("account_id") not in (None, ""):
        invest = c["kind"] == "invest"
        txn_id = ledger.create_transaction(conn, {
            "amount": paise / 100, "day": day, "kind": "to_wealth" if invest else "expense", "account_id": data.get("account_id"),
            "category_id": None if invest else db.fixed_category(conn, c["person_id"]), "note": c["name"],
            **({"source": "commitment", "source_ref": f"commitment:{commitment_id}:{month}"} if invest else {})})["id"]
    with conn:
        snapshot_id = wealth.pay_down(conn, commitment_id, day, paise)
        conn.execute(
            """INSERT INTO commitment_payments (commitment_id, month, day, amount_paise, transaction_id, snapshot_id)
               VALUES (?, ?, ?, ?, ?, ?)""", (commitment_id, month, day, paise, txn_id, snapshot_id))
    return {"commitment_id": commitment_id, "month": month, "day": day, "amount_paise": paise,
            "transaction_id": txn_id, "snapshot_id": snapshot_id}


def unpay(conn, commitment_id, data):
    """Undo a payment, deleting the entry it logged and the loan value it wrote, if any.
    For a commitment every few days it is the latest payment, whatever month is sent."""
    c = conn.execute("SELECT every_days FROM commitments WHERE id = ?", (commitment_id,)).fetchone()
    if not c:
        return None
    if c["every_days"]:
        latest = _latest_cycle_payments(conn).get(commitment_id)
        if not latest:
            return None
        month = latest["month"]
    else:
        month = db.clean_month(db.as_object(data).get("month"))
    row = conn.execute("SELECT transaction_id, snapshot_id FROM commitment_payments WHERE commitment_id = ? AND month = ?",
                       (commitment_id, month)).fetchone()
    if not row:
        return None
    with conn:
        conn.execute("DELETE FROM commitment_payments WHERE commitment_id = ? AND month = ?", (commitment_id, month))
        if row["snapshot_id"]:
            conn.execute("DELETE FROM snapshots WHERE id = ?", (row["snapshot_id"],))
        if row["transaction_id"]:
            conn.execute("DELETE FROM transactions WHERE id = ?", (row["transaction_id"],))
            conn.execute("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM transaction_tags)")
    return {"commitment_id": commitment_id, "month": month}


# ---------- the plan ----------

def _spending(conn, first, last, who, covered_ids):
    """(everyday spending, spending that pays a commitment) between two days."""
    own, args = owner_filter(who)
    total = conn.execute(
        f"""SELECT COALESCE(SUM(amount_paise), 0) FROM transactions
            WHERE kind = 'expense' AND status = 'confirmed'{own} AND day BETWEEN ? AND ?""",
        (*args, first, last)).fetchone()[0]
    covered = 0
    if covered_ids:
        marks = ",".join("?" * len(covered_ids))
        covered = conn.execute(
            f"""SELECT COALESCE(SUM(amount_paise), 0) FROM transactions
                WHERE kind = 'expense' AND status = 'confirmed'{own} AND day BETWEEN ? AND ?
                AND category_id IN ({marks})""",
            (*args, first, last, *covered_ids)).fetchone()[0]
    return total - covered, covered


def _lent(conn, first, last, who):
    """(lent out, paid back to you) between two days. Neither is spending, but money lent is
    gone from what you can spend until it comes back."""
    own, args = owner_filter(who)
    got = dict(conn.execute(
        f"""SELECT kind, COALESCE(SUM(amount_paise), 0) FROM transactions
            WHERE kind IN ('lent', 'repaid') AND status = 'confirmed'{own} AND day BETWEEN ? AND ?
            GROUP BY kind""", (*args, first, last)).fetchall())
    return got.get("lent", 0), got.get("repaid", 0)


def _next_on(day_of_month, today):
    """The next date this day of the month falls on, today included."""
    for offset in (0, 1):
        y, m = today.year, today.month + offset
        if m > 12:
            y, m = y + 1, 1
        when = date(y, m, min(day_of_month, calendar.monthrange(y, m)[1]))
        if when >= today:
            return when


def _next_payday(lines, today):
    best = None
    for line in lines:
        for offset in (0, 1):
            y, m = today.year, today.month + offset
            if m > 12:
                y, m = y + 1, 1
            when = date(y, m, min(line["payday"], calendar.monthrange(y, m)[1]))
            if when >= today:
                if best is None or when < best:
                    best = when
                break
    if best is None:
        return None
    return {"day": best.isoformat(), "in_days": (best - today).days}


def plan(conn, year, month, who=None, today=None):
    today = today or db.today()
    ym = f"{year:04d}-{month:02d}"
    first, last, days_in_month = month_bounds(year, month)
    elapsed = days_elapsed(year, month, today)
    is_current = (year, month) == (today.year, today.month)

    lines = incomes_for(conn, ym, who)
    commits = commitments(conn, who)
    baseline = sum(i["monthly_paise"] for i in lines)
    # The month runs on what really came in once it is entered; the baseline until then.
    month_income = sum(i["expected_paise"] for i in lines)
    paid = payments(conn, ym)
    latest = _latest_cycle_payments(conn)
    ahead = db.remind_ahead(conn)
    loans = wealth.loans(conn, today)
    paid_total = 0
    for c in commits:
        c["loan"] = loans.get(c["id"])   # the loan this EMI pays off, if one is linked
        if c["every_days"]:
            # It costs this month as many times as its dates fall in it. Paid shows while the
            # payment was made this month and the next date is not yet within reminder reach.
            due = _cycle_due(c, latest.get(c["id"]), today)
            c["month_paise"] = c["amount_paise"] * _times_in(due, c["every_days"], first, last)
            last_paid = latest.get(c["id"])
            c["paid"] = last_paid if last_paid and last_paid["day"][:7] == ym and (due - today).days > ahead else None
            paid_total += sum(r[0] for r in conn.execute(
                """SELECT amount_paise FROM commitment_payments
                   WHERE commitment_id = ? AND length(month) = 10 AND day BETWEEN ? AND ?""", (c["id"], first, last)))
            c["next_day"] = due.isoformat()
            c["in_days"] = (due - today).days
            continue
        c["month_paise"] = c["amount_paise"]
        c["paid"] = paid.get(c["id"])
        paid_total += c["paid"]["amount_paise"] if c["paid"] else 0
        due = None
        if c["day_of_month"] and is_current:
            # Unpaid, it is due on this month's day, which may have gone by; paid, next month's.
            this_month = date(year, month, min(c["day_of_month"], days_in_month))
            due = _next_on(c["day_of_month"], date(year, month, days_in_month) + timedelta(days=1)) if c["paid"] else this_month
        elif c["day_of_month"]:
            due = _next_on(c["day_of_month"], today)
        c["next_day"] = due.isoformat() if due else None
        c["in_days"] = (due - today).days if due else None
    needs = sum(c["month_paise"] for c in commits if c["kind"] == "need")
    wants = sum(c["month_paise"] for c in commits if c["kind"] == "want")
    invest = sum(c["month_paise"] for c in commits if c["kind"] == "invest")
    for_goals = goals.monthly_total(conn, who, today)
    free = month_income - needs - wants - invest - for_goals

    covered_ids = db.fixed_categories(conn)
    spent, covered = _spending(conn, first, last, who, covered_ids)

    own, args = owner_filter(who)
    # Income besides the lines' actuals (a bonus paid apart, a refund, bond interest): shown, not
    # counted in free to spend.
    other_income = conn.execute(
        f"""SELECT COALESCE(SUM(amount_paise), 0) FROM transactions
            WHERE kind = 'income' AND status = 'confirmed'{own} AND day BETWEEN ? AND ?
            AND id NOT IN (SELECT transaction_id FROM income_actuals WHERE transaction_id IS NOT NULL)""",
        (*args, first, last)).fetchone()[0]

    # Fixed costs out of free are the plan's figures until paid, then what was paid. Spending
    # under the fixed-costs category beyond that (a bill with no commitment) counts too; below
    # it, it is taken to be a commitment logged by hand rather than through Pay.
    planned = needs + wants + invest
    as_paid = sum(c["paid"]["amount_paise"] if c["paid"] else c["amount_paise"] for c in commits)
    fixed_over = max(as_paid, covered) - planned
    lent, repaid = _lent(conn, first, last, who)
    # Borrowed money is not counted: it is not yours, and what it bought is already spending.
    left = free - spent - fixed_over - lent + repaid
    # Today still counts as a day you can spend on.
    days_left = days_in_month - elapsed + 1 if is_current else 0
    per_day = left // days_left if days_left and left > 0 else 0
    # Today's allowance: what was left this morning, shared over the days remaining.
    spent_today = _spending(conn, today.isoformat(), today.isoformat(), who, covered_ids)[0] if is_current else 0
    this_morning = left + spent_today
    today_allow = this_morning // days_left if days_left and this_morning > 0 else 0

    history = []
    y, m = year, month
    for _ in range(6):
        h_first, h_last, _days = month_bounds(y, m)
        h_ym = f"{y:04d}-{m:02d}"
        h_base = sum(i["expected_paise"] for i in incomes_for(conn, h_ym, who))
        h_spent, _covered = _spending(conn, h_first, h_last, who, covered_ids)
        history.append({"month": h_ym, "free_paise": h_base - needs - wants - invest - for_goals if h_base else 0,
                        "spent_paise": h_spent, "has_baseline": bool(h_base)})
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    history.reverse()

    return {
        "month": ym,
        "is_current": is_current,
        "days_in_month": days_in_month,
        "days_elapsed": elapsed,
        "days_left": days_left,
        "incomes": lines,
        "commitments": commits,
        "baseline_paise": baseline,
        # This month's income: entered actuals, the baseline for lines not entered yet.
        "income_paise": month_income,
        "estimated": any(i["actual_paise"] is None for i in lines),
        "needs_paise": needs,
        "wants_paise": wants,
        "invest_paise": invest,
        "goals_paise": for_goals,
        "paid_paise": paid_total,
        "free_paise": free,
        "spent_paise": spent,
        "covered_paise": covered,
        # Fixed costs paid above (or, below zero, under) the plan's figures.
        "fixed_over_paise": fixed_over,
        "lent_paise": lent,
        "repaid_paise": repaid,
        # Spending in these categories pays a commitment, so it is not everyday spending.
        "covered_category_ids": covered_ids,
        "left_paise": left,
        "per_day_paise": per_day,
        "today_paise": today_allow,
        "spent_today_paise": spent_today,
        "today_left_paise": today_allow - spent_today,
        "pace_paise": free * elapsed // days_in_month if free > 0 else 0,
        "other_income_paise": other_income,
        "next_payday": _next_payday(lines, today) if is_current else None,
        "history": history,
    }
