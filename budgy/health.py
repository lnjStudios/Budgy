"""Financial health: whether wealth is growing the way the plan says it should, and a
few ratios that keep you honest.

    on-plan line    = net worth when it starts, plus what you plan to put away each month
                      (investments and goal savings), growing at the yearly rate set in
                      Preferences. It is a yardstick, not a forecast. It starts at the
                      later of the financial year's start and the day everything held
                      today had a value (`plan_start`): a holding's first value is money
                      newly counted, not growth.
    goal saving     = what goals need each month (one with a date: what is left over the
                      months left; one without: GOAL_SHARE of its owner's income or
                      GOAL_FLOOR, whichever is smaller) against what went in this month,
                      both over the month's income. SIPs are not goals.
    spent of income = all spending (SIPs paid from Plan are saving, not spending) over the
                      income received, last SPENT_MONTHS full months. Under 100% is good.
    month of living = need commitments (rent, EMIs, bills) plus everyday spending averaged
                      over up to LIVING_MONTHS full months; until a full year is logged, the
                      usual day's estimate if that is higher. The emergency fund is
                      measured in it.
"""

import calendar
from datetime import date, timedelta

from . import db, goals, income, ledger, usual, wealth

GOAL_SHARE = 0.05        # a goal with no date asks for this share of its owner's income...
GOAL_FLOOR = 300000      # ...or ₹3,000 a month, whichever is smaller
SPENT_MONTHS = 3
LIVING_MONTHS = 12
DAYS_A_MONTH = {"all": 365.25 / 12, "weekdays": 365.25 / 12 * 5 / 7, "weekends": 365.25 / 12 * 2 / 7}

# emergency_months: how many months of living the emergency fund should cover.
# voice_keep_days: how long voice notes and Gemini logs stay after a note is dealt with.
# history_keep_days: how long Sync's history (what was said, what it became) stays.
DEFAULTS = {"growth_pct": 8.0, "stale_days": 45, "remind_ahead": 3, "emergency_months": 6,
            "voice_keep_days": 30, "history_keep_days": 365, "start_who": ""}
LIMITS = {"growth_pct": (0, 40), "stale_days": (7, 365), "remind_ahead": (0, 15), "emergency_months": (1, 24),
          "voice_keep_days": (1, 365), "history_keep_days": (7, 3650)}
WHOLE = ("stale_days", "remind_ahead", "emergency_months", "voice_keep_days", "history_keep_days")
MONTHS_AHEAD = 6


# ---------- household preferences ----------

def prefs(conn):
    saved = {r["key"][5:]: r["value"] for r in conn.execute("SELECT key, value FROM meta WHERE key LIKE 'pref.%'")}
    out = dict(DEFAULTS)
    for key, value in saved.items():
        if key in ("growth_pct",):
            out[key] = float(value)
        elif key in WHOLE:
            out[key] = int(value)
        elif key in out:
            out[key] = value
    return out


def set_prefs(conn, data):
    data = db.as_object(data)
    clean = {}
    for key, cast in (("growth_pct", float), *((k, int) for k in WHOLE)):
        if key not in data:
            continue
        low, high = LIMITS[key]
        try:
            value = cast(data[key])
        except (TypeError, ValueError):
            raise db.ValidationError("Enter a number.")
        if not low <= value <= high:
            raise db.ValidationError(f"Keep it between {low} and {high}.")
        clean[key] = value
    if "start_who" in data:
        who = str(data["start_who"] or "")
        if who and not conn.execute("SELECT 1 FROM people WHERE id = ?", (who,)).fetchone():
            raise db.ValidationError("Choose someone from the list.")
        clean["start_who"] = who
    with conn:
        for key, value in clean.items():
            conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                         (f"pref.{key}", str(value)))
    return prefs(conn)


# ---------- ratios ----------

def _full_months(today, count):
    """(first day, last day) of the `count` months before this one, newest first."""
    out, y, m = [], today.year, today.month
    for _ in range(count):
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        out.append(ledger.month_bounds(y, m)[:2])
    return out


def goal_saving(conn, who, today, baseline):
    """What goals need this month and what went into them, in paise."""
    ym = today.isoformat()[:7]
    need, count = 0, 0
    for g in goals.listing(conn, who, today):
        if g["done"]:
            continue
        count += 1
        if g["needed_monthly_paise"] is not None:
            need += g["needed_monthly_paise"]
        else:
            earns = sum(i["monthly_paise"] for i in income.incomes_for(conn, ym, g["person_id"]))
            need += min(round(earns * GOAL_SHARE), GOAL_FLOOR) if earns else GOAL_FLOOR
    own, args = (" AND g.person_id = ?", [who]) if who is not None else ("", [])
    put_in = conn.execute(
        f"""SELECT COALESCE(SUM(m.amount_paise), 0) FROM goal_moves m JOIN goals g ON g.id = m.goal_id
            WHERE m.day LIKE ?{own}""", (f"{ym}-%", *args)).fetchone()[0]
    return {
        "goals": count,
        "needed_paise": need,
        "put_in_paise": put_in,
        "needed_rate": round(need / baseline, 3) if baseline else None,
        "put_in_rate": round(put_in / baseline, 3) if baseline else None,
    }


def spent_of_income(conn, who, today):
    """All spending over income, the last SPENT_MONTHS full months that have any spending.
    A month with no income logged (bond interest aside) counts its planned income instead."""
    own, args = ledger.owner_filter(who)
    spent = earned = 0
    months = []
    for first, last in _full_months(today, SPENT_MONTHS):
        out = conn.execute(
            f"""SELECT COALESCE(SUM(amount_paise), 0) FROM transactions
                WHERE kind = 'expense' AND status = 'confirmed'{own} AND day BETWEEN ? AND ?""",
            (*args, first, last)).fetchone()[0]
        if not out:
            continue
        got, payouts = conn.execute(
            f"""SELECT COALESCE(SUM(amount_paise), 0), COALESCE(SUM(CASE WHEN source = 'bond' THEN amount_paise END), 0)
                FROM transactions WHERE kind = 'income' AND status = 'confirmed'{own} AND day BETWEEN ? AND ?""",
            (*args, first, last)).fetchone()
        # Bond interest lands by itself: a month with only that logged still counts its planned income.
        if got == payouts:
            got += sum(i["expected_paise"] for i in income.incomes_for(conn, first[:7], who))
        spent, earned = spent + out, earned + got
        months.append(first[:7])
    return {
        "spent_paise": spent,
        "income_paise": earned,
        "months": months[::-1],
        "rate": round(spent / earned, 3) if earned else None,
    }


def month_of_living(conn, who, today, needs):
    """What a month costs to live: need commitments plus everyday spending (the fixed-costs
    category is the commitments) averaged over the full months logged, up to LIVING_MONTHS.
    Until a full year is logged, the usual day's estimate is used when it is higher, so a
    short history errs on the safe side."""
    fixed = db.fixed_categories(conn)
    logged = [s for s in (income._spending(conn, first, last, who, fixed)[0]
                          for first, last in _full_months(today, LIVING_MONTHS)) if s]
    average = sum(logged) // len(logged) if logged else 0
    usual_day = round(sum(i["amount_paise"] * DAYS_A_MONTH.get(i["days"], 0) for i in usual.listing(conn, who)))
    everyday = average if len(logged) >= LIVING_MONTHS else max(average, usual_day)
    return {
        "paise": needs + everyday,
        "needs_paise": needs,
        "everyday_paise": everyday,
        "average_paise": average,
        "usual_paise": usual_day,
        "months": len(logged),
        "estimated": everyday != average,
    }


# ---------- growing as planned? ----------

def _step(value, monthly, rate, days):
    months = days / 30.4375
    return value * (1 + rate / 12 * months) + monthly * months


def plan_start(today, complete_from=None):
    """The plan starts on the last day before this financial year (1 April), or once
    everything held today had a value, whichever is later: the first timeline point on or after it."""
    fy = date(today.year if today.month >= 4 else today.year - 1, 4, 1) - timedelta(days=1)
    return max(fy, date.fromisoformat(complete_from)) if complete_from else fy


def summary(conn, who=None, today=None):
    today = today or db.today()
    w = wealth.summary(conn, who, today)
    p = income.plan(conn, today.year, today.month, who, today)
    settings = prefs(conn)
    rate = settings["growth_pct"] / 100
    # Commitments every few days count at their average month here, not this month's dates.
    average = {k: sum(income.monthly_average(c) for c in p["commitments"] if c["kind"] == k) for k in ("need", "invest")}
    monthly = average["invest"] + p["goals_paise"]

    start = plan_start(today, w["complete_from"])
    points = []
    target = None
    prev = None
    for t in w["timeline"]:
        day = date.fromisoformat(t["day"])
        if target is None and day >= start:
            target = t["net_paise"]
        elif target is not None:
            target = _step(target, monthly, rate, (day - prev).days)
        prev = day
        points.append({"day": t["day"], "net_paise": t["net_paise"], "plan_paise": None if target is None else round(target),
                       "partial": bool(w["complete_from"]) and t["day"] < w["complete_from"]})
    y, m = today.year, today.month
    for _ in range(MONTHS_AHEAD if points else 0):
        end = date(y, m, calendar.monthrange(y, m)[1])
        if end > prev:
            target = _step(target, monthly, rate, (end - prev).days)
            prev = end
            points.append({"day": end.isoformat(), "net_paise": None, "plan_paise": round(target), "partial": False})
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)

    living = month_of_living(conn, who, today, average["need"])
    month_cost = living["paise"]
    held = [h for place in w["places"] for h in place["holdings"]]
    emergency = sum(h["value_paise"] for h in held if h["asset_class"] == "emergency")
    now = next((pt for pt in reversed(points) if pt["net_paise"] is not None), None)
    started = next((pt["day"] for pt in points if pt["plan_paise"] is not None), None)

    return {
        "points": points,
        "monthly_paise": monthly,
        "growth_pct": settings["growth_pct"],
        "started": started,
        "complete_from": w["complete_from"],
        "vs_plan_paise": now["net_paise"] - now["plan_paise"] if now and now["day"] != started else None,
        "goal_saving": goal_saving(conn, who, today, p["baseline_paise"]),
        "spent": spent_of_income(conn, who, today),
        "living": living,
        "month_cost_paise": month_cost,
        "emergency_paise": emergency,
        "emergency_months": round(emergency / month_cost, 1) if month_cost else None,
        "owed_ratio": round(w["owed_paise"] / w["assets_paise"], 3) if w["assets_paise"] else None,
    }
