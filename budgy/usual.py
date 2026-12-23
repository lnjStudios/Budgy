"""The usual day: the handful of spends that happen most days (commute, lunch,
tiffin), each with a default amount, so a missed day can be filled in one go.

Filling a day saves every item as its own entry, exactly as if each had been
typed, so category totals and month-to-month comparisons keep working.
"""

from datetime import date

from . import db, ledger
from .db import ValidationError

DAYS = ("all", "weekdays", "weekends")

_SELECT = """
SELECT u.id, u.person_id, p.name AS person, u.label, u.category_id, c.name AS category,
       u.account_id, a.name AS account, u.amount_paise, u.days
FROM usual_items u
JOIN people p ON p.id = u.person_id
JOIN categories c ON c.id = u.category_id
JOIN accounts a ON a.id = u.account_id
"""


def _clean(conn, data):
    data = db.as_object(data)
    person_id = db.clean_ref(conn, "people", data.get("person_id"), "Choose whose usual day this is.")
    category_id = db.clean_ref(conn, "categories", data.get("category_id"), "Choose a category.")
    c = conn.execute("SELECT name, kind FROM categories WHERE id = ?", (category_id,)).fetchone()
    if c["kind"] != "expense":
        raise ValidationError("A usual-day item has to be a spending category.")
    # One of their own categories; someone else's maps to theirs by name.
    category_id = db.category_for(conn, category_id, person_id)
    if category_id is None:
        raise ValidationError(f'They have no category called "{c["name"]}". Pick one of theirs.')
    return {
        "person_id": person_id,
        "label": db.clean_name(data.get("label"), "item", 40),
        "category_id": category_id,
        "account_id": db.clean_ref(conn, "accounts", data.get("account_id"), "Choose which account it is paid from."),
        "amount_paise": db.to_paise(data.get("amount"), "usual amount"),
        "days": db.clean_choice(data.get("days", "all"), DAYS, "Choose every day, weekdays or weekends."),
    }


def add(conn, data):
    u = _clean(conn, data)
    with conn:
        sort = conn.execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM usual_items").fetchone()[0]
        cur = conn.execute(
            """INSERT INTO usual_items (person_id, label, category_id, account_id, amount_paise, days, sort)
               VALUES (:person_id, :label, :category_id, :account_id, :amount_paise, :days, :sort)""",
            {**u, "sort": sort})
    return {**u, "id": cur.lastrowid}


def update(conn, item_id, data):
    if not conn.execute("SELECT 1 FROM usual_items WHERE id = ?", (item_id,)).fetchone():
        return None
    u = _clean(conn, data)
    with conn:
        conn.execute(
            """UPDATE usual_items SET person_id = :person_id, label = :label, category_id = :category_id,
               account_id = :account_id, amount_paise = :amount_paise, days = :days WHERE id = :id""",
            {**u, "id": item_id})
    return {**u, "id": item_id}


def delete(conn, item_id):
    with conn:
        return conn.execute("DELETE FROM usual_items WHERE id = ?", (item_id,)).rowcount > 0


def listing(conn, who=None, day=None):
    """The template, in the order it was built.

    With `day`, every item is still returned, each marked with whether it usually
    applies on that weekday, so the fill sheet can offer all of them and pre-fill
    only the ones that fit.
    """
    own, args = (" WHERE u.person_id = ?", [who]) if who is not None else ("", [])
    items = [dict(r) for r in conn.execute(_SELECT + own + " ORDER BY u.person_id, u.sort, u.id", args)]
    if day:
        weekend = date.fromisoformat(db.clean_day(day)).weekday() >= 5
        for i in items:
            i["applies"] = i["days"] == "all" or (i["days"] == "weekends") == weekend
    return items


def fill(conn, data):
    """Save one day's usual items as separate entries.

    data: { day, items: [{ id, amount }], extras: [{ amount, category_id, account_id, note, tags }] }.
    An item left out, or with an empty amount, is skipped. An amount left at its
    default is stored as an estimate. Extras are one-off lines for that day.
    """
    data = db.as_object(data)
    day = db.clean_day(data.get("day"))
    if day > db.today().isoformat():
        raise ValidationError("That day has not happened yet.")
    wanted = data.get("items")
    if not isinstance(wanted, list):
        raise ValidationError("Send the items to save as a list.")
    known = {i["id"]: i for i in listing(conn)}

    entries = []
    for w in wanted:
        item = known.get(w.get("id")) if isinstance(w, dict) else None
        if not item or w.get("amount") in (None, ""):
            continue
        paise = db.to_paise(w["amount"], f"amount for {item['label']}")
        entries.append({
            "amount": paise / 100, "day": day, "kind": "expense",
            "account_id": item["account_id"], "category_id": item["category_id"], "note": item["label"],
            "source": "estimate" if paise == item["amount_paise"] else "manual",
        })
    for extra in data.get("extras") or []:
        if isinstance(extra, dict) and extra.get("amount") not in (None, ""):
            entries.append({
                "amount": extra["amount"], "day": day, "kind": "expense",
                "account_id": extra.get("account_id"), "category_id": extra.get("category_id"),
                "note": extra.get("note") or "", "tags": extra.get("tags") or "",
            })
    if not entries:
        raise ValidationError("Enter at least one amount, or close this and add nothing.")
    for e in entries:
        ledger.check_transaction(conn, e)
    # Everything was checked above, so the day is saved whole or not at all.
    saved = [ledger.create_transaction(conn, e) for e in entries]
    return {"day": day, "saved": len(saved), "total_paise": sum(t["amount_paise"] for t in saved)}
