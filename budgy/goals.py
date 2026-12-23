"""Goals: things being saved for (a phone, a bike), with a target and, optionally,
a date and a monthly amount set aside.

Money put towards a goal is recorded as a move (in or out) on a day. The monthly
amount is a plan: it comes off "free to spend" in the Plan, like an investment.
"""

from . import db
from .db import ValidationError


def _clean(conn, data):
    data = db.as_object(data)
    by = data.get("by")
    monthly = data.get("monthly")
    return {
        "person_id": db.clean_ref(conn, "people", data.get("person_id"), "Choose whose goal this is."),
        "name": db.clean_name(data.get("name"), "goal", 60),
        "target_paise": db.to_paise(data.get("target"), "target amount"),
        "by_month": None if by in (None, "") else db.clean_month(by),
        "monthly_paise": 0 if monthly in (None, "") else db.to_paise(monthly, "monthly amount", allow_zero=True),
    }


def add(conn, data):
    g = _clean(conn, data)
    with conn:
        cur = conn.execute(
            """INSERT INTO goals (person_id, name, target_paise, by_month, monthly_paise)
               VALUES (:person_id, :name, :target_paise, :by_month, :monthly_paise)""", g)
    return {**g, "id": cur.lastrowid}


def update(conn, goal_id, data):
    if not conn.execute("SELECT 1 FROM goals WHERE id = ?", (goal_id,)).fetchone():
        return None
    g = _clean(conn, data)
    with conn:
        conn.execute(
            """UPDATE goals SET person_id = :person_id, name = :name, target_paise = :target_paise,
               by_month = :by_month, monthly_paise = :monthly_paise WHERE id = :id""", {**g, "id": goal_id})
    return {**g, "id": goal_id}


def delete(conn, goal_id):
    with conn:
        return conn.execute("DELETE FROM goals WHERE id = ?", (goal_id,)).rowcount > 0


def move(conn, data, today=None):
    """Put money towards a goal, or take some back out (direction 'out')."""
    data = db.as_object(data)
    goal_id = db.clean_ref(conn, "goals", data.get("goal_id"), "That goal no longer exists.")
    paise = db.to_paise(data.get("amount"))
    day = db.clean_day(data.get("day") or (today or db.today()).isoformat())
    if data.get("direction") == "out":
        saved = conn.execute("SELECT COALESCE(SUM(amount_paise), 0) FROM goal_moves WHERE goal_id = ?",
                             (goal_id,)).fetchone()[0]
        if paise > saved:
            raise ValidationError("That is more than has been saved for this goal.")
        paise = -paise
    with conn:
        conn.execute("INSERT INTO goal_moves (goal_id, day, amount_paise) VALUES (?, ?, ?)", (goal_id, day, paise))
    return {"goal_id": goal_id, "day": day, "amount_paise": paise}


def _months_between(start, end):
    """Whole months from `start` to `end` (both YYYY-MM), counting the starting month."""
    sy, sm = map(int, start.split("-"))
    ey, em = map(int, end.split("-"))
    return (ey - sy) * 12 + (em - sm) + 1


def listing(conn, who=None, today=None):
    today = today or db.today()
    this_month = today.isoformat()[:7]
    own, args = (" WHERE g.person_id = ?", [who]) if who is not None else ("", [])
    out = []
    for row in conn.execute(
        f"""SELECT g.id, g.person_id, p.name AS person, g.name, g.target_paise, g.by_month, g.monthly_paise,
                   COALESCE((SELECT SUM(amount_paise) FROM goal_moves WHERE goal_id = g.id), 0) AS saved_paise,
                   (SELECT MAX(day) FROM goal_moves WHERE goal_id = g.id) AS last_move
            FROM goals g JOIN people p ON p.id = g.person_id{own} ORDER BY g.id""", args):
        g = dict(row)
        g["left_paise"] = max(0, g["target_paise"] - g["saved_paise"])
        g["done"] = g["left_paise"] == 0
        g["months_left"] = None
        g["needed_monthly_paise"] = None
        g["on_track"] = None
        if g["by_month"] and not g["done"]:
            months = max(1, _months_between(this_month, g["by_month"]))
            g["months_left"] = months
            g["overdue"] = g["by_month"] < this_month
            g["needed_monthly_paise"] = -(-g["left_paise"] // months)   # rounded up
            if g["monthly_paise"]:
                g["on_track"] = g["monthly_paise"] >= g["needed_monthly_paise"]
        out.append(g)
    return out


def monthly_total(conn, who=None, today=None):
    """What is planned to be set aside each month for goals not yet reached."""
    return sum(g["monthly_paise"] for g in listing(conn, who, today) if not g["done"])


def saved_total(conn, who=None):
    own, args = (" WHERE g.person_id = ?", [who]) if who is not None else ("", [])
    return conn.execute(
        f"""SELECT COALESCE(SUM(m.amount_paise), 0) FROM goal_moves m
            JOIN goals g ON g.id = m.goal_id{own}""", args).fetchone()[0]
