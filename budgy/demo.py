"""Made-up data for `budgy --demo`: a two-person household with six months of
spending, a salary plan and a year of net-worth history.

The demo database is rebuilt on every start so its dates always end today.
Nothing here touches your real database.
"""

import calendar
import json
import os
import random
import shutil
from datetime import date, timedelta

from . import ai, connections, db, documents, goals, income, ledger, reminders, statement, usual, voice, wealth

PEOPLE = ("Aarav", "Meera")

ACCOUNTS = [  # name, kind, owner
    ("HDFC (UPI)", "bank", "Aarav"),
    ("Cash", "cash", "Aarav"),
    ("UPI Lite", "wallet", "Aarav"),
    ("HDFC credit card", "card", "Aarav"),
    ("SBI (UPI)", "bank", "Meera"),
    ("Meera cash", "cash", "Meera"),
]

EXTRA_CATEGORIES = ["Fuel", "Eating out", "Health"]

COMMITMENTS = [  # owner, name, rupees, kind, day
    ("Aarav", "Rent", 28000, "need", 5),
    ("Aarav", "Car loan EMI", 11200, "need", 7),
    ("Aarav", "Electricity, wifi, phones", 4500, "need", None),
    ("Aarav", "Term and health insurance", 3100, "need", 12),
    ("Meera", "Household help", 6000, "need", 1),
    ("Meera", "Personal loan EMI", 6800, "need", 10),
    ("Aarav", "Netflix", 649, "want", 3),
    ("Meera", "YouTube Premium", 179, "want", 18),
    ("Meera", "Jio recharge", 349, "need", None),   # every 28 days (EVERY), due in two days
    ("Aarav", "Index fund SIP", 15000, "invest", 10),
    ("Aarav", "Flexi cap SIP", 8000, "invest", 10),
    ("Aarav", "PPF", 5000, "invest", 3),
    ("Meera", "Tax saver SIP", 6000, "invest", 15),
    ("Meera", "Recurring deposit", 5000, "invest", 2),
]

PLACES = [
    ("Zerodha Kite", "broker"), ("Zerodha Coin", "broker"), ("smallcase", "broker"),
    ("Wint Wealth", "platform"), ("HDFC Bank", "bank"), ("SBI", "bank"),
    ("EPFO", "government"), ("NPS", "government"), ("At home", "other"),
]

# place, owner, name, class, value now, put in (None = not tracked),
# added each month, yearly growth, monthly wobble, days since last update
HOLDINGS = [
    ("Zerodha Kite", "Aarav", "Stocks", "stocks", 642000, 505000, 6000, 0.14, 0.035, 2),
    ("Zerodha Kite", "Aarav", "Sovereign gold bonds", "gold", 146500, 102000, 0, 0.11, 0.02, 2),
    ("Zerodha Coin", "Aarav", "Nifty 50 index fund", "mf", 486000, 402000, 15000, 0.12, 0.03, 2),
    ("Zerodha Coin", "Aarav", "Flexi cap fund", "mf", 263000, 216000, 8000, 0.13, 0.032, 2),
    ("Zerodha Coin", "Meera", "Tax saver fund (ELSS)", "mf", 191000, 162000, 6000, 0.12, 0.03, 5),
    ("smallcase", "Aarav", "Momentum basket", "stocks", 121500, 100000, 0, 0.16, 0.05, 9),
    ("smallcase", "Meera", "Dividend basket", "stocks", 76200, 70000, 0, 0.09, 0.025, 9),
    ("Wint Wealth", "Aarav", "Corporate bonds", "bonds", 211400, 200000, 0, 0.105, 0.0, 12),
    ("Wint Wealth", "Meera", "Bond basket", "bonds", 82300, 80000, 0, 0.10, 0.0, 12),
    ("HDFC Bank", "Aarav", "Emergency fund", "emergency", 250000, None, 0, 0.03, 0.0, 16),
    ("HDFC Bank", "Aarav", "Fixed deposit", "deposit", 318000, 300000, 0, 0.07, 0.0, 20),
    ("HDFC Bank", "Aarav", "Car loan", "loan", 362000, None, -8400, 0.0, 0.0, 6),
    ("SBI", "Meera", "Personal loan", "loan", 145000, None, -5200, 0.0, 0.0, 4),
    ("SBI", "Meera", "Recurring deposit", "deposit", 64800, 60000, 5000, 0.065, 0.0, 3),
    ("SBI", "Aarav", "PPF", "retirement", 412000, 355000, 5000, 0.071, 0.0, 30),
    ("EPFO", "Aarav", "EPF", "retirement", 784000, 690000, 14400, 0.082, 0.0, 38),
    ("EPFO", "Meera", "EPF", "retirement", 291000, 262000, 7800, 0.082, 0.0, 38),
    ("NPS", "Aarav", "NPS Tier I", "retirement", 163000, 140000, 4000, 0.10, 0.015, 25),
    ("At home", "Meera", "Gold jewellery", "gold", 352000, None, 0, 0.10, 0.0, 72),
]


# Bank balances, the credit card and money lent or borrowed come from Spend's entries.
# A loan's yearly interest and the commitment (EMI) paying it off.
LOANS = {"Car loan": (9.2, "Car loan EMI"), "Personal loan": (13.5, "Personal loan EMI")}

# Commitments paid with Pay from an account every month (the rest are logged as entries).
EVERY = {"Jio recharge": 28}   # commitments every so many days instead of on a day of the month

PAID_FROM = {"Car loan EMI": "HDFC (UPI)", "Term and health insurance": "HDFC (UPI)", "Index fund SIP": "HDFC (UPI)",
             "Flexi cap SIP": "HDFC (UPI)", "PPF": "HDFC (UPI)", "Tax saver SIP": "SBI (UPI)",
             "Recurring deposit": "SBI (UPI)", "Personal loan EMI": "SBI (UPI)"}


def _month_starts(today, count):
    out, y, m = [], today.year, today.month
    for _ in range(count):
        out.append((y, m))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return out[::-1]


def _seed_plan(conn, people, acc, today):
    months = _month_starts(today, 13)
    first = f"{months[0][0]:04d}-{months[0][1]:02d}"
    raise_from = f"{months[-5][0]:04d}-{months[-5][1]:02d}"
    for person, label, rupees, payday, start, account in [
        ("Aarav", "Salary", 105000, 1, first, "HDFC (UPI)"),
        ("Aarav", "Salary", 115000, 1, raise_from, "HDFC (UPI)"),   # a raise four months ago
        ("Meera", "Salary", 62000, 28, first, "SBI (UPI)"),
    ]:
        income.set_income(conn, {"person_id": people[person], "label": label, "amount": rupees,
                                 "payday": payday, "effective_from": start, "account_id": acc[account]})
    for person, name, rupees, kind, day in COMMITMENTS:
        c = income.add_commitment(conn, {
            "person_id": people[person], "name": name, "amount": rupees, "kind": kind,
            "day_of_month": day, "every_days": EVERY.get(name, ""),
            "due_from": (today + timedelta(days=2)).isoformat()})
        # This month's are paid except the latest, so Home shows both Pay and Paid. Ones in
        # PAID_FROM are paid from an account every month (an entry each); the rest are only
        # marked, since the spending seeded later holds their entries.
        for y, m in _month_starts(today, 6) if name in PAID_FROM else [(today.year, today.month)]:
            if day and ((y, m) != (today.year, today.month) or day < today.day - 2):
                income.pay(conn, c["id"], {"day": date(y, m, day).isoformat(), "month": f"{y:04d}-{m:02d}",
                                           "account_id": acc[PAID_FROM[name]] if name in PAID_FROM else ""})


def _seed_spending(conn, rng, acc, cats, today):
    def spend(day, rupees, category, account, note="", tags=None):
        ledger.create_transaction(conn, {
            "amount": rupees, "day": day.isoformat(), "kind": "expense", "account_id": acc[account],
            "category_id": cats[category], "note": note, "tags": tags or []})

    def receive(day, rupees, person):
        """The month's salary as entered in Plan, which logs it in their account."""
        ym = day.strftime("%Y-%m")
        line = next(i for i in income.incomes_for(conn, ym) if i["person"] == person)
        income.set_actual(conn, line["id"], {"month": ym, "amount": rupees}, today=day)

    def swipe(day, rupees, category, note, tags=None):
        spend(day, rupees, category, "HDFC credit card", note, tags)
        card[(day.year, day.month)] = card.get((day.year, day.month), 0) + rupees

    card = {}   # what went on the card each month; its bill is paid on the 15th of the next
    months = _month_starts(today, 6)
    start = date(*months[0], 1)
    raise_month = months[-5] if len(months) >= 5 else months[0]
    day = start
    while day <= today:
        ym = (day.year, day.month)
        last_dom = calendar.monthrange(*ym)[1]

        # Monthly fixtures.
        if day.day == 1:
            receive(day, 115000 if ym >= raise_month else 105000, "Aarav")
            spend(day, 6000, "Fixed costs", "Meera cash", "Cook and cleaning")
        # Meera's varies with incentives and deductions; this month's is left for her to enter.
        if day.day == min(28, last_dom) and ym != (today.year, today.month):
            receive(day, 62000 + rng.randrange(-3000, 9000, 10), "Meera")
        if day.day == 5:
            spend(day, 28000, "Fixed costs", "HDFC (UPI)", "Flat rent")
        if day.day == 8:
            spend(day, rng.randrange(1400, 2600, 10), "Fixed costs", "HDFC (UPI)", "Electricity bill")
            spend(day, 999, "Fixed costs", "HDFC (UPI)", "Wifi")
        if day.day == 14:
            spend(day, 1198, "Fixed costs", "HDFC (UPI)", "Phone recharges")
        if day.day == 3:
            spend(day, 649, "Fixed costs", "HDFC (UPI)", "Netflix")
        if day.day == 18:
            spend(day, 179, "Fixed costs", "SBI (UPI)", "YouTube Premium")
        if day.day == 15:
            last = (day.year - 1, 12) if day.month == 1 else (day.year, day.month - 1)
            if card.get(last):
                ledger.create_transaction(conn, {
                    "amount": card[last], "day": day.isoformat(), "kind": "transfer",
                    "account_id": acc["HDFC (UPI)"], "to_account_id": acc["HDFC credit card"], "note": "Card bill"})
        if day.day in (2, 16):
            ledger.create_transaction(conn, {
                "amount": 500, "day": day.isoformat(), "kind": "transfer",
                "account_id": acc["HDFC (UPI)"], "to_account_id": acc["Cash"], "note": "ATM"})

        # Some days nobody writes anything down; the app shows those as gaps.
        if rng.random() < 0.08 and day != today:
            day += timedelta(days=1)
            continue

        weekday = day.weekday() < 5
        if weekday:
            spend(day, rng.choice([30, 40, 40, 60, 85, 120]), "Commute", "UPI Lite", "Metro and auto", ["office"])
            if rng.random() < 0.8:
                spend(day, rng.randrange(110, 240, 10), "Lunch", "HDFC (UPI)", "Office canteen", ["office"])
            if rng.random() < 0.45:
                spend(day, rng.randrange(30, 90, 5), "Tiffin", "Cash", "Chai and snacks", ["office"])
        if rng.random() < 0.3:
            spend(day, rng.randrange(180, 520, 10), "Dinner", "SBI (UPI)", "Ordered in")
        if rng.random() < 0.42:
            spend(day, rng.randrange(350, 1900, 10), "Grocery", rng.choice(["SBI (UPI)", "Meera cash"]),
                  rng.choice(["Vegetables and milk", "Monthly ration", "Fruits", "Quick commerce order"]),
                  ["family"])
        if day.weekday() == 5:
            swipe(day, rng.randrange(1500, 2600, 50), "Fuel", "Petrol")
        if not weekday and rng.random() < 0.7:
            rupees, note = rng.randrange(700, 2800, 10), rng.choice(["Dinner with friends", "Family lunch", "Cafe"])
            if rng.random() < 0.5:
                swipe(day, rupees, "Eating out", note, ["family"])
            else:
                spend(day, rupees, "Eating out", "HDFC (UPI)", note, ["family"])
        if rng.random() < 0.13:
            spend(day, rng.randrange(600, 6500, 10), "Shopping", rng.choice(["HDFC (UPI)", "SBI (UPI)"]),
                  rng.choice(["Clothes", "Electronics accessory", "Home things", "Shoes", "Birthday gift"]),
                  ["gift"] if rng.random() < 0.25 else [])
        if rng.random() < 0.05:
            spend(day, rng.randrange(250, 1800, 10), "Health", "HDFC (UPI)",
                  rng.choice(["Pharmacy", "Doctor visit", "Lab test"]))
        day += timedelta(days=1)

    # Money lent (one still owed, one paid back) and borrowed (part paid back).
    for offset, kind, rupees, who_, note in [(9, "lent", 2500, "Rohit", "Movie and dinner, his half"),
                                              (6, "lent", 1200, "Sana", "Cab share"),
                                              (12, "borrowed", 5000, "Arjun", "Short before payday")]:
        ledger.create_transaction(conn, {
            "amount": rupees, "day": (today - timedelta(days=offset)).isoformat(), "kind": kind,
            "account_id": acc["HDFC (UPI)"], "person": who_, "note": note})
    for offset, kind, rupees, who_ in [(2, "repaid", 1200, "Sana"), (3, "returned", 2000, "Arjun")]:
        ledger.create_transaction(conn, {
            "amount": rupees, "day": (today - timedelta(days=offset)).isoformat(), "kind": kind,
            "account_id": acc["HDFC (UPI)"], "person": who_})
    # Starting balances: today's figure, raised where the account would have dipped below
    # zero at some point (Wealth's history counts the balance at every month end).
    for name, rupees in (("HDFC (UPI)", 96000), ("Cash", 2200), ("UPI Lite", 900), ("SBI (UPI)", 61000), ("Meera cash", 4800)):
        running = low = 0
        for t in conn.execute("""SELECT CASE WHEN to_account_id = :a THEN amount_paise
                                             WHEN kind IN ('income', 'repaid', 'borrowed') THEN amount_paise
                                             ELSE -amount_paise END AS paise
                                 FROM transactions WHERE :a IN (account_id, to_account_id) ORDER BY day, id""", {"a": acc[name]}):
            running += t["paise"]
            low = min(low, running)
        rupees = max(rupees, (running - low) / 100 + 1500)
        ledger.set_balance(conn, acc[name], {"actual": rupees, "reason": "opening"}, today=today)

    # One short trip in the previous month, so the tag view has something to show.
    y, m = months[-2] if len(months) > 1 else months[-1]
    for offset, rupees, category, note in [(0, 3200, "Commute", "Train tickets"),
                                           (1, 5400, "Other", "Hotel"),
                                           (1, 1850, "Eating out", "Seafood dinner"),
                                           (2, 900, "Shopping", "Souvenirs")]:
        spend(date(y, m, 20 + offset), rupees, category, "HDFC (UPI)", note, ["trip"])

# What the Kite "Stocks" holding is made of, as a sync would list it:
# symbol, share of today's value, share of what was put in, last price.
STOCK_LINES = [
    ("HDFCBANK", 0.22, 0.24, 1720.4), ("INFY", 0.18, 0.17, 1885.0), ("RELIANCE", 0.16, 0.18, 2940.5),
    ("TCS", 0.13, 0.12, 4105.0), ("ITC", 0.11, 0.10, 468.3), ("LT", 0.10, 0.09, 3620.0),
    ("NIFTYBEES", 0.10, 0.10, 268.9),
]


def _seed_wealth(conn, rng, people, today):
    # Places are each person's own: made for the first person, and add_holding gives the other
    # person their own place of the same name.
    first = min(people.values())
    have = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM places WHERE person_id = ?", (first,))}
    place_ids = {name: have.get(name) or wealth.add_place(conn, {"name": name, "kind": kind, "person_id": first})["id"]
                 for name, kind in PLACES}
    month_ends = []
    y, m = today.year, today.month
    for _ in range(12):
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        month_ends.append(date(y, m, calendar.monthrange(y, m)[1]))

    emis = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM commitments")}
    for place, owner, name, klass, value, put_in, monthly, growth, wobble, age in HOLDINGS:
        latest = today - timedelta(days=age)
        rate, emi = LOANS.get(name, ("", None))
        holding = wealth.add_holding(conn, {
            "place_id": place_ids[place], "person_id": people[owner], "name": name,
            "asset_class": klass, "day": latest.isoformat(), "value": value,
            "invested": put_in if put_in is not None else "", "rate": rate, "commitment_id": emis.get(emi)})
        if name == "Stocks":
            conn.executemany(
                """INSERT INTO holding_items (holding_id, name, detail, quantity, value_paise, invested_paise)
                   VALUES (?, ?, 'NSE', ?, ?, ?)""",
                [(holding["id"], sym, round(value * v / last), round(value * v * 100), round(put_in * i * 100))
                 for sym, v, i, last in STOCK_LINES])
            conn.commit()
        # Walk backwards a month at a time: undo that month's growth and top-up.
        for end in month_ends:
            if end >= latest:
                continue
            change = growth / 12 + rng.gauss(0, wobble)
            value = max(0, (value - monthly) / (1 + change))
            if put_in is not None:
                put_in = max(0, put_in - max(monthly, 0))
            if klass == "gold" and put_in is None and end.month % 3:
                continue  # jewellery only gets revalued now and then
            wealth.add_snapshot(conn, {
                "holding_id": holding["id"], "day": end.isoformat(), "value": round(value),
                "invested": put_in if put_in is not None else ""})


def _tiny_pdf(text):
    """A one-page PDF saying `text`, so demo documents open as real files."""
    stream = f"BT /F1 18 Tf 60 760 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return out


USUAL = [  # owner, label, category, account, rupees, days
    ("Aarav", "Metro and auto", "Commute", "UPI Lite", 80, "weekdays"),
    ("Aarav", "Office lunch", "Lunch", "HDFC (UPI)", 160, "weekdays"),
    ("Aarav", "Chai and snacks", "Tiffin", "Cash", 50, "weekdays"),
    ("Meera", "Vegetables and milk", "Grocery", "Meera cash", 350, "all"),
    ("Meera", "Dinner ordered in", "Dinner", "SBI (UPI)", 320, "weekends"),
]


def _seed_extras(conn, people, today):
    for owner, name, target, months_away, monthly, saved in [
        ("Aarav", "New phone", 60000, 4, 9000, [9000, 9000, 6000]),
        ("Aarav", "Bike", 140000, 14, 6000, [6000, 6000, 6000, 6000]),
        ("Meera", "Goa trip", 45000, 2, 8000, [8000, 8000, 8000, 8000]),
    ]:
        y, m = today.year, today.month + months_away
        while m > 12:
            y, m = y + 1, m - 12
        goal = goals.add(conn, {"person_id": people[owner], "name": name, "target": target,
                                "by": f"{y:04d}-{m:02d}", "monthly": monthly})
        for i, rupees in enumerate(saved):
            goals.move(conn, {"goal_id": goal["id"], "amount": rupees,
                              "day": (today - timedelta(days=30 * (len(saved) - 1 - i) + today.day // 2)).isoformat()})

    cats = {c["name"]: c["id"] for c in ledger.categories(conn, people[PEOPLE[0]])}
    accs = {a["name"]: a["id"] for a in ledger.accounts(conn)}
    for owner, label, category, account, rupees, days in USUAL:
        usual.add(conn, {"person_id": people[owner], "label": label, "category_id": cats[category],
                         "account_id": accs[account], "amount": rupees, "days": days})

    # Reminders: one already due, so the Home to-do card has something in it.
    last_month_end = today.replace(day=1) - timedelta(days=1)
    for title, owner, days, done in [
        ("Drop in the HDFC statement", "Aarav", "1,16", last_month_end),
        ("Drop in the SBI statement", "Meera", "1,16", today),
        ("Refresh investment values", None, "1", today),
        ("Renew the train pass", "Aarav", "25", today),
    ]:
        reminders.add(conn, {"title": title, "person_id": people.get(owner), "days": days}, today=done)

    def ago(days):
        return (today - timedelta(days=days)).isoformat()

    for title, kind, owner, days_ago, rupees in [
        ("Rent receipt", "tax", "Aarav", 9, 28000),
        ("Health insurance premium (80D)", "tax", "Aarav", 40, 18600),
        ("Tax saver fund statement (80C)", "tax", "Meera", 20, 72000),
        ("Payslip", "salary", "Aarav", 13, ""),
        ("Laptop repair bill", "receipt", "Meera", 3, 4200),
    ]:
        documents.add(conn, {"title": title, "kind": kind, "person_id": people[owner], "day": ago(days_ago),
                             "amount": rupees, "filename": f"{title}.pdf"},
                      _tiny_pdf(f"Demo document: {title}"))


def _note(conn, message_id, sent, sender, key, text, spends):
    found = voice.proposals(spends, date.fromisoformat(sent[:10]), voice.context(conn), key)
    response = json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps({"transcript": text, "spends": spends})}]}}]})
    request = json.dumps({"url": ai.GEMINI_URL.format(model=ai.DEFAULT_MODEL),
                          "body": {"contents": [{"role": "user", "parts": [{"text": "(the prompt, with your accounts, categories and usual day)"}]}]}}, indent=2)
    with conn:
        conn.execute(
            """INSERT INTO inbox (message_id, sent_at, sender, sender_key, kind, status, text, provider, request, response, transcript, proposals)
               VALUES (?, ?, ?, ?, 'note', 'review', ?, ?, ?, ?, ?, ?)""",
            (message_id, sent, sender, key, text, f"gemini:{ai.DEFAULT_MODEL}", request, response, text, json.dumps(found)))


def _seed_inbox(conn, today, people, acc):
    """Two notes waiting in Spend > Review and one /report answered, as if Gemini had read them.
    Text, not audio, and nothing is sent anywhere. Both people are linked to chat senders, and
    Meera's note names no account for one spend, so her default fills it in with a warning."""
    db.update_person(conn, people["Aarav"], {"name": "Aarav", "telegram": "me"})
    db.update_person(conn, people["Meera"], {"name": "Meera", "telegram": "5550001", "default_account_id": acc["SBI (UPI)"]})
    sent = f"{today.isoformat()}T09:12:00"
    spends = [
        {"kind": "expense", "amount": 15, "account": "UPI Lite", "category": "Commute", "note": "train to office", "confidence": 0.95},
        {"kind": "expense", "amount": 140, "account": "HDFC (UPI)", "category": "Lunch", "note": "canteen thali", "confidence": 0.9},
        {"kind": "expense", "amount": 60, "account": "Paytm", "category": "Tiffin", "note": "evening snacks", "confidence": 0.7},
    ]
    _note(conn, 101, sent, "You", "me", "train 15 UPI Lite, lunch 140 thali, tiffin 60 paytm se", spends)
    _note(conn, 102, f"{today.isoformat()}T10:05:00", "Meera", "5550001", "auto 60, chai 20 cash", [
        {"kind": "expense", "amount": 60, "category": "Commute", "note": "auto", "confidence": 0.9},
        {"kind": "expense", "amount": 20, "account": "cash", "category": "Tiffin", "note": "chai", "confidence": 0.9},
    ])
    # Yesterday's, already approved, so the history has a row.
    _note(conn, 99, f"{(today - timedelta(days=1)).isoformat()}T19:40:00", "Meera", "5550001", "vegetables 180 sbi", [
        {"kind": "expense", "amount": 180, "account": "sbi", "category": "Grocery", "note": "vegetables", "confidence": 0.95}])
    voice.approve(conn, conn.execute("SELECT id FROM inbox WHERE message_id = 99").fetchone()[0], {"index": "clear"}, today=today)
    with conn:
        conn.execute(
            """INSERT INTO inbox (message_id, sent_at, sender, sender_key, kind, status, text, reply, resolved_at)
               VALUES (100, ?, 'Meera', '5550001', 'command', 'answered', '/report', ?, ?)""",
            (f"{today.isoformat()}T08:40:00", voice.report(conn, "last", today), today.isoformat()))


def _seed_statement(conn, today, acc):
    """A bank statement open in Spend > Review: most rows match Meera's entries, one amount
    differs, and a few are only at the bank."""
    first, account_id = today - timedelta(days=9), acc["SBI (UPI)"]
    rows = [{"day": t["day"], "amount_paise": statement._effect(t, account_id), "payee": (t["note"] or t["category"] or "Transfer").upper()[:8],
             "handle": "", "text": f"UPI/{t['note'] or t['category'] or 'transfer'}"}
            for t in ledger.entries_between(conn, first.isoformat(), today.isoformat()) if statement._effect(t, account_id)]
    spent = next((r for r in rows if r["amount_paise"] < 0), None)
    if spent:
        spent["amount_paise"] -= 1000
    for ago, payee, paise in ((6, "AMAZON P", -34900), (3, "ATM", -200000), (1, "CHAI POI", -4000)):
        rows.append({"day": (today - timedelta(days=ago)).isoformat(), "amount_paise": paise, "payee": payee, "handle": "", "text": payee})
    rows.sort(key=lambda r: r["day"])
    opening = balance = next(b["balance_paise"] for b in ledger.balances(conn, (first - timedelta(days=1)).isoformat()) if b["id"] == account_id)
    for i, r in enumerate(rows):
        balance += r["amount_paise"]
        r.update(balance_paise=balance, ref=f"DEMO{i}")
    statement.start(conn, {"bank": "SBI", "number": "0000", "first": first.isoformat(), "last": today.isoformat(), "opening_paise": opening,
                           "closing_paise": balance, "rows": rows}, account_id, "demo.pdf", _tiny_pdf("Demo statement of account"))


def build(today=None):
    """Create a fresh demo database at db.DEMO_DB and point this process at it."""
    today = today or db.today()
    os.environ["BUDGY_DB"] = str(db.DEMO_DB)
    for suffix in ("", "-wal", "-shm"):
        path = f"{db.DEMO_DB}{suffix}"
        if os.path.exists(path):
            os.remove(path)
    shutil.rmtree(documents.folder(), ignore_errors=True)
    shutil.rmtree(voice.folder(), ignore_errors=True)
    connections.path().unlink(missing_ok=True)
    db.init(seed=False)

    conn = db.connect()
    conn.execute("PRAGMA synchronous = OFF")
    rng = random.Random(20261114)
    with conn:
        conn.execute("INSERT INTO meta (key, value) VALUES ('demo', '1')")
    people = {name: db.add_person(conn, {"name": name})["id"] for name in PEOPLE}   # each with the starter categories
    for person in people.values():
        for name in EXTRA_CATEGORIES:
            ledger.add_category(conn, {"name": name, "kind": "expense", "person_id": person})
    acc = {name: ledger.add_account(conn, {"name": name, "kind": kind, "person_id": people[owner]})["id"]
           for name, kind, owner in ACCOUNTS}
    # By name: an entry on Meera's account is filed under her category of that name.
    cats = {c["name"]: c["id"] for c in ledger.categories(conn, people[PEOPLE[0]])}

    _seed_plan(conn, people, acc, today)
    _seed_spending(conn, rng, acc, cats, today)
    _seed_wealth(conn, rng, people, today)
    _seed_extras(conn, people, today)
    _seed_inbox(conn, today, people, acc)
    _seed_statement(conn, today, acc)
    conn.close()
    return db.DEMO_DB
