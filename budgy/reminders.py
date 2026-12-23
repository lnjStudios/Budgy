"""Nudges for the jobs nothing can do for you: drop in the bank statement,
refresh investment values, renew the train pass.

A reminder repeats on fixed days of the month, days of the week, or every so many
days from a first date. It shows up a few days before
each date (set in Prefs) and stays until it is marked done. Commitments with remind
on are listed too (`income.reminders`), done when paid.
"""

import calendar
from datetime import date, timedelta

from . import db, income
from .db import ValidationError


REPEATS = ("month", "week", "days")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _numbers(value):
    if isinstance(value, (list, tuple)):
        parts = list(value)
    else:
        parts = str(value or "").replace(",", " ").split()
    try:
        return sorted({int(p) for p in parts})
    except (TypeError, ValueError):
        return None


def _clean_days(value):
    days = _numbers(value)
    if days is None:
        raise ValidationError("Enter the days of the month as numbers, like 1 or 1, 16.")
    if not days or any(not 1 <= d <= 31 for d in days):
        raise ValidationError("Enter the days of the month as numbers from 1 to 31, like 1 or 1, 16.")
    if len(days) > 4:
        raise ValidationError("Keep it to four days a month at most.")
    return ",".join(str(d) for d in days)


def _clean_weekdays(value):
    days = _numbers(value)
    if not days or any(not 0 <= d <= 6 for d in days):
        raise ValidationError("Pick at least one day of the week.")
    return ",".join(str(d) for d in days)


def _clean_every(value):
    try:
        every = int(str(value).strip())
    except (TypeError, ValueError):
        every = 0
    if not 2 <= every <= 366:
        raise ValidationError("Remind every 2 to 366 days.")
    return every


def _clean(conn, data):
    data = db.as_object(data)
    repeat = db.clean_choice(data.get("repeat") or "month", REPEATS,
                             "Repeat on days of the month, days of the week or every few days.")
    return {
        "title": db.clean_name(data.get("title"), "reminder", 80),
        "person_id": db.clean_ref(conn, "people", data.get("person_id"),
                                  "Choose whose reminder this is.", required=False),
        "repeat": repeat,
        "days": _clean_days(data.get("days")) if repeat == "month"
        else _clean_weekdays(data.get("days")) if repeat == "week" else "",
        "every_days": _clean_every(data.get("every_days")) if repeat == "days" else None,
        "due_from": db.clean_day(data.get("due_from")) if repeat == "days" else None,
    }


def _scheduled(days, year, month):
    last = calendar.monthrange(year, month)[1]
    return sorted({date(year, month, min(d, last)) for d in days})


def _dates(r, today, ahead):
    """The reminder's dates from a while before today to a while after it is in reach."""
    if r["repeat"] == "days":
        step = timedelta(days=r["every_days"])
        first = date.fromisoformat(r["due_from"])
        n = max(0, ((today - first).days + ahead) // r["every_days"] - 1)
        return [first + step * (n + i) for i in range(3)]
    days = [int(d) for d in r["days"].split(",")]
    if r["repeat"] == "week":
        start = today - timedelta(days=7)
        return [start + timedelta(days=i) for i in range(ahead + 22) if (start + timedelta(days=i)).weekday() in days]
    y, m = today.year, today.month
    prev = (y - 1, 12) if m == 1 else (y, m - 1)
    nxt = (y + 1, 1) if m == 12 else (y, m + 1)
    after = (nxt[0] + 1, 1) if nxt[1] == 12 else (nxt[0], nxt[1] + 1)
    return [d for span in (prev, (y, m), nxt, after) for d in _scheduled(days, *span)]


def _around(r, today, ahead):
    """(the occurrence in play, the one after it).

    An occurrence comes into play `ahead` days before its date, so a reminder can
    show up early. The one in play is the latest that has reached that point; None
    while the first date of one every few days is not in reach yet.
    """
    dates = _dates(r, today, ahead)
    reached = [d for d in dates if d - timedelta(days=ahead) <= today]
    current = max(reached) if reached else None
    return current, min(d for d in dates if current is None or d > current)


def add(conn, data, today=None):
    r = _clean(conn, data)
    today = (today or db.today()).isoformat()
    # A new reminder starts as done, so it first shows up on its next scheduled day; one every
    # few days starting today or later shows on that first date.
    r["last_done"] = None if r["due_from"] and r["due_from"] >= today else today
    with conn:
        cur = conn.execute(
            """INSERT INTO reminders (title, person_id, days, last_done, repeat, every_days, due_from)
               VALUES (:title, :person_id, :days, :last_done, :repeat, :every_days, :due_from)""", r)
    return {**r, "id": cur.lastrowid}


def update(conn, reminder_id, data):
    if not conn.execute("SELECT 1 FROM reminders WHERE id = ?", (reminder_id,)).fetchone():
        return None
    r = _clean(conn, data)
    with conn:
        conn.execute(
            """UPDATE reminders SET title = :title, person_id = :person_id, days = :days, repeat = :repeat,
                  every_days = :every_days, due_from = :due_from WHERE id = :id""",
            {**r, "id": reminder_id})
    return {**r, "id": reminder_id}


def delete(conn, reminder_id):
    with conn:
        return conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,)).rowcount > 0


def mark_done(conn, reminder_id, today=None):
    with conn:
        cur = conn.execute("UPDATE reminders SET last_done = ? WHERE id = ?",
                           ((today or db.today()).isoformat(), reminder_id))
    return {"id": reminder_id, "done": True} if cur.rowcount else None


def listing(conn, who=None, today=None):
    """Every reminder with whether it is due, then the commitments' (they carry `commitment_id`).
    A reminder with no owner is shown to everyone."""
    today = today or db.today()
    ahead = db.remind_ahead(conn)
    own, args = (" WHERE r.person_id = ? OR r.person_id IS NULL", [who]) if who is not None else ("", [])
    out = []
    for row in conn.execute(
        f"""SELECT r.id, r.title, r.person_id, p.name AS person, r.days, r.last_done,
                   r.repeat, r.every_days, r.due_from
            FROM reminders r LEFT JOIN people p ON p.id = r.person_id{own} ORDER BY r.id""", args):
        r = dict(row)
        current, upcoming = _around(r, today, ahead)
        if current is None:                             # its first date is not in reach yet
            r.update(due=False, due_day=upcoming.isoformat(), days_to=(upcoming - today).days,
                     next_day=upcoming.isoformat())
        else:
            shows_from = (current - timedelta(days=ahead)).isoformat()
            r["due"] = r["last_done"] is None or r["last_done"] < shows_from
            r["due_day"] = current.isoformat()
            r["days_to"] = (current - today).days          # negative once it is overdue
            r["next_day"] = (current if not r["due"] and current > today else upcoming).isoformat()
        out.append(r)
    out += income.reminders(conn, who, today, ahead)
    out.sort(key=lambda r: (not r["due"], r["due_day"] if r["due"] else r["next_day"]))
    return out
