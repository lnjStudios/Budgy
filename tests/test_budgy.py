"""Run with:  uv run python -m unittest discover -s tests"""

import base64
import contextlib
import hashlib
import io
import re
import os
import shutil
import socket
import struct
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

os.environ["BUDGY_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")

from budgy import adb, ai, bonds, cas, connections, db, demo, documents, goals, groww, health, income, kite, ledger, phone, prompts, reminders, server, sources, tasker, telegram, usual, voice, wealth  # noqa: E402
import json  # noqa: E402


class BudgyTest(unittest.TestCase):
    def setUp(self):
        path = db.db_path()
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(f"{path}{suffix}"):
                os.remove(f"{path}{suffix}")
        db.init()
        shutil.rmtree(documents.folder(), ignore_errors=True)
        connections.path().unlink(missing_ok=True)
        self.conn = db.connect()
        self.acc = {a["name"]: a["id"] for a in ledger.accounts(self.conn)}
        self.cat = {c["name"]: c["id"] for c in ledger.categories(self.conn)}
        self.me = db.people(self.conn)[0]["id"]

    def tearDown(self):
        self.conn.close()

    def add(self, amount, category="Lunch", day="2026-11-10", **extra):
        body = {"amount": amount, "day": day, "kind": "expense",
                "account_id": self.acc["Bank (UPI)"], "category_id": self.cat[category]}
        body.update(extra)
        return ledger.create_transaction(self.conn, body)

    def test_bulk_edit_note_and_tags(self):
        a = self.add(120, "Lunch", note="canteen", tags=["office"])
        b = self.add(80, "Lunch", note="", tags=["office", "treat"])
        ids = [a["id"], b["id"]]
        r = ledger.bulk_update(self.conn, {"ids": ids, "changes": {
            "note": {"op": "append", "value": "with team"},
            "tags": {"op": "add", "value": "team, office"}}})
        self.assertEqual(r, {"updated": 2})
        a2, b2 = (ledger.get_transaction(self.conn, i) for i in ids)
        self.assertEqual((a2["note"], a2["tags"]), ("canteen with team", ["office", "team"]))
        self.assertEqual((b2["note"], b2["tags"]), ("with team", ["office", "team", "treat"]))
        self.assertEqual(a2["amount_paise"], 12000)      # untouched fields stay

        ledger.bulk_update(self.conn, {"ids": ids, "changes": {
            "note": {"op": "replace", "find": "team", "value": "Ravi"},
            "tags": {"op": "remove", "value": ["office"]}}})
        a3, b3 = (ledger.get_transaction(self.conn, i) for i in ids)
        self.assertEqual((a3["note"], a3["tags"]), ("canteen with Ravi", ["team"]))
        self.assertEqual(b3["tags"], ["team", "treat"])
        self.assertNotIn("office", ledger.tags(self.conn))   # unused tags are dropped

    def test_bulk_edit_other_fields(self):
        a = self.add(120, "Lunch", day="2026-11-10")
        b = self.add(45.5, "Dinner", day="2026-11-30")
        ids = [a["id"], b["id"]]
        ledger.bulk_update(self.conn, {"ids": ids, "changes": {
            "category_id": {"op": "set", "value": self.cat["Tiffin"]},
            "account_id": {"op": "set", "value": self.acc["Cash"]},
            "day": {"op": "shift", "value": 2}}})
        a2, b2 = (ledger.get_transaction(self.conn, i) for i in ids)
        self.assertEqual((a2["category"], a2["account"], a2["day"]), ("Tiffin", "Cash", "2026-11-12"))
        self.assertEqual((b2["day"], b2["amount_paise"]), ("2026-12-02", 4550))
        ledger.bulk_update(self.conn, {"ids": ids, "changes": {"amount": {"op": "set", "value": "40"}}})
        self.assertEqual(ledger.get_transaction(self.conn, b["id"])["amount_paise"], 4000)

    def test_bulk_edit_is_all_or_nothing(self):
        a = self.add(120, "Lunch", note="keep")
        moved = ledger.create_transaction(self.conn, {
            "amount": 500, "day": "2026-11-02", "kind": "transfer",
            "account_id": self.acc["Bank (UPI)"], "to_account_id": self.acc["Cash"]})
        with self.assertRaises(db.ValidationError) as caught:
            ledger.bulk_update(self.conn, {"ids": [a["id"], moved["id"]], "changes": {
                "note": {"op": "set", "value": "changed"},
                "to_account_id": {"op": "set", "value": self.acc["Bank (UPI)"]}}})
        self.assertIn("2nd Nov'26", str(caught.exception))
        self.assertEqual(ledger.get_transaction(self.conn, a["id"])["note"], "keep")
        for bad in ({"ids": [], "changes": {"note": {"op": "clear"}}},
                    {"ids": [a["id"]], "changes": {}},
                    {"ids": [a["id"]], "changes": {"kind": {"op": "set", "value": "income"}}},
                    {"ids": [a["id"]], "changes": {"tags": {"op": "add", "value": ""}}},
                    {"ids": [999], "changes": {"note": {"op": "clear"}}}):
            with self.assertRaises(db.ValidationError):
                ledger.bulk_update(self.conn, bad)

    def test_seeded(self):
        self.assertIn("Cash", self.acc)
        self.assertIn("Tiffin", self.cat)

    def test_amounts_stored_as_paise(self):
        t = self.add("45.50")
        self.assertEqual(t["amount_paise"], 4550)
        self.assertEqual(self.add(0.1)["amount_paise"] + self.add(0.2)["amount_paise"], 30)

    def test_month_summary_adds_up(self):
        self.add(15, "Commute", "2026-11-01")
        self.add(120, "Lunch", "2026-11-01", tags="office")
        self.add(90, "Dinner", "2026-11-03", tags=["Office", "#treat"])
        self.add(500, "Grocery", "2026-10-02")           # previous month, inside compare window
        self.add(999, "Shopping", "2026-10-28")          # previous month, outside compare window
        ledger.create_transaction(self.conn, {
            "amount": 2000, "day": "2026-11-02", "kind": "transfer",
            "account_id": self.acc["Bank (UPI)"], "to_account_id": self.acc["Cash"]})
        ledger.create_transaction(self.conn, {
            "amount": 50000, "day": "2026-11-01", "kind": "income",
            "account_id": self.acc["Bank (UPI)"], "category_id": self.cat["Salary"]})

        s = ledger.month_summary(self.conn, 2026, 11, today=date(2026, 11, 14))
        self.assertEqual(s["total_paise"], 22500)        # the transfer and income are not spending
        self.assertEqual(s["income_paise"], 5000000)
        self.assertEqual(sum(d["paise"] for d in s["by_day"]), s["total_paise"])
        self.assertEqual(sum(c["paise"] for c in s["by_category"]), s["total_paise"])
        self.assertEqual(len(s["by_day"]), 30)
        self.assertEqual((s["days_logged"], s["days_elapsed"]), (2, 14))
        self.assertEqual(s["prev_total_paise"], 50000)
        self.assertEqual(s["prev_through_day"], 14)
        self.assertEqual(sorted(t["tags"] for t in s["transactions"] if t["tags"]), [["office"], ["office", "treat"]])
        self.assertEqual(len(s["transactions"]), 5)
        self.assertEqual((s["fixed_paise"], s["prev_fixed_paise"]), (0, 0))
        self.add(300, "Fixed costs", "2026-11-05")
        self.add(100, "Fixed costs", "2026-10-05")
        s = ledger.month_summary(self.conn, 2026, 11, today=date(2026, 11, 14))
        self.assertEqual((s["total_paise"], s["fixed_paise"], s["prev_fixed_paise"]), (52500, 30000, 10000))
        self.assertEqual([t["fixed"] for t in s["transactions"] if t["kind"] == "expense"][0], 1)

    def test_past_and_future_months(self):
        past = ledger.month_summary(self.conn, 2026, 2, today=date(2026, 11, 14))
        self.assertEqual((past["days_in_month"], past["days_elapsed"]), (28, 28))
        future = ledger.month_summary(self.conn, 2026, 12, today=date(2026, 11, 14))
        self.assertEqual(future["days_elapsed"], 0)
        january = ledger.month_summary(self.conn, 2026, 1, today=date(2026, 11, 14))
        self.assertEqual(january["prev_month"], "2025-12")

    def test_update_and_delete(self):
        t = self.add(100, tags="trip")
        changed = ledger.update_transaction(self.conn, t["id"], {
            "amount": 150, "day": "2026-11-11", "kind": "expense",
            "account_id": self.acc["Cash"], "category_id": self.cat["Dinner"], "tags": ""})
        self.assertEqual((changed["amount_paise"], changed["account"], changed["category"]),
                         (15000, "Cash", "Dinner"))
        self.assertEqual(ledger.tags(self.conn), [])   # unused tags are cleaned up
        self.assertTrue(ledger.delete_transaction(self.conn, t["id"]))
        self.assertFalse(ledger.delete_transaction(self.conn, t["id"]))
        self.assertIsNone(ledger.update_transaction(self.conn, 9999, {}))

    def test_rejects_bad_input(self):
        bad = [
            {"amount": "abc"}, {"amount": 0}, {"amount": -5}, {"amount": "nan"}, {"amount": "inf"},
            {"day": "2026-02-30"}, {"day": ""}, {"kind": "gift"},
            {"account_id": 999}, {"category_id": None}, {"category_id": self.cat["Salary"]},
            {"note": "x" * 301},
        ]
        for patch in bad:
            with self.subTest(patch=patch), self.assertRaises(db.ValidationError):
                self.add(patch.pop("amount", 10), **patch)
        with self.assertRaises(db.ValidationError):
            ledger.create_transaction(self.conn, {
                "amount": 10, "day": "2026-11-01", "kind": "transfer",
                "account_id": self.acc["Cash"], "to_account_id": self.acc["Cash"]})

    def test_dates_read_day_first(self):
        self.assertEqual([db.show_day(d) for d in ("2026-11-15", "2026-11-01", "2026-11-12", "2026-12-23")],
                         ["15th Nov'26", "1st Nov'26", "12th Nov'26", "23rd Dec'26"])
        self.assertEqual(db.show_day("2026-11-02", year=False), "2nd Nov")

    def test_new_category_and_duplicates(self):
        c = ledger.add_category(self.conn, {"name": "Medicine", "kind": "expense"})
        self.assertEqual(self.add(60, day="2026-11-05", category_id=c["id"])["category"], "Medicine")
        with self.assertRaises(db.ValidationError):
            ledger.add_category(self.conn, {"name": "medicine", "kind": "expense"})
        with self.assertRaises(db.ValidationError):
            ledger.add_account(self.conn, {"name": "cash"})

    def test_category_rename_merge_delete(self):
        food = ledger.add_category(self.conn, {"name": "Food", "kind": "expense"})
        self.add(50, category_id=food["id"])
        self.add(70, "Lunch")
        with self.assertRaises(db.ValidationError):      # used, so merge instead
            ledger.delete_category(self.conn, food["id"])
        with self.assertRaises(db.ValidationError):      # kind is fixed once used
            ledger.update_category(self.conn, food["id"], {"name": "Food", "kind": "income"})
        with self.assertRaises(db.ValidationError):      # name taken
            ledger.update_category(self.conn, food["id"], {"name": "lunch"})
        with self.assertRaises(db.ValidationError):      # spending into income
            ledger.merge_category(self.conn, food["id"], {"into": self.cat["Salary"]})
        r = ledger.merge_category(self.conn, food["id"], {"into": self.cat["Lunch"]})
        self.assertEqual((r["name"], r["moved"]), ("Lunch", 1))
        lunch = next(c for c in ledger.lists(self.conn)["categories"] if c["name"] == "Lunch")
        self.assertEqual(lunch["entries"], 2)
        self.assertNotIn("Food", [c["name"] for c in ledger.categories(self.conn)])
        spare = ledger.add_category(self.conn, {"name": "Spare", "kind": "expense"})
        ledger.update_category(self.conn, spare["id"], {"name": "Spare", "kind": "income"})
        self.assertTrue(ledger.delete_category(self.conn, spare["id"]))

    def test_category_colour(self):
        lunch = self.cat["Lunch"]
        colour = lambda: next(c for c in ledger.categories(self.conn) if c["id"] == lunch)["color"]
        self.assertIsNone(colour())                                      # by rank until picked
        ledger.update_category(self.conn, lunch, {"name": "Lunch", "color": "5"})
        self.assertEqual(colour(), 5)
        ledger.update_category(self.conn, lunch, {"name": "Lunch"})      # left out: kept
        self.assertEqual(colour(), 5)
        ledger.update_category(self.conn, lunch, {"name": "Lunch", "color": ""})
        self.assertIsNone(colour())
        self.assertEqual(ledger.add_category(self.conn, {"name": "Pets", "color": 2})["color"], 2)
        with self.assertRaises(db.ValidationError):
            ledger.update_category(self.conn, lunch, {"name": "Lunch", "color": 9})

    def test_category_order(self):
        ids = [c["id"] for c in ledger.categories(self.conn)]
        ledger.reorder_categories(self.conn, {"ids": [ids[1], ids[0], *ids[2:]]})
        self.assertEqual([c["id"] for c in ledger.categories(self.conn)][:2], [ids[1], ids[0]])
        with self.assertRaises(db.ValidationError):
            ledger.reorder_categories(self.conn, {"ids": []})

    def test_delete_account_moving_entries(self):
        old = ledger.add_account(self.conn, {"name": "Old wallet", "kind": "wallet"})["id"]
        self.add(30, account_id=old)
        ledger.create_transaction(self.conn, {"amount": 100, "day": "2026-11-02", "kind": "transfer",
                                              "account_id": self.acc["Cash"], "to_account_id": old})
        usual.add(self.conn, {"person_id": self.me, "label": "Tea", "category_id": self.cat["Other"],
                              "account_id": old, "amount": 10})
        self.assertEqual(next(a for a in ledger.accounts(self.conn) if a["id"] == old)["entries"], 2)
        ledger.delete_account(self.conn, old, {"entries": "move", "into": self.acc["Cash"]})
        self.assertNotIn(old, [a["id"] for a in ledger.accounts(self.conn) + ledger.accounts(self.conn, hidden=True)])
        cash = next(a for a in ledger.accounts(self.conn) if a["id"] == self.acc["Cash"])
        self.assertEqual((cash["entries"], cash["balance_paise"]), (1, -3000))   # the move to itself is gone
        self.assertEqual({i["account"] for i in usual.listing(self.conn)}, {"Bank (UPI)", "Cash"})

    def test_delete_account_with_its_entries(self):
        old = ledger.add_account(self.conn, {"name": "Old cash", "kind": "cash"})["id"]
        bank = self.acc["Bank (UPI)"]
        ledger.create_transaction(self.conn, {"amount": 500, "day": "2026-11-02", "kind": "transfer",
                                              "account_id": bank, "to_account_id": old})
        self.add(200, account_id=old, tags=["gone"])
        ledger.update_account(self.conn, old, {"name": "Old cash", "kind": "cash", "person_id": self.me, "archived": 1})
        self.assertEqual(ledger.accounts(self.conn, hidden=True)[0]["id"], old)
        ledger.delete_account(self.conn, old, {"entries": "delete"})
        bank_now = next(a for a in ledger.accounts(self.conn) if a["id"] == bank)
        self.assertEqual(bank_now["balance_paise"], -50000)   # the 500 really left the bank
        self.assertEqual(ledger.accounts(self.conn, hidden=True), [])
        self.assertEqual(ledger.month_summary(self.conn, 2026, 11, today=date(2026, 11, 14))["total_paise"], 0)
        self.assertNotIn("gone", ledger.tags(self.conn))

    def test_tag_rename_merges_and_delete(self):
        a = self.add(10, tags=["office"])
        b = self.add(20, tags=["work", "office"])
        tags = {t["name"]: t for t in ledger.lists(self.conn)["tags"]}
        self.assertEqual(tags["office"]["entries"], 2)
        r = ledger.rename_tag(self.conn, tags["work"]["id"], {"name": "#Office"})
        self.assertTrue(r["merged"])
        self.assertEqual(ledger.get_transaction(self.conn, b["id"])["tags"], ["office"])
        ledger.delete_tag(self.conn, tags["office"]["id"])
        self.assertEqual(ledger.get_transaction(self.conn, a["id"])["tags"], [])
        self.assertEqual(ledger.get_transaction(self.conn, a["id"])["amount_paise"], 1000)

    def test_pay_a_commitment(self):
        rent = income.add_commitment(self.conn, {"person_id": self.me, "name": "Rent", "amount": 30000,
                                                 "kind": "need", "day_of_month": 5, "category_id": self.cat["Lunch"]})
        self.assertEqual(rent["category_id"], self.cat["Fixed costs"])   # every commitment is filed there
        sip = income.add_commitment(self.conn, {"person_id": self.me, "name": "SIP", "amount": 5000,
                                                "kind": "invest", "day_of_month": 20})
        today = date(2026, 11, 14)
        by_id = lambda p: {c["id"]: c for c in p["commitments"]}
        p = by_id(income.plan(self.conn, 2026, 11, today=today))
        self.assertEqual(p[rent["id"]]["in_days"], -9)               # unpaid: overdue this month
        self.assertEqual(p[sip["id"]]["in_days"], 6)

        paid = income.pay(self.conn, rent["id"], {"account_id": self.acc["Bank (UPI)"], "amount": 31000,
                                                  "day": "2026-11-06", "month": "2026-11"}, today=today)
        entry = ledger.get_transaction(self.conn, paid["transaction_id"])
        self.assertEqual((entry["category"], entry["amount_paise"], entry["note"]), ("Fixed costs", 3100000, "Rent"))
        with self.assertRaises(db.ValidationError):
            income.pay(self.conn, rent["id"], {"month": "2026-11"}, today=today)
        sip_paid = income.pay(self.conn, sip["id"], {"account_id": self.acc["Bank (UPI)"]}, today=today)
        sip_entry = ledger.get_transaction(self.conn, sip_paid["transaction_id"])   # money into Wealth, not spending
        self.assertEqual((sip_entry["kind"], sip_entry["category"], sip_entry["source"]), ("to_wealth", None, "commitment"))
        plan = income.plan(self.conn, 2026, 11, today=today)
        p = by_id(plan)
        self.assertEqual(p[rent["id"]]["next_day"], "2026-12-05")
        self.assertEqual(p[sip["id"]]["paid"]["transaction_id"], sip_paid["transaction_id"])
        self.assertEqual(plan["paid_paise"], 3600000)
        self.assertEqual(plan["spent_paise"], 0)                     # fixed costs are not everyday spending
        marked = income.pay(self.conn, sip["id"], {"month": "2026-12"}, today=today)   # "already logged"
        self.assertIsNone(marked["transaction_id"])

        income.unpay(self.conn, rent["id"], {"month": "2026-11"})
        self.assertIsNone(ledger.get_transaction(self.conn, paid["transaction_id"]))
        # Deleting the entry a payment logged un-pays it too.
        again = income.pay(self.conn, rent["id"], {"account_id": self.acc["Cash"]}, today=today)
        ledger.delete_transaction(self.conn, again["transaction_id"])
        self.assertIsNone(by_id(income.plan(self.conn, 2026, 11, today=today))[rent["id"]]["paid"])

    def test_fixed_costs_category(self):
        fixed = db.fixed_category(self.conn, self.me)
        self.assertEqual(fixed, self.cat["Fixed costs"])
        for bad in (lambda: ledger.delete_category(self.conn, fixed),
                    lambda: ledger.merge_category(self.conn, fixed, {"into": self.cat["Lunch"]}),
                    lambda: ledger.update_category(self.conn, fixed, {"name": "Fixed costs", "kind": "income"})):
            with self.assertRaises(db.ValidationError):
                bad()
        ledger.update_category(self.conn, fixed, {"name": "Commitments"})     # renaming is fine
        ma = db.add_person(self.conn, {"name": "Ma"})["id"]                  # everyone has their own
        self.assertEqual(db.fixed_categories(self.conn), [fixed, db.fixed_category(self.conn, ma)])

    def test_shared_categories_upgrade(self):
        """Before 0.7: one set of categories for the household (and, older still, no fixed costs).
        Each person ends up with the whole set, and everything is filed under its owner's copy."""
        c = self.conn
        c.execute("PRAGMA foreign_keys = OFF")
        with c:
            c.execute("DELETE FROM usual_items")
            c.execute("DROP TABLE categories")
            c.execute("""CREATE TABLE categories (id INTEGER PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE,
                         kind TEXT NOT NULL DEFAULT 'expense', sort INTEGER NOT NULL DEFAULT 0, color INTEGER,
                         UNIQUE (name, kind))""")
            c.execute("DELETE FROM meta WHERE key = 'fixed_category'")
            lunch = c.execute("INSERT INTO categories (name, kind, color) VALUES ('Lunch', 'expense', 3)").lastrowid
            rent = c.execute("INSERT INTO categories (name, kind) VALUES ('Rent', 'expense')").lastrowid
            c.execute("INSERT INTO categories (name, kind) VALUES ('Bills', 'expense'), ('Salary', 'income')")
            ma = c.execute("INSERT INTO people (name) VALUES ('Ma')").lastrowid
            hers = c.execute("INSERT INTO accounts (name, kind, person_id) VALUES ('Ma cash', 'cash', ?)", (ma,)).lastrowid
            add = lambda account, category: c.execute(
                """INSERT INTO transactions (day, amount_paise, kind, account_id, category_id, created_at)
                   VALUES ('2026-11-02', 100, 'expense', ?, ?, '')""", (account, category)).lastrowid
            mine, theirs, paid = add(self.acc["Cash"], lunch), add(hers, lunch), add(hers, rent)
            c.execute("""INSERT INTO commitments (person_id, name, amount_paise, kind, category_id)
                         VALUES (?, 'Rent', 100, 'need', ?), (?, 'SIP', 100, 'invest', NULL)""", (ma, rent, self.me))
            c.execute("""INSERT INTO usual_items (person_id, label, category_id, account_id, amount_paise)
                         VALUES (?, 'Lunch', ?, ?, 100)""", (ma, lunch, hers))
        c.close()
        db.init()
        db.init()                                    # only once: nothing is copied again
        self.conn = c = db.connect()
        for person in (self.me, ma):
            names = sorted(x["name"] for x in ledger.categories(c, person))
            self.assertEqual(names, ["Fixed costs", "Lunch", "Salary"])     # Rent and Bills merged away
        her = {x["name"]: x["id"] for x in ledger.categories(c, ma)}
        category = lambda t: c.execute("SELECT category_id FROM transactions WHERE id = ?", (t,)).fetchone()[0]
        self.assertEqual(category(mine), lunch)                             # ids stay for the first person
        self.assertEqual((category(theirs), category(paid)), (her["Lunch"], her["Fixed costs"]))
        self.assertEqual(next(x for x in ledger.categories(c, ma) if x["name"] == "Lunch")["color"], 3)
        self.assertEqual({(x["person_id"], x["category_id"]) for x in income.commitments(c)},
                         {(self.me, db.fixed_category(c, self.me)), (ma, db.fixed_category(c, ma))})
        self.assertEqual(usual.listing(c, who=ma)[0]["category_id"], her["Lunch"])
        self.assertEqual(c.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_each_person_has_their_own_lists(self):
        ma = db.add_person(self.conn, {"name": "Ma"})["id"]
        hers = ledger.add_account(self.conn, {"name": "Ma cash", "kind": "cash", "person_id": ma})["id"]
        her = {x["name"]: x["id"] for x in ledger.categories(self.conn, ma)}
        self.assertEqual(set(her), {n for n, _k in db.SEED_CATEGORIES})     # a new person starts with the list
        self.assertNotIn(self.cat["Lunch"], her.values())
        her["Pets"] = ledger.add_category(self.conn, {"name": "Pets", "kind": "expense", "person_id": ma})["id"]
        self.assertNotIn("Pets", [x["name"] for x in ledger.categories(self.conn, self.me)])
        self.assertEqual(len(ledger.categories(self.conn)), len(db.SEED_CATEGORIES) * 2 + 1)   # everyone: all

        # An entry is filed under its account owner's category; someone else's maps by name.
        t = self.add(40, account_id=hers, tags=["home"])
        self.assertEqual(t["category_id"], her["Lunch"])
        with self.assertRaises(db.ValidationError):                         # mine has no Pets
            self.add(40, category_id=her["Pets"])
        with self.assertRaises(db.ValidationError):
            ledger.merge_category(self.conn, her["Lunch"], {"into": self.cat["Dinner"]})

        # Tags: each person sees and edits those on their own entries.
        mine = self.add(60, tags=["home", "office"])
        self.assertEqual(ledger.tags(self.conn, ma), ["home"])
        self.assertEqual(ledger.tags(self.conn, self.me), ["home", "office"])
        self.assertEqual([(g["name"], g["entries"]) for g in ledger.lists(self.conn, ma)["tags"]], [("home", 1)])
        home = ledger.lists(self.conn, ma)["tags"][0]["id"]
        self.assertIsNone(ledger.rename_tag(self.conn, ledger.lists(self.conn)["tags"][1]["id"], {"name": "x"}, who=ma))
        ledger.rename_tag(self.conn, home, {"name": "house"}, who=ma)
        self.assertEqual(ledger.get_transaction(self.conn, t["id"])["tags"], ["house"])
        self.assertEqual(ledger.get_transaction(self.conn, mine["id"])["tags"], ["home", "office"])
        ledger.rename_tag(self.conn, home, {"name": "house"}, who=self.me)  # onto hers: one tag now
        self.assertEqual(ledger.tags(self.conn), ["house", "office"])
        house = ledger.lists(self.conn)["tags"][0]["id"]
        self.assertTrue(ledger.delete_tag(self.conn, house, who=ma))
        self.assertEqual(ledger.get_transaction(self.conn, t["id"])["tags"], [])
        self.assertEqual(ledger.get_transaction(self.conn, mine["id"])["tags"], ["house", "office"])

        # For everyone, each person's Lunch adds up as one.
        today = date(2026, 11, 14)
        lunch = [c for c in ledger.month_summary(self.conn, 2026, 11, today=today)["by_category"] if c["name"] == "Lunch"]
        self.assertEqual([c["paise"] for c in lunch], [10000])

    def test_categories_follow_an_account_handed_over(self):
        ma = db.add_person(self.conn, {"name": "Ma"})["id"]
        pets = ledger.add_category(self.conn, {"name": "Pets", "kind": "expense"})["id"]
        t = self.add(70, category_id=pets, account_id=self.acc["Cash"])
        ledger.update_account(self.conn, self.acc["Cash"], {"name": "Cash", "kind": "cash", "person_id": ma})
        her = {x["name"]: x["id"] for x in ledger.categories(self.conn, ma)}
        self.assertEqual(ledger.get_transaction(self.conn, t["id"])["category_id"], her["Pets"])   # made for her

    # ---------- people ----------
    # ---------- people ----------

    def test_rename_person(self):
        self.assertEqual(db.update_person(self.conn, self.me, {"name": "Kobe"})["name"], "Kobe")
        db.add_person(self.conn, {"name": "Ma"})
        with self.assertRaises(db.ValidationError):
            db.update_person(self.conn, self.me, {"name": "ma"})

    def test_remove_person_hands_everything_over(self):
        ma = db.add_person(self.conn, {"name": "Ma"})["id"]
        hers = ledger.add_account(self.conn, {"name": "Ma cash", "kind": "cash", "person_id": ma})["id"]
        self.add(40, day="2026-11-03", account_id=hers)
        for person, amount in ((self.me, 50000), (ma, 20000)):
            income.set_income(self.conn, {"person_id": person, "label": "Salary", "amount": amount,
                                          "payday": 1, "effective_from": "2026-01"})
        goals.add(self.conn, {"person_id": ma, "name": "Trip", "target": 9000})
        health.set_prefs(self.conn, {"start_who": str(ma)})
        self.assertEqual(db.person_things(self.conn, ma), {"accounts": 1, "incomes": 1, "goals": 1})

        with self.assertRaises(db.ValidationError):
            db.remove_person(self.conn, ma, {"into": ma})
        self.assertTrue(db.remove_person(self.conn, ma, {"into": self.me}))
        self.assertEqual([p["id"] for p in db.people(self.conn)], [self.me])
        today = date(2026, 11, 14)
        self.assertEqual(ledger.month_summary(self.conn, 2026, 11, today=today, who=self.me)["total_paise"], 4000)
        labels = sorted(i["label"] for i in income.incomes_for(self.conn, "2026-11", self.me))
        self.assertEqual(labels, ["Salary", "Salary (Ma)"])           # both kept, told apart
        self.assertEqual(goals.listing(self.conn, who=self.me)[0]["name"], "Trip")
        self.assertEqual(health.prefs(self.conn)["start_who"], "")
        names = [x["name"] for x in ledger.categories(self.conn)]
        self.assertEqual(len(names), len(set(names)))                   # hers joined mine of the same name
        self.assertEqual(ledger.lists(self.conn)["categories"][1]["entries"], 1)   # Lunch, with her entry
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM categories WHERE person_id = ?", (ma,)).fetchone()[0], 0)
        with self.assertRaises(db.ValidationError):                     # the last one stays
            db.remove_person(self.conn, self.me, {"into": self.me})

    def test_spending_can_be_split_by_person(self):
        other = db.add_person(self.conn, {"name": "Ma"})["id"]
        hers = ledger.add_account(self.conn, {"name": "Ma cash", "kind": "cash", "person_id": other})["id"]
        self.add(100, day="2026-11-03")
        self.add(40, day="2026-11-03", account_id=hers)
        today = date(2026, 11, 14)
        self.assertEqual(ledger.month_summary(self.conn, 2026, 11, today=today)["total_paise"], 14000)
        self.assertEqual(ledger.month_summary(self.conn, 2026, 11, today=today, who=other)["total_paise"], 4000)
        self.assertEqual(ledger.month_summary(self.conn, 2026, 11, today=today, who=self.me)["total_paise"], 10000)

    # ---------- the salaried plan ----------

    def salary(self, amount, start, **extra):
        return income.set_income(self.conn, {"person_id": self.me, "label": "Salary", "amount": amount,
                                             "payday": 1, "effective_from": start, **extra})

    def test_plan_free_to_spend(self):
        self.salary(100000, "2026-01")
        income.add_commitment(self.conn, {"person_id": self.me, "name": "Rent", "amount": 30000, "kind": "need"})
        income.add_commitment(self.conn, {"person_id": self.me, "name": "SIP", "amount": 20000, "kind": "invest"})
        self.add(30000, "Fixed costs", "2026-11-05")   # pays the commitment, not everyday spending
        self.add(6000, "Grocery", "2026-11-06")
        p = income.plan(self.conn, 2026, 11, today=date(2026, 11, 21))
        self.assertEqual((p["baseline_paise"], p["needs_paise"], p["invest_paise"]), (10000000, 3000000, 2000000))
        self.assertEqual(p["free_paise"], 5000000)
        netflix = income.add_commitment(self.conn, {"person_id": self.me, "name": "Netflix", "amount": 649, "kind": "want"})
        w = income.plan(self.conn, 2026, 11, today=date(2026, 11, 21))
        self.assertEqual((w["wants_paise"], w["needs_paise"], w["free_paise"]), (64900, 3000000, 5000000 - 64900))
        self.assertEqual(health.month_of_living(self.conn, None, date(2026, 11, 21), w["needs_paise"])["needs_paise"],
                         3000000)   # a want is not part of a month of living
        income.delete_commitment(self.conn, netflix["id"])
        self.assertEqual((p["spent_paise"], p["covered_paise"]), (600000, 3000000))
        self.assertEqual(p["covered_category_ids"], [self.cat["Fixed costs"]])   # Days leaves these out of its bars
        self.assertEqual(p["left_paise"], 4400000)
        self.assertEqual(p["days_left"], 10)       # the 21st to the 30th, today included
        self.assertEqual(p["per_day_paise"], 440000)
        self.assertEqual(p["next_payday"], {"day": "2026-12-01", "in_days": 10})

    def test_an_account_given_later_lands_the_figures_typed_before(self):
        bank = self.acc["Bank (UPI)"]
        self.salary(100000, "2026-01")
        line = income.incomes_for(self.conn, "2026-11")[0]
        today = date(2026, 11, 21)
        r = income.set_actual(self.conn, line["id"], {"month": "2026-11", "amount": 93500}, today=today)
        income.set_actual(self.conn, line["id"], {"month": "2026-10", "amount": 90000}, today=today)
        self.assertIsNone(r["transaction_id"])                  # Plan only: no account to land in
        # October's salary was already typed in Spend: that entry is linked, not made twice.
        oct_entry = ledger.create_transaction(self.conn, {"amount": 90000, "day": "2026-10-02", "kind": "income",
                                                          "account_id": bank, "category_id": self.cat["Salary"]})["id"]
        saved = income.update_income(self.conn, line["id"], {"person_id": self.me, "label": "Salary", "amount": 100000,
                                                             "payday": 1, "effective_from": "2026-01", "account_id": bank})
        self.assertEqual(saved["landed"], 2)
        by_month = {m: t for m, t in self.conn.execute("SELECT month, transaction_id FROM income_actuals")}
        self.assertEqual(by_month["2026-10"], oct_entry)
        t = ledger.get_transaction(self.conn, by_month["2026-11"])
        self.assertEqual((t["kind"], t["amount_paise"], t["day"], t["account_id"]), ("income", 9350000, "2026-11-01", bank))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions WHERE kind = 'income'").fetchone()[0], 2)

    def test_a_commitment_is_usually_paid_from_its_account(self):
        card = self.acc["Cash"]
        c = income.add_commitment(self.conn, {"person_id": self.me, "name": "Claude Pro", "amount": 1999, "kind": "want", "account_id": card})
        self.assertEqual(income.commitments(self.conn)[0]["account"], "Cash")
        other = db.add_person(self.conn, {"name": "Partner"})["id"]
        theirs = ledger.add_account(self.conn, {"name": "Theirs", "kind": "bank", "person_id": other})["id"]
        with self.assertRaisesRegex(db.ValidationError, "their own accounts"):
            income.update_commitment(self.conn, c["id"], {"person_id": self.me, "name": "Claude Pro", "amount": 1999, "kind": "want", "account_id": theirs})
        ledger.delete_account(self.conn, card, {"entries": "move", "into": self.acc["Bank (UPI)"]})
        self.assertIsNone(income.commitments(self.conn)[0]["account_id"])

    def test_an_old_sip_payment_becomes_money_into_wealth(self):
        sip = income.add_commitment(self.conn, {"person_id": self.me, "name": "SIP", "amount": 5000, "kind": "invest"})
        txn = ledger.create_transaction(self.conn, {"amount": 5000, "day": "2026-11-10", "kind": "expense", "account_id": self.acc["Bank (UPI)"],
                                                    "category_id": self.cat["Fixed costs"], "note": "SIP"})["id"]
        with self.conn:
            self.conn.execute("INSERT INTO commitment_payments (commitment_id, month, day, amount_paise, transaction_id) VALUES (?, '2026-11', '2026-11-10', 500000, ?)",
                              (sip["id"], txn))
        db.init()
        t = ledger.get_transaction(self.conn, txn)
        self.assertEqual((t["kind"], t["category"], t["source"], t["amount_paise"]), ("to_wealth", None, "commitment", 500000))

    def test_changing_the_account_of_money_moved_into_wealth(self):
        bank, cash = self.acc["Bank (UPI)"], self.acc["Cash"]
        sip = income.add_commitment(self.conn, {"person_id": self.me, "name": "SIP", "amount": 5000, "kind": "invest"})
        paid = income.pay(self.conn, sip["id"], {"account_id": bank, "month": "2026-11", "day": "2026-11-10"}, today=date(2026, 11, 14))
        ledger.set_entry_account(self.conn, paid["transaction_id"], {"account_id": cash})
        self.assertEqual(ledger.get_transaction(self.conn, paid["transaction_id"])["account_id"], cash)
        ledger.set_entry_account(self.conn, paid["transaction_id"], {"account_id": ""})     # not tracked: still paid
        self.assertIsNone(ledger.get_transaction(self.conn, paid["transaction_id"]))
        self.assertEqual(income.payments(self.conn, "2026-11")[sip["id"]]["transaction_id"], None)
        rent = income.add_commitment(self.conn, {"person_id": self.me, "name": "Rent", "amount": 30000, "kind": "need"})
        r = income.pay(self.conn, rent["id"], {"account_id": bank, "month": "2026-11"}, today=date(2026, 11, 14))
        with self.assertRaisesRegex(db.ValidationError, "edit the entry instead"):
            ledger.set_entry_account(self.conn, r["transaction_id"], {"account_id": cash})
        # The emergency fund topped up from the wrong account: moved, then not tracked; its value stays.
        fund = self.holding("Fund", "emergency", 1000)
        put = wealth.move(self.conn, {"holding_id": fund, "way": "in", "amount": 500, "day": "2026-11-20", "account_id": bank})
        ledger.set_entry_account(self.conn, put["transaction_id"], {"account_id": cash})
        self.assertEqual(ledger.get_transaction(self.conn, put["transaction_id"])["account_id"], cash)
        ledger.set_entry_account(self.conn, put["transaction_id"], {"account_id": ""})
        self.assertIsNone(ledger.get_transaction(self.conn, put["transaction_id"]))
        self.assertEqual(self.conn.execute("SELECT value_paise FROM snapshots WHERE holding_id = ? ORDER BY day DESC", (fund,)).fetchone()[0], 150000)

    def test_marking_the_salary_account(self):
        bank = self.acc["Bank (UPI)"]
        self.salary(100000, "2026-01")
        raise_ = self.salary(120000, "2026-12")                 # a raise: a later row of the same line
        line = income.incomes_for(self.conn, "2026-11")[0]
        today = date(2026, 11, 21)
        income.set_actual(self.conn, line["id"], {"month": "2026-11", "amount": 93500}, today=today)
        r = income.set_account(self.conn, line["id"], {"account_id": bank})
        self.assertEqual((r["account"], r["landed"]), ("Bank (UPI)", 1))
        self.assertEqual({a for (a,) in self.conn.execute("SELECT account_id FROM incomes")}, {bank})   # the raise follows
        self.assertIsNotNone(income.incomes_for(self.conn, "2026-11")[0]["transaction_id"])
        partner = income.set_income(self.conn, {"person_id": db.add_person(self.conn, {"name": "Partner"})["id"], "label": "Salary",
                                                "amount": 50000, "payday": 1, "effective_from": "2026-01"})
        theirs = self.conn.execute("SELECT id FROM incomes WHERE person_id != ?", (self.me,)).fetchone()[0]
        with self.assertRaisesRegex(db.ValidationError, "their own accounts"):
            income.set_account(self.conn, theirs, {"account_id": bank})
        self.assertIsNone(income.set_account(self.conn, 999, {"account_id": bank}))
        self.assertTrue(raise_ and partner)

    def test_actual_income_replaces_the_baseline_for_its_month(self):
        bank = self.acc["Bank (UPI)"]
        self.salary(100000, "2026-01", account_id=bank)
        line = income.incomes_for(self.conn, "2026-11")[0]
        today = date(2026, 11, 21)
        p = income.plan(self.conn, 2026, 11, today=today)
        self.assertEqual((p["income_paise"], p["free_paise"], p["estimated"]), (10000000, 10000000, True))
        due = [r for r in income.reminders(self.conn, None, today, 3) if r.get("income_id")]
        self.assertEqual((len(due), due[0]["due"], due[0]["month"]), (1, True, "2026-11"))

        r = income.set_actual(self.conn, line["id"], {"month": "2026-11", "amount": "93,500".replace(",", "")}, today=today)
        self.assertEqual(r["day"], "2026-11-01")                 # logged on payday
        t = ledger.get_transaction(self.conn, r["transaction_id"])
        self.assertEqual((t["kind"], t["amount_paise"], t["account_id"], t["category_id"]),
                         ("income", 9350000, bank, self.cat["Salary"]))
        p = income.plan(self.conn, 2026, 11, today=today)
        self.assertEqual((p["baseline_paise"], p["income_paise"], p["free_paise"], p["estimated"]),
                         (10000000, 9350000, 9350000, False))
        self.assertEqual(p["other_income_paise"], 0)             # the salary entry is not "other" income
        self.assertFalse([r for r in income.reminders(self.conn, None, today, 3) if r.get("income_id")])
        self.assertEqual(income.plan(self.conn, 2026, 12, today=today)["free_paise"], 10000000)   # next month: baseline

        # Changing it changes the entry; editing the entry in Spend changes it; deleting it clears it.
        income.set_actual(self.conn, line["id"], {"month": "2026-11", "amount": 104000}, today=today)
        self.assertEqual(ledger.get_transaction(self.conn, r["transaction_id"])["amount_paise"], 10400000)
        ledger.update_transaction(self.conn, r["transaction_id"], {**t, "amount": 105000, "category_id": t["category_id"]})
        self.assertEqual(income.plan(self.conn, 2026, 11, today=today)["income_paise"], 10500000)
        ledger.delete_transaction(self.conn, r["transaction_id"])
        self.assertTrue(income.plan(self.conn, 2026, 11, today=today)["estimated"])

        # Nothing came (unpaid leave): zero, no entry. Emptying goes back to the baseline.
        income.set_actual(self.conn, line["id"], {"month": "2026-11", "amount": 50000}, today=today)
        z = income.set_actual(self.conn, line["id"], {"month": "2026-11", "amount": 0}, today=today)
        self.assertIsNone(z["transaction_id"])
        self.assertEqual(income.plan(self.conn, 2026, 11, today=today)["income_paise"], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions WHERE kind = 'income'").fetchone()[0], 0)
        income.set_actual(self.conn, line["id"], {"month": "2026-11", "amount": ""}, today=today)
        self.assertEqual(income.plan(self.conn, 2026, 11, today=today)["income_paise"], 10000000)

        # A raise later on keeps the month's actual (it belongs to the line), and so does removing it again.
        income.set_actual(self.conn, line["id"], {"month": "2026-11", "amount": 99000}, today=today)
        self.salary(110000, "2026-10", account_id=bank)
        self.assertEqual(income.plan(self.conn, 2026, 11, today=today)["income_paise"], 9900000)
        newer = income.incomes_for(self.conn, "2026-11")[0]["id"]
        income.delete_income(self.conn, line["id"])
        self.assertEqual(income.incomes_for(self.conn, "2026-11")[0]["id"], newer)
        self.assertEqual(income.plan(self.conn, 2026, 11, today=today)["income_paise"], 9900000)

    def test_income_account_must_be_theirs_and_clears_with_the_account(self):
        ma = db.add_person(self.conn, {"name": "Ma"})["id"]
        with self.assertRaises(db.ValidationError):
            self.salary(50000, "2026-01", account_id=ledger.add_account(
                self.conn, {"name": "Ma bank", "kind": "bank", "person_id": ma})["id"])
        mine = ledger.add_account(self.conn, {"name": "Salary bank", "kind": "bank", "person_id": self.me})["id"]
        self.salary(50000, "2026-01", account_id=mine)
        ledger.update_account(self.conn, mine, {"name": "Salary bank", "kind": "bank", "person_id": ma})
        self.assertIsNone(income.incomes_for(self.conn, "2026-11")[0]["account_id"])   # handed over: no longer theirs

    def test_raise_keeps_older_months(self):
        self.salary(80000, "2026-01")
        self.salary(95000, "2026-09")
        today = date(2026, 11, 14)
        self.assertEqual(income.plan(self.conn, 2026, 8, today=today)["baseline_paise"], 8000000)
        self.assertEqual(income.plan(self.conn, 2026, 9, today=today)["baseline_paise"], 9500000)
        self.assertEqual(income.plan(self.conn, 2025, 12, today=today)["baseline_paise"], 0)
        self.assertEqual(len(income.plan(self.conn, 2026, 11, today=today)["incomes"]), 1)
        self.salary(96000, "2026-09")              # same month again corrects the figure
        self.assertEqual(income.plan(self.conn, 2026, 11, today=today)["baseline_paise"], 9600000)

    def test_payday_past_month_end_and_overspend(self):
        self.salary(10000, "2026-01", payday=31)
        self.add(15000, "Shopping", "2026-11-02")
        p = income.plan(self.conn, 2026, 11, today=date(2026, 11, 14))
        self.assertEqual(p["next_payday"]["day"], "2026-11-30")
        self.assertEqual((p["left_paise"], p["per_day_paise"]), (-500000, 0))

    def test_plan_rejects_bad_input(self):
        for bad in ({"amount": 0}, {"payday": 0}, {"payday": 32}, {"effective_from": "2026-13"}, {"person_id": 99}):
            with self.subTest(bad=bad), self.assertRaises(db.ValidationError):
                self.salary(bad.pop("amount", 50000), bad.pop("effective_from", "2026-01"), **bad)
        with self.assertRaises(db.ValidationError):
            income.add_commitment(self.conn, {"person_id": self.me, "name": "X", "amount": 5, "kind": "luxury"})

    # ---------- wealth ----------

    def holding(self, name, klass, value, day="2026-11-01", invested="", place="Zerodha Kite"):
        places = {p["name"]: p["id"] for p in wealth.places(self.conn)}
        return wealth.add_holding(self.conn, {
            "place_id": places[place], "person_id": self.me, "name": name, "asset_class": klass,
            "value": value, "invested": invested, "day": day})["id"]

    def test_holding_types_renamed_and_counted(self):
        self.holding("Stocks", "stocks", 1000)
        self.holding("Bitcoin", "retirement", 500)
        r = wealth.update_class(self.conn, "retirement", {"name": "Crypto"})
        self.assertEqual((r["label"], r["default"]), ("Crypto", "Retirement"))
        with self.assertRaises(db.ValidationError):
            wealth.update_class(self.conn, "gold", {"name": "crypto"})
        self.assertIsNone(wealth.update_class(self.conn, "nft", {"name": "x"}))
        s = wealth.summary(self.conn, today=date(2026, 11, 14))
        self.assertIn("Crypto", [c["label"] for c in s["by_class"]])
        self.assertIn("Crypto", [h["class_label"] for p in s["places"] for h in p["holdings"]])
        lists = wealth.lists(self.conn)
        self.assertEqual(next(p for p in lists["places"] if p["name"] == "Zerodha Kite")["holdings"], 2)
        self.assertEqual(next(c for c in lists["classes"] if c["key"] == "retirement")["holdings"], 1)
        wealth.update_class(self.conn, "retirement", {"name": ""})          # back to the default
        self.assertEqual(wealth.classes(self.conn)[6]["label"], "Retirement")

    def test_places_are_each_persons_own(self):
        self.holding("Stocks", "stocks", 1000)                       # mine, at my Zerodha Kite
        ma = db.add_person(self.conn, {"name": "Ma"})["id"]
        self.assertEqual(wealth.places(self.conn, ma), [])           # a new person starts with none
        hers = wealth.add_place(self.conn, {"name": "Her bank", "kind": "bank", "person_id": ma})["id"]
        wealth.add_holding(self.conn, {"place_id": hers, "person_id": ma, "name": "FD", "asset_class": "stocks",
                                       "value": 500, "day": "2026-11-01"})
        wealth.add_place(self.conn, {"name": "Smallcase", "kind": "broker", "person_id": ma})
        names = lambda who: {p["name"]: p["holdings"] for p in wealth.lists(self.conn, who)["places"]}
        self.assertEqual(names(ma), {"Her bank": 1, "Smallcase": 0})  # an empty place is still only hers
        self.assertEqual(names(self.me)["Zerodha Kite"], 1)
        self.assertNotIn("Her bank", names(self.me))
        self.assertEqual(len(names(None)), len(wealth.places(self.conn)))
        stocks = lambda who: next(c for c in wealth.lists(self.conn, who)["classes"] if c["key"] == "stocks")["holdings"]
        self.assertEqual((stocks(None), stocks(self.me), stocks(ma)), (2, 1, 1))   # types stay, counts are theirs
        # The same name is fine for two people; a holding given to her moves to her place of that name.
        kite = next(p["id"] for p in wealth.places(self.conn, self.me) if p["name"] == "Zerodha Kite")
        gold = wealth.add_holding(self.conn, {"place_id": kite, "person_id": ma, "name": "Gold", "asset_class": "gold",
                                              "value": 100, "day": "2026-11-01"})
        her_kite = next(p for p in wealth.places(self.conn, ma) if p["name"] == "Zerodha Kite")
        self.assertEqual(gold["place_id"], her_kite["id"])
        with self.assertRaises(db.ValidationError):
            wealth.add_place(self.conn, {"name": "smallcase", "kind": "broker", "person_id": ma})
        # Removing her hands her places over: same names join mine, the rest move.
        db.remove_person(self.conn, ma, {"into": self.me})
        self.assertEqual(sorted(names(self.me)), sorted(set(names(self.me)) | {"Her bank"}))
        self.assertEqual(names(self.me)["Zerodha Kite"], 2)
        self.assertEqual([p["name"] for p in wealth.places(self.conn) if p["name"].lower() == "zerodha kite"], ["Zerodha Kite"])

    def test_shared_places_are_split_by_who_holds_there(self):
        ma = db.add_person(self.conn, {"name": "Ma"})["id"]
        kite = next(p["id"] for p in wealth.places(self.conn, self.me) if p["name"] == "Zerodha Kite")
        self.holding("Stocks", "stocks", 1000)
        wealth.add_holding(self.conn, {"place_id": kite, "person_id": ma, "name": "Hers", "asset_class": "stocks",
                                       "value": 500, "day": "2026-11-01"})
        # Back to how it was before: one household list of places, a name used once.
        self.conn.commit()
        self.conn.execute("PRAGMA foreign_keys = OFF")
        with self.conn:
            self.conn.execute("CREATE TABLE old_places (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, kind TEXT)")
            self.conn.execute("INSERT INTO old_places SELECT MIN(id), name, kind FROM places GROUP BY name")
            self.conn.execute("""UPDATE holdings SET place_id = (SELECT o.id FROM old_places o JOIN places p
                                 ON p.name = o.name WHERE p.id = holdings.place_id)""")
            self.conn.execute("DROP TABLE places")
            self.conn.execute("ALTER TABLE old_places RENAME TO places")
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("INSERT INTO places (name, kind) VALUES ('Empty one', 'other')")
        self.conn.commit()
        db.init()
        mine, hers = (lambda who: {p["name"] for p in wealth.places(self.conn, who)})(self.me), {p["name"] for p in wealth.places(self.conn, ma)}
        self.assertIn("Zerodha Kite", mine & hers)                   # held by both: one each
        self.assertIn("Empty one", mine & hers)                      # nobody's yet: everyone's
        for h in self.conn.execute("SELECT h.person_id, p.person_id AS place_owner FROM holdings h JOIN places p ON p.id = h.place_id"):
            self.assertEqual(h["person_id"], h["place_owner"])
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_holding_types_added_and_deleted(self):
        today = date(2026, 11, 14)
        colors = lambda: {c["key"]: c["color"] for c in wealth.classes(self.conn)}
        with self.assertRaises(db.ValidationError):                     # eight asset colours are all taken
            wealth.add_class(self.conn, {"name": "Crypto"})
        loan = wealth.add_class(self.conn, {"name": "Family loan", "liability": True})
        self.assertEqual((loan["liability"], loan["color"]), (True, None))   # owed types need no colour
        gold = self.holding("Coins", "gold", 3000)
        self.holding("Bars", "gold", 2000)
        self.holding("Shares", "stocks", 1000)
        with self.assertRaises(db.ValidationError):                     # an asset cannot become a debt
            wealth.delete_class(self.conn, "gold", {"holdings": "move", "into": loan["key"]})
        r = wealth.delete_class(self.conn, "gold", {"holdings": "move", "into": "retirement"})
        self.assertEqual((r["holdings"], r["moved_to"]), (2, "retirement"))
        self.assertEqual(wealth.summary(self.conn, today=today)["assets_paise"], 600000)   # nothing lost
        self.assertNotIn("gold", colors())
        # Gold's colour is free again: a new type takes it, and the others keep theirs.
        crypto = wealth.add_class(self.conn, {"name": "Crypto"})
        self.assertEqual((crypto["color"], colors()["retirement"]), (8, 7))
        self.holding("Bitcoin", crypto["key"], 400)
        wealth.delete_class(self.conn, crypto["key"], {"holdings": "delete"})
        self.assertEqual(wealth.summary(self.conn, today=today)["assets_paise"], 600000)
        self.assertFalse(self.conn.execute("SELECT 1 FROM snapshots WHERE holding_id NOT IN (SELECT id FROM holdings)").fetchone())
        for kept in ("stocks", "emergency"):                            # Kite, money you can use, the emergency fund
            with self.subTest(kept=kept), self.assertRaises(db.ValidationError):
                wealth.delete_class(self.conn, kept, {})
        with self.assertRaises(db.ValidationError):                     # a new type needs its own name
            wealth.add_class(self.conn, {"name": "bank & CASH"})
        with self.assertRaises(db.ValidationError):
            wealth.add_holding(self.conn, {"place_id": 1, "person_id": self.me, "name": "x", "asset_class": "gold",
                                           "value": 1, "day": "2026-11-01"})
        self.assertIsNone(wealth.delete_class(self.conn, "gold", {}))
        self.assertEqual(self.conn.execute("SELECT asset_class FROM holdings WHERE id = ?", (gold,)).fetchone()[0], "retirement")

    def test_old_holding_type_names_carry_over(self):
        # Before 0.5 the set was fixed and renames lived in meta.
        with self.conn:
            self.conn.execute("DELETE FROM holding_types")
            self.conn.execute("INSERT INTO meta (key, value) VALUES ('class.retirement', 'Crypto')")
        db.init()
        types = wealth.classes(self.conn)
        self.assertEqual([c["key"] for c in types][:3], ["stocks", "mf", "bonds"])
        self.assertEqual((types[6]["label"], types[6]["color"], types[8]["color"]), ("Crypto", 7, None))
        self.assertIsNone(self.conn.execute("SELECT 1 FROM meta WHERE key LIKE 'class.%'").fetchone())

    def test_holding_type_colour_is_swapped(self):
        colors = lambda: {c["key"]: c["color"] for c in wealth.classes(self.conn)}
        before = colors()
        wealth.update_class(self.conn, "emergency", {"name": "Emergency fund", "color": before["stocks"]})
        after = colors()
        self.assertEqual((after["emergency"], after["stocks"]), (before["stocks"], before["emergency"]))
        self.assertEqual(len({c for c in after.values() if c}), 8)          # still one each
        wealth.update_class(self.conn, "loan", {"name": "Loans", "color": 3})
        self.assertIsNone(colors()["loan"])                                 # owed types stay grey
        for bad in (0, 9, "red"):
            with self.subTest(bad=bad), self.assertRaises(db.ValidationError):
                wealth.update_class(self.conn, "gold", {"name": "Gold", "color": bad})

    def test_emergency_type_from_older_databases(self):
        # Before 0.6 there was no emergency type: one named for it is adopted, holdings and all,
        # and cash marked "kept aside" moves to it.
        retire = self.holding("Liquid fund", "retirement", 1000)
        with self.conn:
            self.conn.execute("DELETE FROM holding_types WHERE key = 'emergency'")
            self.conn.execute("UPDATE holding_types SET name = 'Emergency Fund' WHERE key = 'retirement'")
            self.conn.execute("ALTER TABLE holdings ADD COLUMN reserved INTEGER NOT NULL DEFAULT 0")
        kept = self.holding("Kept aside", "cash", 2000)
        spend = self.holding("Savings", "cash", 3000)
        with self.conn:
            self.conn.execute("UPDATE holdings SET reserved = 1 WHERE id = ?", (kept,))
        db.init()
        klass = lambda h: self.conn.execute("SELECT asset_class FROM holdings WHERE id = ?", (h,)).fetchone()[0]
        self.assertEqual([klass(h) for h in (retire, kept, spend)], ["emergency", "emergency", "cash"])
        t = next(c for c in wealth.classes(self.conn) if c["key"] == "emergency")
        self.assertEqual((t["label"], t["color"], t["default"]), ("Emergency Fund", 7, "Emergency fund"))
        self.assertNotIn("retirement", [c["key"] for c in wealth.classes(self.conn)])
        # Nothing named for it: a new type with the free colour.
        with self.conn:
            self.conn.execute("DELETE FROM holdings WHERE asset_class = 'emergency'")
            self.conn.execute("DELETE FROM holding_types WHERE key = 'emergency'")
        db.init()
        self.assertEqual(next(c for c in wealth.classes(self.conn) if c["key"] == "emergency")["color"], 6)

    def test_net_worth(self):
        today = date(2026, 11, 14)
        stocks = self.holding("Stocks", "stocks", 100000, "2026-09-10", invested=80000)
        self.holding("Bonds", "bonds", 50000, "2026-10-20", place="Wint Wealth")
        bank = wealth.add_place(self.conn, {"name": "My bank", "kind": "bank", "person_id": self.me})["id"]
        wealth.add_holding(self.conn, {"place_id": bank, "person_id": self.me, "name": "Car loan",
                                       "asset_class": "loan", "value": 30000, "day": "2026-10-01"})
        wealth.add_snapshot(self.conn, {"holding_id": stocks, "day": "2026-11-10", "value": 120000, "invested": 90000})

        w = wealth.summary(self.conn, today=today)
        self.assertEqual((w["assets_paise"], w["owed_paise"], w["net_paise"]), (17000000, 3000000, 14000000))
        self.assertEqual((w["invested_paise"], w["gain_paise"]), (9000000, 3000000))   # only tracked money
        by_day = {t["day"]: t["net_paise"] for t in w["timeline"]}
        self.assertEqual(by_day["2026-09-30"], 10000000)   # stocks only, at their September value
        self.assertEqual(by_day["2026-10-31"], 12000000)   # + bonds - loan
        self.assertEqual(w["month_change_paise"], 2000000)
        self.assertEqual(w["stale_count"], 0)
        self.assertEqual(wealth.summary(self.conn, today=date(2027, 1, 1))["stale_count"], 3)
        empty = [p for p in w["places"] if not p["holdings"]]
        self.assertEqual({p["name"] for p in empty}, {"Zerodha Coin", "smallcase"})   # still listed, ready to fill

    def test_snapshot_same_day_replaces_and_delete_cascades(self):
        h = self.holding("Fund", "mf", 1000)
        wealth.add_snapshot(self.conn, {"holding_id": h, "day": "2026-11-01", "value": 1500})
        self.assertEqual(wealth.summary(self.conn, today=date(2026, 11, 14))["net_paise"], 150000)
        self.assertTrue(wealth.delete_holding(self.conn, h))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0], 0)
        for bad in ({"asset_class": "nft"}, {"value": -1}, {"day": "soon"}):
            with self.subTest(bad=bad), self.assertRaises(db.ValidationError):
                wealth.add_holding(self.conn, {"place_id": 1, "person_id": self.me, "name": "X",
                                               "asset_class": "mf", "value": 1, "day": "2026-11-01", **bad})


    # ---------- sources, reminders, documents, connections ----------

    def test_account_can_be_renamed_and_archived(self):
        acc = self.acc["RailOne wallet"]
        t = self.add(500, "Commute", account_id=acc)
        ledger.update_account(self.conn, acc, {"name": "R-Wallet", "kind": "wallet", "person_id": self.me})
        self.assertEqual(ledger.get_transaction(self.conn, t["id"])["account"], "R-Wallet")
        ledger.update_account(self.conn, acc, {"name": "R-Wallet", "kind": "wallet", "person_id": self.me, "archived": True})
        self.assertNotIn("R-Wallet", [a["name"] for a in ledger.accounts(self.conn)])
        self.assertEqual(ledger.get_transaction(self.conn, t["id"])["amount_paise"], 50000)   # history stays
        with self.assertRaises(db.ValidationError):
            ledger.update_account(self.conn, acc, {"name": "Cash", "kind": "wallet", "person_id": self.me})

    def test_place_delete_only_when_empty(self):
        slice_bank = wealth.add_place(self.conn, {"name": "slice", "kind": "bank", "person_id": self.me})["id"]
        h = wealth.add_holding(self.conn, {"place_id": slice_bank, "person_id": self.me, "name": "Emergency fund",
                                           "asset_class": "cash", "value": 100000, "day": "2026-11-01"})["id"]
        with self.assertRaises(db.ValidationError):
            wealth.delete_place(self.conn, slice_bank)
        wealth.delete_holding(self.conn, h)
        self.assertTrue(wealth.delete_place(self.conn, slice_bank))

    def test_emergency_fund_moves_with_an_account(self):
        bank = self.acc["Bank (UPI)"]
        balance = lambda: next(a for a in ledger.accounts(self.conn) if a["id"] == bank)["balance_paise"]
        value = lambda: self.conn.execute("SELECT value_paise FROM snapshots WHERE holding_id = ? ORDER BY day DESC LIMIT 1",
                                          (fund,)).fetchone()[0]
        fund = wealth.add_holding(self.conn, {"place_id": 1, "person_id": self.me, "name": "Emergency fund",
                                              "asset_class": "emergency", "value": 50000, "day": "2026-11-01"})["id"]
        start = balance()
        put = wealth.move(self.conn, {"holding_id": fund, "way": "in", "amount": 10000, "day": "2026-11-05", "account_id": bank})
        self.assertEqual((value(), balance()), (6000000, start - 1000000))
        out = wealth.move(self.conn, {"holding_id": fund, "way": "out", "amount": 2000, "day": "2026-11-20", "account_id": bank})
        self.assertEqual((value(), balance()), (5800000, start - 800000))
        t = ledger.get_transaction(self.conn, out["transaction_id"])
        self.assertEqual((t["kind"], t["source"], t["note"]), ("from_wealth", "holding", "Emergency fund"))
        wealth.move(self.conn, {"holding_id": fund, "way": "in", "amount": 500, "day": "2026-11-21", "account_id": ""})
        self.assertEqual((value(), balance()), (5850000, start - 800000))     # not tracked in Spend: only the fund
        with self.assertRaises(db.ValidationError):                            # changed in Wealth, never in Spend
            ledger.update_transaction(self.conn, t["id"], {"amount": 1, "day": "2026-11-20", "kind": "from_wealth",
                                                           "account_id": bank, "source": "holding"})
        for bad in ({"way": "out", "amount": 999999, "day": "2026-11-22"},      # more than is in it
                    {"way": "in", "amount": 10, "day": "2026-11-02"}):          # before its last value
            with self.assertRaises(db.ValidationError):
                wealth.move(self.conn, {"holding_id": fund, "account_id": bank, **bad})
        # Deleting the first put in takes it back from every value since, and from the account.
        ledger.delete_transaction(self.conn, put["transaction_id"])
        self.assertEqual((value(), balance()), (4850000, start + 200000))
        self.assertEqual([r[0] for r in self.conn.execute(
            "SELECT value_paise FROM snapshots WHERE holding_id = ? ORDER BY day", (fund,))], [5000000, 5000000, 4800000, 4850000])

    def test_timeline_split_by_place_and_type(self):
        kite = wealth.add_place(self.conn, {"name": "Broker X", "kind": "broker", "person_id": self.me})["id"]
        bank = wealth.add_place(self.conn, {"name": "slice", "kind": "bank", "person_id": self.me})["id"]
        ids = []
        for place, name, klass, day, value in ((kite, "Stocks", "stocks", "2026-09-10", 100000),
                                               (bank, "Emergency fund", "emergency", "2026-10-05", 50000),
                                               (bank, "Car loan", "loan", "2026-10-05", 20000)):
            ids.append(wealth.add_holding(self.conn, {"place_id": place, "person_id": self.me, "name": name,
                                                      "asset_class": klass, "value": value, "day": day})["id"])
        wealth.add_snapshot(self.conn, {"holding_id": ids[0], "day": "2026-11-20", "value": 120000})
        line = {t["day"]: t["parts"] for t in wealth.summary(self.conn, today=date(2026, 11, 30))["timeline"]}
        self.assertEqual(line["2026-09-30"].get(f"p:{kite}"), 10000000)
        self.assertNotIn(f"p:{bank}", line["2026-09-30"])                       # nothing there yet
        self.assertEqual(line["2026-10-31"][f"p:{bank}"], 3000000)             # the loan counts against it
        self.assertEqual((line["2026-10-31"]["t:emergency"], line["2026-10-31"]["t:loan"]), (5000000, -2000000))
        self.assertEqual(line["2026-11-30"]["t:stocks"], 12000000)

    def test_reminder_due_cycle(self):
        health.set_prefs(self.conn, {"remind_ahead": 0})
        r = reminders.add(self.conn, {"title": "Drop in the SBI statement", "days": "1, 16"},
                          today=date(2026, 11, 3))["id"]
        state = lambda day: reminders.listing(self.conn, today=day)[0]
        self.assertFalse(state(date(2026, 11, 15))["due"])              # new: waits for its next day
        self.assertEqual(state(date(2026, 11, 15))["next_day"], "2026-11-16")
        due = state(date(2026, 11, 20))
        self.assertEqual((due["due"], due["due_day"], due["days_to"]), (True, "2026-11-16", -4))
        reminders.mark_done(self.conn, r, today=date(2026, 11, 20))
        self.assertFalse(state(date(2026, 11, 30))["due"])
        self.assertTrue(state(date(2026, 12, 1))["due"])
        health.set_prefs(self.conn, {"remind_ahead": 3})                # now it shows three days early
        early = state(date(2026, 11, 28))
        self.assertEqual((early["due"], early["due_day"], early["days_to"]), (True, "2026-12-01", 3))
        self.assertFalse(state(date(2026, 11, 27))["due"])
        reminders.mark_done(self.conn, r, today=date(2026, 11, 29))     # done early counts for that day
        self.assertFalse(state(date(2026, 12, 2))["due"])
        self.assertEqual(state(date(2026, 12, 2))["next_day"], "2026-12-16")
        reminders.update(self.conn, r, {"title": "Month end", "days": "31"})
        self.assertEqual(state(date(2027, 2, 10))["next_day"], "2027-02-28")   # clamps to short months
        for bad in ("", "0", "32", "soon", "1,2,3,4,5"):
            with self.subTest(bad=bad), self.assertRaises(db.ValidationError):
                reminders.add(self.conn, {"title": "X", "days": bad})

    def test_reminder_weekly_and_every_few_days(self):
        health.set_prefs(self.conn, {"remind_ahead": 1})
        state = lambda rid, day: next(r for r in reminders.listing(self.conn, today=day) if r["id"] == rid)
        # Every Sunday (2026-11-22 is a Sunday), shown a day early.
        sun = reminders.add(self.conn, {"title": "Week check", "repeat": "week", "days": "6"},
                            today=date(2026, 11, 18))["id"]
        self.assertEqual(state(sun, date(2026, 11, 20))["next_day"], "2026-11-22")
        self.assertFalse(state(sun, date(2026, 11, 20))["due"])
        self.assertTrue(state(sun, date(2026, 11, 21))["due"])
        self.assertEqual(state(sun, date(2026, 11, 24))["days_to"], -2)                  # overdue until done
        reminders.mark_done(self.conn, sun, today=date(2026, 11, 24))
        self.assertEqual(state(sun, date(2026, 11, 24))["next_day"], "2026-11-29")
        reminders.update(self.conn, sun, {"title": "Week check", "repeat": "week", "days": "0, 3"})
        self.assertEqual(state(sun, date(2026, 11, 24))["next_day"], "2026-11-26")      # Mon and Thu
        # Every 7 days from a first date: due on that date, then every week after.
        week = reminders.add(self.conn, {"title": "Pass", "repeat": "days", "every_days": 7, "due_from": "2026-12-03"},
                             today=date(2026, 11, 20))["id"]
        r = state(week, date(2026, 11, 20))
        self.assertEqual((r["due"], r["next_day"], r["days_to"]), (False, "2026-12-03", 13))
        self.assertTrue(state(week, date(2026, 12, 2))["due"])
        reminders.mark_done(self.conn, week, today=date(2026, 12, 3))
        self.assertEqual(state(week, date(2026, 12, 5))["next_day"], "2026-12-10")
        self.assertEqual(state(week, date(2027, 1, 20))["due_day"], "2027-01-21")         # still on the cycle
        today_one = reminders.add(self.conn, {"title": "T", "repeat": "days", "every_days": 3, "due_from": "2026-11-20"},
                                  today=date(2026, 11, 20))["id"]
        self.assertTrue(state(today_one, date(2026, 11, 20))["due"])                     # starting today: due today
        for bad in ({"repeat": "week", "days": ""}, {"repeat": "week", "days": "7"},
                    {"repeat": "days", "every_days": 1, "due_from": "2026-11-20"},
                    {"repeat": "days", "every_days": 7}, {"repeat": "yearly", "days": "1"}):
            with self.subTest(bad=bad), self.assertRaises(db.ValidationError):
                reminders.add(self.conn, {"title": "X", **bad})

    def test_entry_links_are_kept_through_edits(self):
        t = self.add(120, links="https://www.swiggy.com/order/123\n\n  UPI ref  4321 \nhttps://www.swiggy.com/order/123")
        self.assertEqual(t["links"], ["https://www.swiggy.com/order/123", "UPI ref 4321"])   # blanks and repeats dropped
        ledger.bulk_update(self.conn, {"ids": [t["id"]], "changes": {"note": {"op": "set", "value": "dinner"}}})
        self.assertEqual(ledger.get_transaction(self.conn, t["id"])["links"], t["links"])     # bulk edit leaves them
        ledger.update_transaction(self.conn, t["id"], {**t, "amount": 120, "links": ["order 9"]})
        self.assertEqual(ledger.get_transaction(self.conn, t["id"])["links"], ["order 9"])
        with self.assertRaises(db.ValidationError):
            self.add(10, links=[f"ref {i}" for i in range(ledger.MAX_LINKS + 1)])

    def test_bills_filed_with_an_entry(self):
        t = self.add(450, "Grocery", note="DMart", day="2026-11-12")
        d = documents.add(self.conn, {"transaction_id": t["id"], "filename": "image.png"}, b"png")
        # Named, dated and owned like the entry; filed as a receipt.
        self.assertEqual((d["title"], d["kind"], d["day"], d["person_id"]), ("DMart", "receipt", "2026-11-12", self.me))
        self.assertEqual([x["id"] for x in documents.for_entry(self.conn, t["id"])], [d["id"]])
        self.assertEqual(ledger.get_transaction(self.conn, t["id"])["receipts"], 1)
        self.assertEqual(self.add(10)["receipts"], 0)
        with self.assertRaises(db.ValidationError):
            documents.add(self.conn, {"transaction_id": 999999, "filename": "x.png"}, b"png")
        # Deleting the entry keeps the bill in Documents.
        ledger.delete_transaction(self.conn, t["id"])
        kept = documents.listing(self.conn, today=date(2026, 11, 14))["documents"]
        self.assertEqual([(x["id"], x["transaction_id"]) for x in kept], [(d["id"], None)])

    def test_documents_are_filed_by_financial_year(self):
        self.assertEqual(documents.financial_year("2026-03-31"), "2025-26")
        self.assertEqual(documents.financial_year("2026-04-01"), "2026-27")
        d = documents.add(self.conn, {"title": "Rent receipt", "kind": "tax", "day": "2026-11-05",
                                      "amount": "28000", "filename": "../../etc/rent nov.PDF"}, b"%PDF-fake")
        self.assertEqual(d["filename"], "rent nov.PDF")                 # no path survives
        documents.add(self.conn, {"title": "Old bill", "day": "2026-02-01", "filename": "bill.jpg"}, b"jpg")
        now = documents.listing(self.conn, today=date(2026, 11, 14))
        self.assertEqual((now["fy"], now["years"], len(now["documents"])), ("2026-27", ["2026-27", "2025-26"], 1))
        self.assertEqual(now["totals"][0]["paise"], 2800000)
        self.assertEqual(len(documents.listing(self.conn, fy="2025-26", today=date(2026, 11, 14))["documents"]), 1)
        name, mime, content = documents.read_file(self.conn, d["id"])
        self.assertEqual((name, mime, content), ("rent nov.PDF", "application/pdf", b"%PDF-fake"))
        self.assertTrue(documents.delete(self.conn, d["id"]))
        self.assertIsNone(documents.read_file(self.conn, d["id"]))
        self.assertEqual(len(list(documents.folder().iterdir())), 1)    # its file went with it
        for name, content in (("run.sh", b"x"), ("page.html", b"x"), ("empty.pdf", b"")):
            with self.subTest(name=name), self.assertRaises(db.ValidationError):
                documents.add(self.conn, {"title": "X", "day": "2026-11-05", "filename": name}, content)

    def test_documents_are_filed_by_what_they_are(self):
        pdf = lambda text: demo._tiny_pdf(text)
        for name, content, kind in (
                ("AccountStatement_16122026_unlocked.pdf", b"%PDF-x", "statement"), ("WintWealth_Master_Report.xlsx", b"x", "investment"),
                ("NSDL_CAS_Nov.pdf", b"%PDF-x", "investment"), ("Payslip-Nov-2026.pdf", b"%PDF-x", "salary"), ("Form 16.pdf", b"%PDF-x", "salary"),
                ("LIC premium receipt.pdf", b"%PDF-x", "tax"), ("IMG_2041.jpg", b"x", "receipt"), ("scan.pdf", pdf("Tax invoice for a fan"), "receipt"),
                ("scan.pdf", pdf("Statement of account, paid to Zerodha"), "statement"), ("notes.pdf", pdf("Hello there"), "other")):
            with self.subTest(name=name, kind=kind):
                self.assertEqual(documents.guess(name, content), kind)
        d = documents.add(self.conn, {"filename": "Payslip-Nov_2026.pdf", "person_id": self.me}, b"%PDF-x")   # dropped: nothing typed
        self.assertEqual((d["kind"], d["title"], d["day"]), ("salary", "Payslip Nov 2026", db.today().isoformat()))
        entry = self.add(120, note="thali")
        documents.add(self.conn, {"transaction_id": entry["id"], "filename": "telegram-7.jpg"}, b"jpg")
        kept = documents.listing(self.conn, fy="all")["documents"]
        bill = next(x for x in kept if x["transaction_id"])
        self.assertEqual((bill["kind"], bill["amount_paise"], bill["own_paise"], bill["entry"], bill["missing"]), ("receipt", 12000, None, "thali", False))
        for f in documents.folder().iterdir():
            f.unlink()
        self.assertTrue(all(x["missing"] for x in documents.listing(self.conn, fy="all")["documents"]))

    def test_old_statements_are_sorted_once(self):
        wint = documents.add(self.conn, {"title": "Wint Wealth bond purchases", "kind": "statement", "filename": "w.xlsx"}, b"x")["id"]
        bank = documents.add(self.conn, {"title": "SBI November", "kind": "statement", "filename": "s.pdf"}, b"x")["id"]
        kind = lambda i: self.conn.execute("SELECT kind FROM documents WHERE id = ?", (i,)).fetchone()[0]
        with self.conn:
            self.conn.execute("DELETE FROM meta WHERE key = 'documents.sorted'")
        db.init()
        self.assertEqual((kind(wint), kind(bank)), ("investment", "statement"))
        with self.conn:
            self.conn.execute("UPDATE documents SET kind = 'statement' WHERE id = ?", (wint,))
        db.init()                                                        # changed back by hand: left alone
        self.assertEqual(kind(wint), "statement")

    def test_connection_secrets_are_write_only(self):
        connections.save(self.conn, "telegram", {"api_id": "12345", "api_hash": "s3cret"})
        tg = next(c for c in connections.status() if c["key"] == "telegram")
        self.assertTrue(tg["ready"])
        self.assertNotIn("s3cret", str(connections.status()))           # never sent back
        self.assertEqual(connections.get("telegram", "api_hash"), "s3cret")
        connections.save(self.conn, "telegram", {"api_id": "67890", "api_hash": ""})
        self.assertEqual(connections.get("telegram", "api_hash"), "s3cret")   # empty keeps the secret
        self.assertEqual(connections.get("telegram", "api_id"), "67890")
        self.assertEqual(os.stat(connections.path()).st_mode & 0o777, 0o600)
        self.assertNotIn("s3cret", "".join(str(tuple(r)) for t in ("meta", "people")
                                           for r in self.conn.execute(f"SELECT * FROM {t}")))
        self.assertIsNone(connections.save(self.conn, "nope", {}))
        self.assertTrue(connections.clear(self.conn, "telegram"))
        self.assertIsNone(connections.get("telegram", "api_hash"))

    # ---------- export and import ----------

    def _ma_with_things(self):
        """Ma with an account, entries (one moving money from mine), a fund topped up from it, a SIP,
        a bill and a goal; and an entry of mine she must never see."""
        ma = db.add_person(self.conn, {"name": "Ma"})["id"]
        hers = ledger.add_account(self.conn, {"name": "Ma bank", "kind": "bank", "person_id": ma, "opening": 5000})["id"]
        db.update_person(self.conn, ma, {"name": "Ma", "default_account_id": hers})
        mine = {c["name"]: c["id"] for c in ledger.categories(self.conn, who=ma)}
        ledger.create_transaction(self.conn, {"amount": 300, "day": "2026-11-04", "kind": "expense", "account_id": hers,
                                              "category_id": mine["Grocery"], "note": "her vegetables", "tags": ["market"]})
        ledger.create_transaction(self.conn, {"amount": 1000, "day": "2026-11-05", "kind": "transfer",
                                              "account_id": self.acc["Bank (UPI)"], "to_account_id": hers})
        self.add(222, note="my own secret")
        place = next(p["id"] for p in wealth.places(self.conn) if p["person_id"] == self.me)
        fund = wealth.add_holding(self.conn, {"place_id": place, "person_id": ma, "name": "Her fund", "asset_class": "emergency",
                                              "value": 2000, "day": "2026-11-01"})["id"]
        put = wealth.move(self.conn, {"holding_id": fund, "way": "in", "amount": 500, "day": "2026-11-20", "account_id": hers})
        sip = income.add_commitment(self.conn, {"person_id": ma, "name": "Her SIP", "amount": 700, "kind": "invest"})
        income.pay(self.conn, sip["id"], {"account_id": hers, "month": "2026-11", "day": "2026-11-10"}, today=date(2026, 11, 14))
        bill = documents.add(self.conn, {"filename": "veg.pdf", "transaction_id": put["transaction_id"]}, b"%PDF-1.4 bill")
        goals.add(self.conn, {"person_id": ma, "name": "Trip", "target": 9000})
        return ma, hers, fund, bill

    def test_export_one_person_then_delete_and_bring_back(self):
        import io, sqlite3, pyzipper
        from budgy import exports
        ma, hers, fund, bill = self._ma_with_things()
        balances = {a["name"]: a["balance_paise"] for a in ledger.accounts(self.conn)}
        with self.assertRaisesRegex(db.ValidationError, "pet's name"):
            exports.export(self.conn, {"who": ma, "password": "short"})
        name, raw = exports.export(self.conn, {"who": ma, "password": "Bholu14Feb2019"}, now=datetime(2026, 12, 23, 9, 0))
        self.assertTrue(name.endswith("-ma-2026-12-23.zip"))
        z = pyzipper.AESZipFile(io.BytesIO(raw))
        z.setpassword(b"Bholu14Feb2019")
        self.assertIn("Ma", z.read("README.txt").decode())
        self.assertEqual(json.loads(z.read("manifest.json"))["scope"], "person")
        self.assertEqual(len([n for n in z.namelist() if n.startswith("documents/")]), 1)
        self.assertNotIn(b"my own secret", z.read("budgy.db"))          # nobody else's things, not even in free pages

        # Removed with her things: my balance stays where it was (the move from mine is folded in).
        db.remove_person(self.conn, ma, {"things": "delete"})
        self.assertEqual([p["id"] for p in db.people(self.conn)], [self.me])
        self.assertEqual(ledger.accounts(self.conn)[0]["balance_paise"], balances["Bank (UPI)"])
        for table in ("holdings", "commitments", "goals", "documents"):
            self.assertEqual(self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0, table)
        self.assertEqual(list(documents.folder().iterdir()), [])
        self.assertNotIn("market", ledger.tags(self.conn))

        # Brought back from the file, as a new person with everything of hers.
        with self.assertRaisesRegex(db.ValidationError, "password"):
            exports.peek(self.conn, {"raw": raw, "password": "Bholu14Feb2018"})
        seen = exports.peek(self.conn, {"raw": raw, "password": "Bholu14Feb2019"})
        self.assertEqual((seen["scope"], [p["name"] for p in seen["people"]], seen["people"][0]["taken"]), ("person", ["Ma"], False))
        got = exports.bring_in(self.conn, {"raw": raw, "password": "Bholu14Feb2019"})
        self.assertEqual((got["name"], got["accounts"], got["entries"], got["holdings"], got["documents"]), ("Ma", 1, 3, 1, 1))   # the move from mine is in her starting balance
        back = {a["name"]: a for a in ledger.accounts(self.conn)}
        self.assertEqual(back["Ma bank"]["balance_paise"], balances["Ma bank"])
        self.assertEqual(db.people(self.conn)[1]["default_account_id"], back["Ma bank"]["id"])
        new_fund = self.conn.execute("SELECT id FROM holdings").fetchone()[0]
        ref = self.conn.execute("SELECT id, source_ref FROM transactions WHERE source = 'holding'").fetchone()
        self.assertEqual(ref["source_ref"], f"holding:{new_fund}:{ref['id']}")    # points at the new ids
        self.assertEqual(self.conn.execute("SELECT MAX(value_paise) FROM snapshots").fetchone()[0], 250000)
        doc = self.conn.execute("SELECT stored, transaction_id FROM documents").fetchone()
        self.assertEqual((documents.folder() / doc["stored"]).read_bytes(), b"%PDF-1.4 bill")
        self.assertEqual(doc["transaction_id"], ref["id"])
        self.assertIn("market", ledger.tags(self.conn))
        self.assertEqual(income.payments(self.conn, "2026-11") and len(income.payments(self.conn, "2026-11")), 1)
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

        # Twice: the name is taken, then under another one; the account name gets hers too.
        with self.assertRaisesRegex(db.ValidationError, "already here"):
            exports.bring_in(self.conn, {"raw": raw, "password": "Bholu14Feb2019"})
        exports.bring_in(self.conn, {"raw": raw, "password": "Bholu14Feb2019", "name": "Mou"})
        self.assertIn("Ma bank (Mou)", {a["name"] for a in ledger.accounts(self.conn)})

    def test_export_everyone_and_import_from_it(self):
        from budgy import exports
        ma, *_ = self._ma_with_things()
        name, raw = exports.export(self.conn, {"who": "", "password": "Bholu14Feb2019"}, now=datetime(2026, 12, 23))
        self.assertIn("-everyone-", name)
        seen = exports.peek(self.conn, {"raw": raw, "password": "Bholu14Feb2019"})
        self.assertEqual((seen["scope"], [p["taken"] for p in seen["people"]]), ("household", [True, True]))
        # One person out of a household file: only hers comes, under a new name.
        exports.bring_in(self.conn, {"raw": raw, "password": "Bholu14Feb2019", "person": ma, "name": "Ma again"})
        again = next(p["id"] for p in db.people(self.conn) if p["name"] == "Ma again")
        notes = [t["note"] for t in self.conn.execute(
            "SELECT note FROM transactions WHERE account_id IN (SELECT id FROM accounts WHERE person_id = ?)", (again,))]
        self.assertIn("her vegetables", notes)
        self.assertNotIn("my own secret", notes)
        # Or everything replaced by it, as a restore.
        kept = exports.replace(self.conn, {"raw": raw, "password": "Bholu14Feb2019"})["kept"]
        db.sibling_path(kept.removeprefix(db.db_path().stem)).unlink()
        self.assertEqual([p["name"] for p in db.people(self.conn)], ["Me", "Ma"])
        person_file = exports.export(self.conn, {"who": ma, "password": "Bholu14Feb2019"})[1]
        with self.assertRaisesRegex(db.ValidationError, "one person"):
            exports.replace(self.conn, {"raw": person_file, "password": "Bholu14Feb2019"})

    def test_every_table_is_copied_or_known(self):
        from budgy import exports
        tables = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        self.assertEqual(tables - set(exports.TABLES) - set(exports.NOT_COPIED), set())

    # ---------- backup ----------

    def _zip_names(self, raw):
        import io, zipfile
        return set(zipfile.ZipFile(io.BytesIO(raw)).namelist())

    def test_backup_round_trip(self):
        from budgy import backup
        self.add(150, note="before backup")
        documents.add(self.conn, {"title": "Rent receipt", "day": "2026-11-05", "filename": "rent.pdf"}, b"%PDF-1.4 rent")
        voice.folder().mkdir(parents=True, exist_ok=True)
        (voice.folder() / "9.ogg").write_bytes(b"OggS voice")
        connections.save(self.conn, "telegram", {"api_id": "12345", "api_hash": "s3cret"})
        self.assertIsNone(backup.last(self.conn))
        backup._note(self.conn, datetime(2026, 12, 2, 10, 30))
        raw = backup._zip(self.conn, datetime(2026, 12, 2, 10, 30), "mango lassi 42")
        names = self._zip_names(raw)
        self.assertTrue({"budgy.db", "manifest.json", "README.txt", "voice/9.ogg"} <= names)
        self.assertEqual(sum(n.startswith("documents/") for n in names), 1)
        self.assertNotIn(b"s3cret", raw)                                      # keys never leave
        self.assertEqual(backup.last(self.conn), "2026-12-02")
        # Locked: the README opens as it is, nothing else does without the password.
        import io, zipfile
        z = zipfile.ZipFile(io.BytesIO(raw))
        self.assertIn(b"7z x", z.read("README.txt"))
        self.assertTrue(all(i.flag_bits & 1 for i in z.infolist() if i.filename != "README.txt"))
        with self.assertRaisesRegex(db.ValidationError, "locked"):
            backup.restore(self.conn, raw)
        with self.assertRaisesRegex(db.ValidationError, "does not open"):
            backup.restore(self.conn, raw, "mango lassi 43")

        # Things change after the backup; restoring brings back exactly what it held.
        self.add(999, note="after backup")
        documents.add(self.conn, {"title": "Later", "day": "2026-11-20", "filename": "later.pdf"}, b"%PDF-1.4 later")
        (voice.folder() / "10.ogg").write_bytes(b"OggS newer")
        result = backup.restore(self.conn, raw, "mango lassi 42", now=datetime(2026, 12, 3, 9, 0))
        notes = [r["note"] for r in self.conn.execute("SELECT note FROM transactions")]
        self.assertIn("before backup", notes)
        self.assertNotIn("after backup", notes)
        self.assertEqual(sorted(f.name for f in voice.folder().iterdir()), ["9.ogg"])
        self.assertEqual(len(list(documents.folder().iterdir())), 1)
        rent = self.conn.execute("SELECT id FROM documents WHERE title = 'Rent receipt'").fetchone()["id"]
        self.assertEqual(documents.read_file(self.conn, rent)[2], b"%PDF-1.4 rent")
        self.assertEqual(result["made"], "2026-12-02")
        # What was here before the restore is kept beside the database, the later entry in it.
        kept = db.sibling_path(".before-restore-2026-12-03-090000.zip")
        self.assertEqual(result["kept"], kept.name)
        self.assertIn("documents/", "".join(self._zip_names(kept.read_bytes())))
        self.assertEqual(connections.get("telegram", "api_hash"), "s3cret")  # keys stay as they were
        kept.unlink()
        shutil.rmtree(voice.folder(), ignore_errors=True)

    def test_automatic_backups(self):
        from budgy import backup
        os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp()                    # never the real home
        target = tempfile.mkdtemp()
        self.assertEqual(backup.auto_status()["path"], str(backup.default_folder()))
        for bad in ({"folder": "relative/path"}, {"folder": "/no/such/folder"}, {"every_days": 0}, {"keep": "many"}):
            with self.assertRaises(db.ValidationError):
                backup.set_auto(self.conn, bad)
        s = backup.set_auto(self.conn, {"folder": target, "every_days": 7, "keep": 2})
        self.assertEqual((s["path"], s["on"], s["key_made"], s["due"]), (target, True, False, True))
        self.add(150, note="in the backup")
        first = backup.run(self.conn, now=datetime(2026, 12, 1, 9, 0))
        self.assertEqual(first["last_file"], f"{db.db_path().stem}-auto-2026-12-01-090000.zip")
        self.assertEqual(backup.last(self.conn), "2026-12-01")
        self.assertIsNone(backup.run(self.conn, now=datetime(2026, 12, 5)))           # not due yet
        backup.run(self.conn, now=datetime(2026, 12, 8, 9, 0))
        backup.run(self.conn, force=True, now=datetime(2026, 12, 8, 10, 0))
        names = [f["name"] for f in backup.auto_status()["files"]]
        self.assertEqual(len(names), 2)                                       # the oldest went
        self.assertNotIn(first["last_file"], names)
        # The key: never in the status, made once, and it opens the zips (here even without typing it).
        key = backup.show_key()["key"]
        self.assertEqual(backup.show_key()["key"], key)
        self.assertNotIn(key, json.dumps(backup.auto_status()))
        with open(os.path.join(target, names[0]), "rb") as f:
            raw = f.read()
        with self.assertRaisesRegex(db.ValidationError, "password does not open"):
            backup.restore(self.conn, raw, "wrong password")
        self.add(99, note="after the backup")
        backup.restore(self.conn, raw)
        self.assertEqual([t["note"] for t in ledger.entries_between(self.conn, "2026-11-01", "2026-11-30")], ["in the backup"])
        backup.restore(self.conn, raw, key)
        # Restoring from the folder: only a backup listed there, by its name.
        self.assertEqual(backup.auto_status()["files"][0]["made"], "2026-12-08T10:00:00")
        self.add(77, note="after the folder backup")
        backup.restore_auto(self.conn, {"name": names[0]})
        self.assertNotIn("after the folder backup", [t["note"] for t in ledger.entries_between(self.conn, "2026-11-01", "2026-11-30")])
        for bad in ({}, {"name": "../budgy.db"}, {"name": first["last_file"]}):
            with self.assertRaisesRegex(db.ValidationError, "no longer in the folder"):
                backup.restore_auto(self.conn, bad)
        # A folder that went away (a share not mounted) is said, and tried again later.
        backup.set_auto(self.conn, {"folder": target})
        shutil.rmtree(target)
        self.assertIn("not there", backup.run(self.conn, now=datetime(2026, 12, 20))["failed"])
        self.assertIn("not there", backup.auto_status()["error"])
        with self.assertRaises(db.ValidationError):
            backup.run(self.conn, force=True)
        backup.set_auto(self.conn, {"on": False, "key_saved": True})
        self.assertIsNone(backup.run(self.conn, now=datetime(2027, 1, 20)))
        self.assertTrue(backup.auto_status()["key_saved"])
        for kept in db.db_path().parent.glob("*.before-restore-*"):
            kept.unlink()
        del os.environ["XDG_DATA_HOME"]

    def test_restore_refuses_what_is_not_a_backup(self):
        import io, zipfile
        from budgy import backup
        good = backup._zip(self.conn, datetime(2026, 12, 2))          # unlocked, to build broken ones from

        def zipped(files):
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as z:
                for n, content in files.items():
                    z.writestr(n, content)
            return out.getvalue()

        good_files = {n: zipfile.ZipFile(io.BytesIO(good)).read(n) for n in ("budgy.db", "manifest.json")}
        bad = {
            "not a zip": b"hello",
            "no manifest": zipped({"budgy.db": good_files["budgy.db"]}),
            "not a database": zipped({**good_files, "budgy.db": b"nonsense" * 100}),
            "an odd path": zipped({**good_files, "documents/../../evil.sh": b"x"}),
            "newer format": zipped({**good_files, "manifest.json": json.dumps({"app": "Budgy", "format": 99})}),
        }
        self.add(150, note="still here")
        for what, raw in bad.items():
            with self.subTest(what), self.assertRaises(db.ValidationError):
                backup.restore(self.conn, raw)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions WHERE note = 'still here'").fetchone()[0], 1)
        self.assertFalse(list(db.db_path().parent.glob("*.before-restore-*")))   # refused before anything was touched

    # ---------- usual day and the Charts entries ----------

    def test_usual_day_fills_separate_entries(self):
        items = {u["label"]: u for u in usual.listing(self.conn)}
        self.assertEqual(set(items), {"Commute to office", "Lunch", "Tiffin", "Commute back", "Dinner"})
        saturday = {u["label"]: u["applies"] for u in usual.listing(self.conn, day="2026-11-07")}
        self.assertEqual(len(saturday), 5)                              # every item is offered on any day
        self.assertEqual([k for k, v in saturday.items() if v], ["Dinner"])   # but only fitting ones pre-fill
        result = usual.fill(self.conn, {"day": "2026-11-10", "items": [
            {"id": items["Commute to office"]["id"], "amount": 15},     # unchanged: an estimate
            {"id": items["Lunch"]["id"], "amount": "180"},              # edited for that day
            {"id": items["Tiffin"]["id"], "amount": ""},                # cleared: skipped
            {"id": items["Commute back"]["id"], "amount": 15},
            {"id": 999, "amount": 50},                                  # unknown: ignored
        ]})
        self.assertEqual((result["saved"], result["total_paise"]), (3, 21000))
        s = ledger.month_summary(self.conn, 2026, 11, today=date(2026, 11, 14))
        self.assertEqual(len(s["transactions"]), 3)                     # one entry each, not one lump
        cats = {c["name"]: (c["paise"], c["count"]) for c in s["by_category"]}
        self.assertEqual(cats, {"Lunch": (18000, 1), "Commute": (3000, 2)})
        sources = {r["note"]: r["source"] for r in self.conn.execute("SELECT note, source FROM transactions")}
        self.assertEqual(sources["Lunch"], "manual")
        self.assertEqual(sources["Commute to office"], "estimate")
        for bad in ({"day": "2999-01-01", "items": [{"id": items["Lunch"]["id"], "amount": 5}]},
                    {"day": "2026-11-10", "items": []},
                    {"day": "2026-11-10", "items": [{"id": items["Lunch"]["id"], "amount": -5}]}):
            with self.subTest(bad=bad), self.assertRaises(db.ValidationError):
                usual.fill(self.conn, bad)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0], 3)
        for u in usual.listing(self.conn):
            usual.delete(self.conn, u["id"])
        self.conn.close()
        db.init()                                                       # the starter list is offered only once
        self.conn = db.connect()
        self.assertEqual(usual.listing(self.conn), [])

    def test_entries_between_for_charts(self):
        self.add(100, "Commute", "2026-09-30")                          # before the range
        self.add(250, "Commute", "2026-10-03", tags="office")
        self.add(40, "Lunch", "2026-11-03")
        self.add(5, "Lunch", "2026-11-04", status="pending")            # not confirmed: left out
        rows = ledger.entries_between(self.conn, "2026-10-01", "2026-11-30")
        self.assertEqual([(r["day"], r["amount_paise"]) for r in rows], [("2026-10-03", 25000), ("2026-11-03", 4000)])
        self.assertEqual(rows[0]["tags"], ["office"])
        other = db.add_person(self.conn, {"name": "Other"})["id"]
        self.assertEqual(ledger.entries_between(self.conn, "2026-10-01", "2026-11-30", who=other), [])
        for start, end in (("2026-11-30", "2026-10-01"), ("", "2026-10-01"), ("2026-13-01", "2026-12-01")):
            with self.subTest(start=start, end=end), self.assertRaises(db.ValidationError):
                ledger.entries_between(self.conn, start, end)

    # ---------- goals, health, growing as planned ----------

    def test_goals_progress_and_plan(self):
        today = date(2026, 11, 14)
        self.salary(100000, "2026-01")
        phone = goals.add(self.conn, {"person_id": self.me, "name": "Phone", "target": 60000,
                                      "by": "2027-02", "monthly": 10000})["id"]
        goals.add(self.conn, {"person_id": self.me, "name": "Someday", "target": 5000})
        goals.move(self.conn, {"goal_id": phone, "amount": 12000, "day": "2026-10-05"})
        goals.move(self.conn, {"goal_id": phone, "amount": 12000, "day": "2026-11-05"})
        goals.move(self.conn, {"goal_id": phone, "amount": 4000, "direction": "out", "day": "2026-11-09"})
        g = {x["name"]: x for x in goals.listing(self.conn, today=today)}
        self.assertEqual((g["Phone"]["saved_paise"], g["Phone"]["left_paise"]), (2000000, 4000000))
        self.assertEqual(g["Phone"]["months_left"], 4)                   # Nov, Dec, Jan, Feb
        self.assertEqual((g["Phone"]["needed_monthly_paise"], g["Phone"]["on_track"]), (1000000, True))
        self.assertIsNone(g["Someday"]["needed_monthly_paise"])          # no date, no pace to judge
        p = income.plan(self.conn, 2026, 11, today=today)
        self.assertEqual((p["goals_paise"], p["free_paise"]), (1000000, 9000000))   # set-aside comes off free
        with self.assertRaises(db.ValidationError):                      # cannot take out more than is there
            goals.move(self.conn, {"goal_id": phone, "amount": 99999, "direction": "out"})
        goals.move(self.conn, {"goal_id": phone, "amount": 40000, "day": "2026-11-12"})
        done = goals.listing(self.conn, today=today)[0]
        self.assertTrue(done["done"])
        self.assertEqual(income.plan(self.conn, 2026, 11, today=today)["goals_paise"], 0)   # reached: stops counting
        self.assertTrue(goals.delete(self.conn, phone))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM goal_moves").fetchone()[0], 0)

    def test_wealth_counts_spend(self):
        today = date(2026, 11, 14)
        card = ledger.add_account(self.conn, {"name": "Credit card", "kind": "card", "person_id": self.me})["id"]
        ledger.create_transaction(self.conn, {"amount": 50000, "day": "2026-10-01", "kind": "income",
                                              "account_id": self.acc["Bank (UPI)"], "category_id": self.cat["Salary"]})
        self.add(2000, "Shopping", "2026-11-03", account_id=card)              # a swipe: owed on the card
        lent = self.add(1500, "Other", "2026-11-04", kind="lent", person="Ravi", category_id=None)
        self.add(4000, "Other", "2026-11-05", kind="borrowed", person="Asha", category_id=None)
        self.add(1000, "Other", "2026-11-06", kind="returned", person="Asha", category_id=None)
        self.holding("Fund", "mf", 10000)
        w = wealth.summary(self.conn, today=today)
        spend = {h["name"]: h for p in w["places"] if p["name"] == "Spend" for h in p["holdings"]}
        self.assertEqual({k: (h["asset_class"], h["value_paise"]) for k, h in spend.items()}, {
            "Bank (UPI)": ("cash", 5150000),            # 50,000 in, 1,500 lent, 4,000 borrowed, 1,000 paid back
            "Credit card": ("card", 200000),
            "Lent to Ravi": ("cash", 150000),
            "Borrowed from Asha": ("personal", 300000)})
        self.assertEqual((w["assets_paise"], w["owed_paise"]), (5150000 + 150000 + 1000000, 200000 + 300000))
        self.assertEqual(w["net_paise"], 5000000 - 200000 + 1000000)           # what came in, less the swipe, plus the fund
        october = next(t for t in w["timeline"] if t["day"] == "2026-10-31")
        self.assertEqual((october["assets_paise"], october["owed_paise"]), (5000000, 0))   # only the salary by then
        self.assertNotIn("2026-09-30", [t["day"] for t in w["timeline"]])    # nothing before Budgy was used
        other = db.add_person(self.conn, {"name": "Other"})["id"]
        self.assertEqual(wealth.summary(self.conn, who=other, today=today)["net_paise"], 0)
        # Cash with only a starting balance counts today, and back in months a holding already values.
        ledger.set_balance(self.conn, self.acc["Cash"], {"actual": 700, "reason": "opening"}, today=today)
        self.holding("Old fund", "mf", 100, "2026-09-01")
        w = wealth.summary(self.conn, today=today)
        self.assertEqual(w["assets_paise"], 5150000 + 150000 + 1000000 + 70000 + 10000)
        self.assertEqual(next(t for t in w["timeline"] if t["day"] == "2026-09-30")["assets_paise"], 10000 + 70000)
        del lent

    def test_loan_paid_off_by_its_emi(self):
        bank = {p["name"]: p["id"] for p in wealth.places(self.conn)}.get("Zerodha Kite")
        emi = income.add_commitment(self.conn, {"person_id": self.me, "name": "Car loan EMI", "amount": 10000,
                                                "kind": "need", "day_of_month": 7})["id"]
        loan = wealth.add_holding(self.conn, {"place_id": bank, "person_id": self.me, "name": "Car loan", "asset_class": "loan",
                                              "value": 120000, "day": "2026-10-01", "rate": 12, "commitment_id": emi})["id"]
        h = next(h for p in wealth.summary(self.conn, today=date(2026, 11, 14))["places"] for h in p["holdings"] if h["id"] == loan)
        self.assertEqual((h["interest_paise"], h["emi"]["amount_paise"]), (120000, 1000000))   # 1% a month of 1,20,000
        self.assertEqual((h["emi"]["months_left"], h["emi"]["clear_by"]), (13, "2027-12"))
        c = next(c for c in income.plan(self.conn, 2026, 11, today=date(2026, 11, 14))["commitments"] if c["id"] == emi)
        self.assertEqual((c["loan"]["name"], c["loan"]["owed_paise"], c["loan"]["clear_by"]), ("Car loan", 12000000, "2027-12"))
        paid = income.pay(self.conn, emi, {"day": "2026-11-07", "account_id": self.acc["Bank (UPI)"]})
        value = lambda: self.conn.execute("SELECT value_paise FROM snapshots WHERE holding_id = ? ORDER BY day DESC LIMIT 1",
                                          (loan,)).fetchone()[0]
        self.assertEqual(value(), 12000000 - (1000000 - 120000))             # the EMI less the month's interest
        income.unpay(self.conn, emi, {"month": "2026-11"})
        self.assertEqual(value(), 12000000)                                  # un-paying takes it back
        paid = income.pay(self.conn, emi, {"day": "2026-11-07", "account_id": self.acc["Bank (UPI)"]})
        ledger.delete_transaction(self.conn, paid["transaction_id"])          # so does deleting the entry
        self.assertEqual(value(), 12000000)
        wealth.add_snapshot(self.conn, {"holding_id": loan, "day": "2026-11-10", "value": 100000})
        self.assertIsNone(income.pay(self.conn, emi, {"day": "2026-11-07"})["snapshot_id"])   # a newer typed value wins
        with self.assertRaises(db.ValidationError):                          # one loan per EMI
            wealth.add_holding(self.conn, {"place_id": bank, "person_id": self.me, "name": "Other loan", "asset_class": "loan",
                                           "value": 5000, "day": "2026-10-01", "commitment_id": emi})
        stocks = wealth.add_holding(self.conn, {"place_id": bank, "person_id": self.me, "name": "Stocks", "asset_class": "stocks",
                                                "value": 5000, "day": "2026-10-01", "rate": 9, "commitment_id": emi})
        self.assertIsNone(self.conn.execute("SELECT commitment_id FROM holdings WHERE id = ?", (stocks["id"],)).fetchone()[0])
        income.delete_commitment(self.conn, emi)
        self.assertIsNone(self.conn.execute("SELECT commitment_id FROM holdings WHERE id = ?", (loan,)).fetchone()[0])
        with self.assertRaises(db.ValidationError) as caught:
            wealth.delete_class(self.conn, "personal", {})
        self.assertIn("rename", str(caught.exception))

    def test_commitment_every_few_days(self):
        self.salary(100000, "2026-01")
        jio = income.add_commitment(self.conn, {"person_id": self.me, "name": "Jio", "amount": 349, "kind": "need",
                                                "repeat": "days", "every_days": 28, "due_from": "2026-11-02"})["id"]
        plan = lambda today: next(c for c in income.plan(self.conn, today.year, today.month, today=today)["commitments"]
                                  if c["id"] == jio)
        c = plan(date(2026, 11, 1))
        self.assertEqual((c["next_day"], c["in_days"], c["month_paise"], c["paid"]), ("2026-11-02", 1, 69800, None))   # 2nd and 30th
        self.assertEqual(income.plan(self.conn, 2026, 11, today=date(2026, 11, 1))["needs_paise"], 69800)
        # Paid early: the next is counted from the due date; paid late, from the day it was paid.
        paid = income.pay(self.conn, jio, {"day": "2026-11-01", "account_id": self.acc["Bank (UPI)"]}, today=date(2026, 11, 1))
        self.assertEqual(paid["month"], "2026-11-02")
        c = plan(date(2026, 11, 3))
        self.assertEqual((c["next_day"], c["paid"]["day"]), ("2026-11-30", "2026-11-01"))
        self.assertIsNone(plan(date(2026, 11, 28))["paid"])                  # the next is within reminder reach: Pay again
        income.pay(self.conn, jio, {"day": "2026-12-03"}, today=date(2026, 12, 3))
        self.assertEqual(plan(date(2026, 12, 4))["next_day"], "2026-12-31")
        income.unpay(self.conn, jio, {"month": "2026-12"})                   # the latest payment, whatever the month
        self.assertEqual(plan(date(2026, 12, 4))["next_day"], "2026-11-30")
        self.assertEqual(plan(date(2027, 1, 10))["next_day"], "2026-12-28")  # left unpaid, it rolls on, at most a period overdue
        ledger.delete_transaction(self.conn, paid["transaction_id"])         # deleting the entry un-pays it too
        self.assertEqual(plan(date(2026, 11, 1))["next_day"], "2026-11-02")
        # Reminders: shown remind_ahead (3) days before, until paid; off when remind is off.
        rem = lambda today: [r for r in reminders.listing(self.conn, today=today) if r.get("commitment_id") == jio]
        self.assertEqual([(r["due"], r["days_to"]) for r in rem(date(2026, 10, 28))], [(False, 5)])
        self.assertEqual([(r["due"], r["title"], r["month"]) for r in rem(date(2026, 10, 30))], [(True, "Pay Jio", None)])
        income.pay(self.conn, jio, {"day": "2026-10-30"}, today=date(2026, 10, 30))
        self.assertEqual([(r["due"], r["next_day"]) for r in rem(date(2026, 10, 31))], [(False, "2026-11-30")])
        income.update_commitment(self.conn, jio, {"person_id": self.me, "name": "Jio", "amount": 349, "kind": "need",
                                                  "repeat": "days", "every_days": 28, "due_from": "2026-11-30", "remind": "0"})
        self.assertEqual(rem(date(2026, 11, 29)), [])
        for bad in ({"every_days": 3}, {"every_days": "x"}, {"due_from": ""}):
            with self.subTest(bad=bad), self.assertRaises(db.ValidationError):
                income.add_commitment(self.conn, {"person_id": self.me, "name": "X", "amount": 1, "repeat": "days",
                                                  "every_days": 28, "due_from": "2026-11-02", **bad})

    def test_monthly_commitment_reminder(self):
        rent = income.add_commitment(self.conn, {"person_id": self.me, "name": "Rent", "amount": 20000, "day_of_month": 1})["id"]
        income.add_commitment(self.conn, {"person_id": self.me, "name": "Gym", "amount": 900})   # no day: nothing to remind on
        rem = lambda today: [(r["title"], r["due"], r["month"], r["due_day"])
                             for r in reminders.listing(self.conn, today=today) if r.get("commitment_id")]
        self.assertEqual(rem(date(2026, 11, 3)), [("Pay Rent", True, "2026-11", "2026-11-01")])   # overdue
        income.pay(self.conn, rent, {"day": "2026-11-03", "month": "2026-11"})
        self.assertEqual(rem(date(2026, 11, 10)), [("Pay Rent", False, "2026-12", "2026-12-01")])
        self.assertEqual(rem(date(2026, 11, 28)), [("Pay Rent", True, "2026-12", "2026-12-01")])   # next month's, early
        income.pay(self.conn, rent, {"day": "2026-11-29", "month": "2026-12"})
        self.assertEqual(rem(date(2026, 11, 30)), [])
        # An EMI paying off a loan stays on a day of the month.
        bank = {p["name"]: p["id"] for p in wealth.places(self.conn)}.get("Zerodha Kite")
        wealth.add_holding(self.conn, {"place_id": bank, "person_id": self.me, "name": "Loan", "asset_class": "loan",
                                       "value": 1000, "day": "2026-10-01", "commitment_id": rent})
        with self.assertRaises(db.ValidationError):
            income.update_commitment(self.conn, rent, {"person_id": self.me, "name": "Rent", "amount": 20000,
                                                       "repeat": "days", "every_days": 30, "due_from": "2026-12-01"})

    def test_health_ratios(self):
        today = date(2026, 11, 14)
        self.salary(100000, "2026-01")
        income.add_commitment(self.conn, {"person_id": self.me, "name": "Rent", "amount": 20000, "kind": "need"})
        sip = income.add_commitment(self.conn, {"person_id": self.me, "name": "SIP", "amount": 10000, "kind": "invest"})["id"]
        phone = goals.add(self.conn, {"person_id": self.me, "name": "Phone", "target": 40000, "by": "2027-02"})["id"]
        goals.add(self.conn, {"person_id": self.me, "name": "Someday", "target": 50000})
        goals.move(self.conn, {"goal_id": phone, "amount": 6000, "day": "2026-11-03"})
        g = health.summary(self.conn, today=today)["goal_saving"]
        # Phone: 34,000 left over Nov..Feb = 8,500; Someday: 5% of 1,00,000 is 5,000, so 3,000.
        self.assertEqual((g["needed_paise"], g["put_in_paise"], g["goals"]), (1150000, 600000, 2))
        self.assertEqual((g["needed_rate"], g["put_in_rate"]), (0.115, 0.06))

        # No full month logged yet: the usual day stands in for everyday spending.
        living = health.summary(self.conn, today=today)["living"]
        self.assertEqual((living["months"], living["estimated"], living["needs_paise"]), (0, True, 2000000))
        self.assertEqual(living["everyday_paise"], living["usual_paise"])
        self.assertGreater(living["usual_paise"], 600000)                    # 170 a weekday, 100 a day

        for month in ("2026-09", "2026-10"):
            ledger.create_transaction(self.conn, {"amount": 100000, "day": f"{month}-01", "kind": "income",
                                                  "account_id": self.acc["Bank (UPI)"], "category_id": self.cat["Salary"]})
            self.add(20000, "Fixed costs", f"{month}-05")                      # rent: counted from the commitment
            self.add(9000, "Grocery", f"{month}-10")
        self.add(3000, "Other", "2026-10-20", note="three months of phone")   # lumpy bills average out
        income.pay(self.conn, sip, {"day": "2026-10-10", "account_id": self.acc["Bank (UPI)"]})   # saving, not spending
        living = health.summary(self.conn, today=today)["living"]
        self.assertEqual((living["months"], living["average_paise"]), (2, 1050000))
        self.assertEqual(living["everyday_paise"], max(1050000, living["usual_paise"]))
        spent = health.summary(self.conn, today=today)["spent"]
        self.assertEqual((spent["months"], spent["spent_paise"], spent["income_paise"]), (["2026-09", "2026-10"], 6100000, 20000000))
        self.assertEqual(spent["rate"], 0.305)
        self.add(500, "Lunch", "2026-08-12")                                 # a month with no salary logged: the plan's
        self.assertEqual(health.summary(self.conn, today=today)["spent"]["income_paise"], 30000000)

    def test_wealth_against_the_plan(self):
        today = date(2026, 11, 14)
        self.salary(100000, "2026-01")
        income.add_commitment(self.conn, {"person_id": self.me, "name": "SIP", "amount": 10000, "kind": "invest"})
        income.add_commitment(self.conn, {"person_id": self.me, "name": "Rent", "amount": 20000, "kind": "need",
                                          "day_of_month": 5})
        h = self.holding("Fund", "mf", 100000, "2026-08-31")
        wealth.add_snapshot(self.conn, {"holding_id": h, "day": "2026-10-31", "value": 150000})
        health.set_prefs(self.conn, {"growth_pct": 0})
        s = health.summary(self.conn, today=today)
        by_day = {pt["day"]: pt for pt in s["points"]}
        self.assertEqual(by_day["2026-08-31"]["plan_paise"], 10000000)   # the plan starts where you were
        self.assertAlmostEqual(by_day["2026-10-31"]["plan_paise"], 12000000, delta=20000)   # two months of 10,000
        self.assertIsNone(s["points"][-1]["net_paise"])                  # the plan runs on past today
        self.assertEqual(len([pt for pt in s["points"] if pt["net_paise"] is None]), 6)
        self.assertGreater(s["vs_plan_paise"], 2000000)                  # 1,50,000 against about 1,24,600
        rent = next(c for c in income.plan(self.conn, 2026, 11, today=today)["commitments"] if c["name"] == "Rent")
        self.assertEqual((rent["next_day"], rent["in_days"]), ("2026-11-05", -9))   # not marked paid: overdue

    def test_plan_starts_with_the_year_or_once_everything_is_counted(self):
        today = date(2026, 11, 22)
        health.set_prefs(self.conn, {"growth_pct": 0})
        self.holding("Bonds", "bonds", 20000, "2025-06-01")
        s = health.summary(self.conn, today=today)
        self.assertEqual(s["points"][0]["day"], "2025-06-30")             # all of history, not just a year
        self.assertEqual(s["started"], "2026-03-31")                      # the financial year's start
        self.assertIsNone(next(pt for pt in s["points"] if pt["day"] == "2026-02-28")["plan_paise"])
        self.assertEqual(s["vs_plan_paise"], 0)
        self.assertFalse(any(pt["partial"] for pt in s["points"]))
        # Stocks first counted in November: money newly seen, not growth. The plan waits for it.
        self.holding("Stocks", "stocks", 100000, "2026-11-15")
        s = health.summary(self.conn, today=today)
        self.assertEqual((s["started"], s["complete_from"]), ("2026-11-22", "2026-11-15"))
        self.assertIsNone(s["vs_plan_paise"])                             # nothing to compare with yet
        by_day = {pt["day"]: pt for pt in s["points"]}
        self.assertTrue(by_day["2026-10-31"]["partial"])
        self.assertFalse(by_day["2026-11-22"]["partial"])
        self.assertEqual(by_day["2026-11-22"]["plan_paise"], 12000000)
        self.assertEqual(health.summary(self.conn, today=date(2026, 12, 5))["started"], "2026-11-30")
        self.assertEqual(health.summary(self.conn, today=date(2027, 4, 10))["started"], "2027-03-31")
        self.assertEqual(health.plan_start(date(2027, 2, 1)), date(2026, 3, 31))

    def test_preferences(self):
        self.assertEqual(health.prefs(self.conn), {"growth_pct": 8.0, "stale_days": 45, "remind_ahead": 3, "emergency_months": 6,
                                                   "voice_keep_days": 30, "history_keep_days": 365, "start_who": ""})
        health.set_prefs(self.conn, {"growth_pct": "10.5", "stale_days": 30, "emergency_months": "9", "start_who": str(self.me)})
        self.assertEqual(health.prefs(self.conn), {"growth_pct": 10.5, "stale_days": 30, "remind_ahead": 3, "emergency_months": 9,
                                                   "voice_keep_days": 30, "history_keep_days": 365, "start_who": str(self.me)})
        h = self.holding("Fund", "mf", 1000, "2026-10-10")
        self.assertTrue(wealth.summary(self.conn, today=date(2026, 11, 14))["places"][0]["holdings"][0]["stale"])
        for bad in ({"growth_pct": 90}, {"stale_days": 1}, {"emergency_months": 0}, {"growth_pct": "lots"}, {"start_who": "99"}):
            with self.subTest(bad=bad), self.assertRaises(db.ValidationError):
                health.set_prefs(self.conn, bad)
        del h

    def test_fill_day_with_an_extra_line(self):
        items = usual.listing(self.conn)
        result = usual.fill(self.conn, {"day": "2026-11-08", "items": [{"id": items[0]["id"], "amount": ""}],
                                        "extras": [{"amount": 250, "category_id": self.cat["Shopping"],
                                                    "account_id": self.acc["Cash"], "note": "Umbrella", "tags": "rain,  Monsoon  trip ,"}]})
        self.assertEqual((result["saved"], result["total_paise"]), (1, 25000))
        self.assertEqual(sorted(ledger.entries_between(self.conn, "2026-11-08", "2026-11-08")[0]["tags"]), ["monsoon trip", "rain"])
        with self.assertRaises(db.ValidationError):                      # a bad extra saves nothing at all
            usual.fill(self.conn, {"day": "2026-11-09", "items": [{"id": items[0]["id"], "amount": 15}],
                                   "extras": [{"amount": 50, "category_id": None, "account_id": self.acc["Cash"]}]})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0], 1)

    # ---------- lending, balances, today's allowance, Kite ----------

    def test_lent_money_is_not_spending(self):
        bank = self.acc["Bank (UPI)"]
        left = lambda: [(d["person"], d["left_paise"]) for d in ledger.debts(self.conn)]
        new = lambda **t: ledger.create_transaction(self.conn, {"day": "2026-11-12", "account_id": bank, **t})
        self.add(600, "Dinner", "2026-11-10")                           # my share of a 1,500 bill
        lent = new(amount=900, day="2026-11-10", kind="lent", person="Rohit", note="Dinner split")["id"]
        back = new(amount=400, kind="repaid", person="rohit")
        self.assertEqual(back["person"], "Rohit")                       # spelled as before
        s = ledger.month_summary(self.conn, 2026, 11, today=date(2026, 11, 14))
        self.assertEqual((s["total_paise"], s["income_paise"]), (60000, 0))   # neither spending nor income
        self.assertEqual(left(), [("Rohit", 50000)])
        with self.assertRaises(db.ValidationError):                     # never more than is open with them
            new(amount=501, kind="repaid", person="Rohit")
        with self.assertRaises(db.ValidationError):                     # nor from someone who owes nothing
            new(amount=5, kind="repaid", person="Sana")
        with self.assertRaises(db.ValidationError):                     # what was lent cannot shrink below what came back
            ledger.update_transaction(self.conn, lent, {"amount": 300, "day": "2026-11-10", "kind": "lent",
                                                        "account_id": bank, "person": "Rohit"})
        with self.assertRaises(db.ValidationError):                     # nor be deleted from under it
            ledger.delete_transaction(self.conn, lent)
        with self.assertRaises(db.ValidationError):                     # nor move to another name alone
            ledger.update_transaction(self.conn, lent, {"amount": 900, "day": "2026-11-10", "kind": "lent",
                                                        "account_id": bank, "person": "Rohit K"})
        # Editing the pay-back: its own amount does not count against it.
        ledger.update_transaction(self.conn, back["id"], {"amount": 900, "day": "2026-11-12", "kind": "repaid",
                                                          "account_id": bank, "person": "Rohit"})
        self.assertEqual(left(), [])                                    # paid back in full drops off
        self.assertEqual([d["id"] for d in ledger.debts(self.conn, editing=back["id"])], [lent])
        # Renaming the person: both together.
        ledger.bulk_update(self.conn, {"ids": [lent, back["id"]], "changes": {"person": {"op": "set", "value": "Rohit K"}}})
        self.assertEqual(ledger.debt_people(self.conn), ["Rohit K"])
        with self.assertRaises(db.ValidationError):                     # lending needs a name
            new(amount=5, kind="lent")

    def test_paying_back_many_at_once(self):
        bank = self.acc["Bank (UPI)"]
        new = lambda **t: ledger.create_transaction(self.conn, {"account_id": bank, **t})
        week = [new(amount=15, day=f"2026-11-{d}", kind="lent", person="Deva", note="Commute")["id"] for d in range(15, 22)]
        new(amount=100, day="2026-11-22", kind="repaid", person="Deva")   # one pay-back for the week, short by 5
        self.assertEqual([(d["id"], d["left_paise"]) for d in ledger.debts(self.conn)], [(week[-1], 500)])
        history = ledger.debt_history(self.conn, "Deva")
        self.assertEqual([t.get("left_paise") for t in history], [None, 500, 0, 0, 0, 0, 0, 0])
        self.assertEqual(ledger.debts_on(self.conn, "2026-11-21")[0]["left_paise"], 10500)
        self.assertEqual(ledger.debts_on(self.conn, "2026-11-22")[0]["left_paise"], 500)
        # Each person in the household keeps their own count: Mou lent Deva nothing.
        mou = db.add_person(self.conn, {"name": "Mou"})["id"]
        gpay = ledger.add_account(self.conn, {"name": "Mou GPay", "person_id": mou})["id"]
        with self.assertRaises(db.ValidationError):
            new(amount=5, day="2026-11-22", kind="repaid", person="Deva", account_id=gpay)
        new(amount=5, day="2026-11-22", kind="repaid", person="Deva")
        self.assertEqual(ledger.debts(self.conn), [])

    def test_one_person_whatever_the_case(self):
        bank = self.acc["Bank (UPI)"]
        new = lambda **t: ledger.create_transaction(self.conn, {"day": "2026-11-10", "account_id": bank, **t})
        new(amount=40, kind="lent", person="Deva", note="Auto")
        second = new(amount=20, kind="lent", person="deva", day="2026-11-12")
        self.assertEqual(second["person"], "Deva")                      # takes the spelling used before
        new(amount=100, kind="borrowed", person="DEVA", day="2026-11-13")
        new(amount=15, kind="repaid", person="deva", day="2026-11-14")
        history = ledger.debt_history(self.conn, "dEvA")
        self.assertEqual([(t["kind"], t["amount_paise"], t.get("left_paise")) for t in history],
                         [("repaid", 1500, None), ("borrowed", 10000, 10000), ("lent", 2000, 2000), ("lent", 4000, 2500)])
        self.assertEqual(ledger.debt_people(self.conn), ["Deva"])
        self.assertEqual(ledger.debt_history(self.conn, "Deva", who=self.me + 99), [])
        self.assertEqual(len(ledger.debt_history(self.conn)), 4)        # with no name: everyone's
        # Editing the only entry with a name may fix its spelling.
        ledger.update_transaction(self.conn, second["id"], {"amount": 20, "day": "2026-11-12", "kind": "lent",
                                                             "account_id": bank, "person": "Devashish"})
        ledger.update_transaction(self.conn, second["id"], {"amount": 20, "day": "2026-11-12", "kind": "lent",
                                                             "account_id": bank, "person": "devashish"})
        self.assertEqual(ledger.get_transaction(self.conn, second["id"])["person"], "devashish")

    def test_borrowed_money_is_owed_back(self):
        bank, cash = self.acc["Bank (UPI)"], self.acc["Cash"]
        balance = lambda: {a["id"]: a["balance_paise"] for a in ledger.accounts(self.conn)}
        new = lambda **t: ledger.create_transaction(self.conn, {"day": "2026-11-10", "account_id": bank, **t})
        new(amount=5000, kind="borrowed", person="Arjun", note="Before payday")
        new(amount=200, kind="lent", person="Sana")
        with self.assertRaises(db.ValidationError):                     # paid back pays back something borrowed
            new(amount=100, kind="returned", person="Sana")
        first = new(amount=1500, kind="returned", person="Arjun", day="2026-11-12", account_id=cash)["id"]
        self.assertEqual((balance()[bank], balance()[cash]), (480000, -150000))
        s = ledger.month_summary(self.conn, 2026, 11, today=date(2026, 11, 14))
        self.assertEqual((s["total_paise"], s["income_paise"]), (0, 0))  # neither spending nor income
        self.assertEqual([(d["person"], d["kind"], d["left_paise"]) for d in ledger.debts(self.conn)],
                         [("Arjun", "borrowed", 350000), ("Sana", "lent", 20000)])
        self.assertEqual(ledger.debt_people(self.conn), ["Arjun", "Sana"])
        # Two pay-backs changed together cannot go past what was borrowed.
        second = new(amount=3000, kind="returned", person="Arjun", day="2026-11-13")["id"]
        with self.assertRaises(db.ValidationError):
            ledger.bulk_update(self.conn, {"ids": [first, second], "changes": {"amount": {"op": "set", "value": 2600}}})
        self.assertEqual(ledger.get_transaction(self.conn, first)["amount_paise"], 150000)   # nothing changed
        # Deleting the account it was borrowed into, entries and all, would leave cash's pay-back
        # paying back nothing; moving them keeps the count.
        with self.assertRaises(db.ValidationError):
            ledger.delete_account(self.conn, bank, {"entries": "delete"})
        ledger.delete_account(self.conn, bank, {"entries": "move", "into": cash})
        self.assertEqual(balance()[cash], 30000)
        self.assertEqual([(d["person"], d["left_paise"]) for d in ledger.debts(self.conn)], [("Arjun", 50000), ("Sana", 20000)])
        with self.assertRaises(db.ValidationError):                     # borrowing needs a name
            new(amount=5, kind="borrowed", account_id=cash)

    def test_account_balance_and_reconcile(self):
        cash, bank = self.acc["Cash"], self.acc["Bank (UPI)"]
        balance = lambda: {a["id"]: a["balance_paise"] for a in ledger.accounts(self.conn)}
        ledger.set_balance(self.conn, cash, {"actual": 1000, "reason": "opening"})
        self.assertEqual(balance()[cash], 100000)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0], 0)   # no entry made
        self.add(150, "Tiffin", "2026-11-10", account_id=cash)
        ledger.create_transaction(self.conn, {"amount": 2000, "day": "2026-11-11", "kind": "transfer",
                                              "account_id": bank, "to_account_id": cash})
        ledger.create_transaction(self.conn, {"amount": 300, "day": "2026-11-11", "kind": "lent",
                                              "account_id": cash, "person": "Sana"})
        self.assertEqual((balance()[cash], balance()[bank]), (255000, -200000))
        # Counting the wallet finds 2,400: 150 short, recorded as missing cash.
        result = ledger.set_balance(self.conn, cash, {"actual": 2400, "reason": "missing"}, today=date(2026, 11, 14))
        self.assertEqual((result["difference_paise"], balance()[cash]), (-15000, 240000))
        s = ledger.month_summary(self.conn, 2026, 11, today=date(2026, 11, 14))
        self.assertEqual({c["name"]: c["paise"] for c in s["by_category"]}, {"Tiffin": 15000, "Missing cash": 15000})
        # Finding more than expected is recorded as income, not negative spending.
        ledger.set_balance(self.conn, cash, {"actual": 2450, "reason": "rounding"}, today=date(2026, 11, 14))
        self.assertEqual(ledger.month_summary(self.conn, 2026, 11, today=date(2026, 11, 14))["income_paise"], 5000)
        self.assertEqual(ledger.set_balance(self.conn, cash, {"actual": 2450})["difference_paise"], 0)
        self.assertIsNone(ledger.set_balance(self.conn, 999, {"actual": 1}))

    def test_free_to_spend_today(self):
        self.salary(31000, "2026-01")
        self.add(1000, "Grocery", "2026-11-05")
        self.add(400, "Lunch", "2026-11-21")                            # spent today
        p = income.plan(self.conn, 2026, 11, today=date(2026, 11, 21))
        # 30,000 was left this morning with 10 days to go: 3,000 a day, 400 of today's used.
        self.assertEqual((p["today_paise"], p["spent_today_paise"], p["today_left_paise"]), (300000, 40000, 260000))
        self.assertEqual(p["left_paise"], 2960000)

    def test_free_to_spend_counts_lent_money_and_fixed_costs_as_paid(self):
        self.salary(100000, "2026-01")
        rent = income.add_commitment(self.conn, {"person_id": self.me, "name": "Rent", "amount": 30000, "kind": "need"})
        income.add_commitment(self.conn, {"person_id": self.me, "name": "SIP", "amount": 20000, "kind": "invest"})
        today = date(2026, 11, 21)
        plan = lambda: income.plan(self.conn, 2026, 11, today=today)
        self.add(6000, "Grocery", "2026-11-06")
        self.assertEqual(plan()["left_paise"], 4400000)
        bank = self.acc["Bank (UPI)"]
        debt = lambda kind, amount, **x: ledger.create_transaction(self.conn, {
            "amount": amount, "day": "2026-11-08", "kind": kind, "account_id": bank, "person": "Sana", **x})
        # Lent money is gone from what you can spend until it comes back; it is not spending.
        debt("lent", 5000)
        p = plan()
        self.assertEqual((p["left_paise"], p["spent_paise"], p["lent_paise"]), (3900000, 600000, 500000))
        debt("repaid", 2000)
        self.assertEqual((plan()["left_paise"], plan()["repaid_paise"]), (4100000, 200000))
        # Borrowed money is not yours: it does not add to what is free, nor does paying it back take.
        debt("borrowed", 3000)
        debt("returned", 1000)
        self.assertEqual(plan()["left_paise"], 4100000)
        # Rent paid at more than planned: the extra comes out of free too.
        income.pay(self.conn, rent["id"], {"account_id": bank, "amount": 31000, "day": "2026-11-05"}, today=today)
        self.assertEqual((plan()["fixed_over_paise"], plan()["left_paise"]), (100000, 4000000))
        # A bill under fixed costs with no commitment behind it counts as well.
        self.add(1500, "Fixed costs", "2026-11-10")
        self.assertEqual((plan()["fixed_over_paise"], plan()["left_paise"]), (100000, 4000000))   # the unpaid SIP's 20,000 covers it
        self.add(19000, "Fixed costs", "2026-11-11")
        self.assertEqual((plan()["fixed_over_paise"], plan()["left_paise"]), (150000, 3950000))
        self.assertEqual(plan()["spent_paise"], 600000)   # still not everyday spending

    def test_kite_sync(self):
        today = date(2026, 11, 14)
        with self.assertRaises(db.ValidationError):
            kite.begin(self.me)                                         # no keys saved yet
        connections.save(self.conn, "kite", {"api_key": "key1", "api_secret": "sec1"})
        self.assertIn("api_key=key1", kite.begin(self.me))
        self.assertEqual(kite.state(today), {"configured": True, "linked": False})
        calls = []

        def fake(method, path, headers=None, form=None):
            calls.append((method, path, headers, form))
            if path == "/session/token":
                return {"access_token": "kite-day-tok"}
            if path == "/portfolio/holdings":
                return [{"tradingsymbol": "INFY", "exchange": "NSE", "isin": "INE009A01021",
                         "quantity": 10, "t1_quantity": 2, "average_price": 100.0, "last_price": 150.0},
                        {"tradingsymbol": "SBIN", "exchange": "NSE", "isin": "INE062A01020",
                         "quantity": 5, "average_price": 200.0, "last_price": 180.0}]
            raise db.ValidationError("Kite said: Insufficient permission")   # this app cannot read funds

        with self.assertRaises(db.ValidationError):
            kite.sync(self.conn, today=today, fetch=fake)               # not logged in today
        kite.finish("reqtok", today=today, fetch=fake)
        import hashlib
        self.assertEqual(calls[0][3]["checksum"], hashlib.sha256(b"key1reqtoksec1").hexdigest())
        result = kite.sync(self.conn, today=today, fetch=fake)
        self.assertEqual(result["stocks"], {"count": 2, "value_paise": 270000})
        self.assertIn("Insufficient permission", result["funds_error"])
        self.assertEqual(calls[-2][2]["Authorization"], "token key1:kite-day-tok")
        w = wealth.summary(self.conn, today=today)
        self.assertEqual((w["net_paise"], w["invested_paise"], w["gain_paise"]), (270000, 220000, 50000))
        kite.sync(self.conn, today=today, fetch=fake)                   # again: same holding, not a second one
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM holdings").fetchone()[0], 1)
        self.assertNotIn("kite-day-tok", str(connections.status()))              # the day's token never reaches the browser
        self.assertFalse(kite.state(date(2026, 11, 15))["linked"])      # tomorrow needs a fresh login
        stocks = wealth.summary(self.conn, today=today)["places"][0]["holdings"][0]["items"]
        self.assertEqual([(i["name"], i["quantity"], i["value_paise"], i["invested_paise"]) for i in stocks],
                         [("INFY", 12, 180000, 120000), ("SBIN", 5, 90000, 100000)])   # T+1 shares count

    def test_kite_sync_lists_funds_and_replaces_lines(self):
        today = date(2026, 11, 14)
        connections.save(self.conn, "kite", {"api_key": "key1", "api_secret": "sec1"})
        held = {"/portfolio/holdings": [{"tradingsymbol": "INFY", "exchange": "NSE", "quantity": 1,
                                         "average_price": 100.0, "last_price": 150.0}],
                "/mf/holdings": [{"fund": "Nifty 50 Index Fund - Direct", "tradingsymbol": "INF000000001",
                                  "folio": "123", "quantity": 10.5, "average_price": 100.0, "last_price": 120.0}]}

        def fake(method, path, headers=None, form=None):
            return {"access_token": "tok"} if path == "/session/token" else held[path]

        kite.finish("reqtok", today=today, fetch=fake)
        result = kite.sync(self.conn, today=today, fetch=fake)
        self.assertEqual(result["funds"], {"count": 1, "value_paise": 126000})
        w = wealth.summary(self.conn, today=today)
        funds = next(h for p in w["places"] for h in p["holdings"] if h["asset_class"] == "mf")
        self.assertEqual((funds["value_paise"], funds["invested_paise"]), (126000, 105000))
        self.assertEqual([(i["name"], i["detail"]) for i in funds["items"]], [("Nifty 50 Index Fund - Direct", "Folio 123")])

        held["/portfolio/holdings"] = []                                 # sold everything since
        kite.finish("reqtok", today=date(2026, 11, 20), fetch=fake)      # a new day, a new login
        kite.sync(self.conn, today=date(2026, 11, 20), fetch=fake)
        w = wealth.summary(self.conn, today=date(2026, 11, 20))
        stocks = next(h for p in w["places"] for h in p["holdings"] if h["asset_class"] == "stocks")
        self.assertEqual((stocks["value_paise"], stocks["items"]), (0, []))   # brought to zero, lines cleared
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM holding_items").fetchone()[0], 1)
        wealth.delete_holding(self.conn, funds["id"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM holding_items").fetchone()[0], 0)

    def test_kite_is_read_only(self):
        # The guard sits in front of the network: refused calls never build a request.
        for method, path in [("POST", "/orders/regular"), ("PUT", "/orders/regular/1"), ("DELETE", "/orders/regular/1"),
                             ("POST", "/gtt/triggers"), ("POST", "/mf/orders"), ("GET", "/orders"),
                             ("GET", "/portfolio/holdings?x=1"), ("POST", "/portfolio/holdings"), ("DELETE", "/session/token")]:
            with self.assertRaisesRegex(db.ValidationError, "only reads"):
                kite._fetch(method, path)
        self.assertTrue(all(m == "GET" or p == "/session/token" for m, p in kite.READ_ONLY))

    def test_kite_check(self):
        today = date(2026, 11, 14)
        self.assertFalse(kite.check(today)["ok"])                        # no keys
        connections.save(self.conn, "kite", {"api_key": "key1", "api_secret": "sec1"})
        self.assertIn("redirect_params=then%3Dcheck", kite.begin(None, "check"))
        self.assertIn("redirect_params=then%3Dsync", kite.begin(None, "anything else"))
        self.assertTrue(kite.check(today)["needs_login"])                # keys, but no login today
        calls = []

        def fake(method, path, headers=None, form=None):
            calls.append((method, path))
            if path == "/session/token":
                return {"access_token": "tok"}
            if path == "/user/profile":
                return {"user_name": "Test User", "user_id": "AB1234"}
            if path == "/portfolio/holdings":
                return [{"quantity": 1, "average_price": 1.0, "last_price": 1.0}]
            return []

        kite.finish("reqtok", today=today, fetch=fake)
        result = kite.check(today, fetch=fake)
        self.assertTrue(result["ok"])
        self.assertIn("Test User (AB1234)", result["message"])
        self.assertIn("1 stocks, 0 mutual funds", result["message"])
        self.assertTrue(all(m == "GET" for m, _ in calls[1:]))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM holdings").fetchone()[0], 0)   # checking saves nothing

        def lapsed(method, path, headers=None, form=None):
            raise kite.TokenError("Kite's login has lapsed. Log in again.")

        self.assertTrue(kite.check(today, fetch=lapsed)["needs_login"])
        self.assertFalse(kite.state(today)["linked"])                    # forgotten, so the next click logs in
        kite.finish("reqtok", today=today, fetch=fake)
        with self.assertRaises(kite.TokenError):
            kite.sync(self.conn, today=today, fetch=lapsed)
        self.assertFalse(kite.state(today)["linked"])

    def test_groww_totp(self):
        secret = base64.b32encode(b"12345678901234567890").decode()     # RFC 6238's test key
        self.assertEqual(groww.totp(secret, 59), "287082")
        self.assertEqual(groww.totp(secret.lower()[:8] + " " + secret[8:], 1111111109), "081804")   # spaces, any case
        with self.assertRaisesRegex(db.ValidationError, "QR code"):
            groww.totp("not base32!")

    def groww_fake(self, holdings, prices, calls, refuse=0):
        """A stand-in for Groww: `refuse` reads are turned away as a lapsed token first."""
        left = [refuse]

        def fake(method, path, headers=None, body=None, query=None):
            calls.append((method, path, headers, body, query))
            if path == "/v1/token/api/access":
                return {"token": f"tok{len(calls)}", "expiry": "2026-11-15T06:00:00"}
            if left[0]:
                left[0] -= 1
                raise groww.TokenError("Groww refused the login (expired).")
            if path == "/v1/holdings/user":
                return {"holdings": holdings}
            return {k: v for k, v in prices.items() if k in query["exchange_symbols"].split(",")}
        return fake

    def test_groww_sync(self):
        now = datetime(2026, 11, 14, 10, 0)
        self.assertEqual(groww.state(), {"configured": False})
        connections.save(self.conn, "groww", {"api_key": "key1"})
        self.assertFalse(groww.state()["configured"])                    # a key alone cannot log in
        self.assertFalse(next(c for c in connections.status() if c["key"] == "groww")["ready"])
        connections.save(self.conn, "groww", {"totp_secret": base64.b32encode(b"12345678901234567890").decode()})
        self.assertTrue(next(c for c in connections.status() if c["key"] == "groww")["ready"])
        holdings = [{"trading_symbol": "INFY", "isin": "INE009A01021", "quantity": 10, "average_price": 100.0},
                    {"trading_symbol": "BSEONLY", "isin": "INE000000002", "quantity": 4, "average_price": 50.0},
                    {"trading_symbol": "GONE", "isin": "INE000000003", "quantity": 2, "average_price": 30.0},
                    {"trading_symbol": "SOLD", "quantity": 0, "average_price": 10.0}]
        prices = {"NSE_INFY": 150.0, "BSE_BSEONLY": 60.0}
        calls = []
        fake = self.groww_fake(holdings, prices, calls)
        result = groww.sync(self.conn, self.me, now=now, fetch=fake)
        login = calls[0]
        self.assertEqual((login[2]["Authorization"], login[3]), ("Bearer key1", {"key_type": "totp", "totp": groww.totp(
            connections.get("groww", "totp_secret"), now.timestamp())}))
        self.assertEqual(calls[1][2]["Authorization"], "Bearer tok1")
        self.assertEqual(calls[2][4], {"segment": "CASH", "exchange_symbols": "NSE_BSEONLY,NSE_GONE,NSE_INFY"})
        self.assertEqual(calls[3][4]["exchange_symbols"], "BSE_BSEONLY,BSE_GONE")   # BSE only for what NSE missed
        self.assertEqual(result, {"count": 3, "value_paise": 150000 + 24000 + 6000, "unpriced": 1, "merged": []})
        w = wealth.summary(self.conn, today=now.date())
        stocks = next(h for p in w["places"] if p["name"] == "Groww" for h in p["holdings"])
        self.assertEqual((stocks["value_paise"], stocks["invested_paise"], stocks["asset_class"]), (180000, 126000, "stocks"))
        self.assertEqual([(i["name"], i["value_paise"], i["detail"]) for i in stocks["items"]],
                         [("INFY", 150000, ""), ("BSEONLY", 24000, ""), ("GONE", 6000, "no price, at cost")])

        groww.sync(self.conn, now=now, fetch=fake)                       # again: the token is reused, the holding too
        self.assertEqual(sum(1 for c in calls if c[1] == "/v1/token/api/access"), 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM holdings").fetchone()[0], 1)
        self.assertNotIn("tok1", str(connections.status()))              # the token never reaches the browser
        groww.sync(self.conn, now=datetime(2026, 11, 15, 7, 0), fetch=fake)   # past its expiry: a new login
        self.assertEqual(sum(1 for c in calls if c[1] == "/v1/token/api/access"), 2)

    def holding_at(self, place, asset_class="mf", value=1000, day="2026-11-01", name=None, person=None):
        person = person or self.me
        found = next((p for p in wealth.places(self.conn, person) if p["name"] == place), None)
        place_id = found["id"] if found else wealth.add_place(self.conn, {"name": place, "kind": "broker", "person_id": person})["id"]
        return wealth.add_holding(self.conn, {"place_id": place_id, "person_id": person, "name": name or f"{place} {asset_class}",
                                              "asset_class": asset_class, "value": value, "day": day})["id"]

    def source_of(self, holding_id):
        h = self.conn.execute("SELECT h.*, p.name AS place FROM holdings h JOIN places p ON p.id = h.place_id WHERE h.id = ?",
                              (holding_id,)).fetchone()
        return sources.source(self.conn, h)

    def test_holding_sync_source(self):
        zerodha = self.holding_at("Zerodha", "stocks")
        coin = self.holding_at("Coin", "mf")
        groww_stocks = self.holding_at("Groww", "stocks")
        groww_funds = self.holding_at("Groww", "mf")
        fd = self.holding_at("SBI", "deposit")
        self.assertIsNone(self.source_of(fd))                               # only stocks and funds sync
        self.assertEqual(self.source_of(groww_funds)["via"], "cas")         # Groww's API has no funds
        s = self.source_of(zerodha)
        self.assertEqual((s["via"], s["ready"]), ("kite", False))
        self.assertIn("Prefs > Categories > Brokers", s["why"])
        self.assertEqual(self.source_of(coin)["via"], "kite")
        connections.save(self.conn, "kite", {"api_key": "key1", "api_secret": "sec1"})
        self.assertTrue(self.source_of(zerodha)["ready"])
        connections.save(self.conn, "groww", {"api_key": "k", "totp_secret": base64.b32encode(b"12345678901234567890").decode()})
        self.assertEqual(self.source_of(groww_stocks)["via"], "groww")
        ma = db.add_person(self.conn, {"name": "Ma"})["id"]
        connections.put("groww", person_id=self.me)
        hers = self.holding_at("Groww", "stocks", person=ma)
        s = self.source_of(hers)
        self.assertFalse(s["ready"])                                        # a broker reads one person's account
        self.assertIn("one person", s["why"])

    def test_type_sync_runs_each_broker_once(self):
        connections.save(self.conn, "groww", {"api_key": "k", "totp_secret": base64.b32encode(b"12345678901234567890").decode()})
        mine = self.holding_at("Groww", "stocks", value=500, name="My shares")
        calls = []
        fake = self.groww_fake([{"trading_symbol": "INFY", "isin": "INE009A01021", "quantity": 2, "average_price": 100.0}],
                               {"NSE_INFY": 150.0}, calls)
        r = sources.sync_type(self.conn, "stocks", fetch=fake)
        self.assertEqual((r["messages"], r["file"], r["login"]), (["Groww: 1 stocks updated."], None, None))
        rows = self.conn.execute("SELECT id, name, note FROM holdings").fetchall()
        self.assertEqual([tuple(x) for x in rows], [(mine, "My shares", groww.MARK)])   # adopted, not a second one
        report = r["reports"][0]
        self.assertEqual((report["holding"], report["source"], report["before_paise"], report["after_paise"]),
                         ("My shares", "Groww", 50000, 30000))
        self.assertEqual([(x["name"], x["status"], x["after_qty"]) for x in report["rows"]], [("INFY", "new", 2)])
        h = next(h for p in wealth.summary(self.conn)["places"] for h in p["holdings"] if h["id"] == mine)
        self.assertEqual((h["value_paise"], h["last_sync"]["source"]), (30000, "Groww"))   # the card's "last sync"

        other = self.holding_at("Groww", "stocks", name="Typed again")   # typed later: the next sync takes it in
        upstox = self.holding_at("Upstox", "stocks", name="Upstox shares")
        r = sources.sync_type(self.conn, "stocks", fetch=fake)
        self.assertEqual(r["file"], [self.me])                           # Upstox has no broker here: a CAS for it
        self.assertEqual(sum(1 for c in calls if c[1] == "/v1/holdings/user"), 2)   # one Groww read per sync
        self.assertIn("Typed again is now part of this sync", r["reports"][0]["changes"][0])
        self.assertEqual(r["reports"][0]["rows"][0]["status"], "same")
        listed = [h["name"] for p in wealth.summary(self.conn)["places"] for h in p["holdings"] if h["source"] == "holding"]
        self.assertEqual(sorted(listed), ["My shares", "Upstox shares"])
        kept = wealth.reports(self.conn)[mine]
        self.assertEqual(sources.sync_type(self.conn, "stocks", fetch=fake)["reports"], [])   # nothing moved: no report
        self.assertEqual(wealth.reports(self.conn)[mine], kept)          # the last one with changes stays
        connections.save(self.conn, "kite", {"api_key": "key1", "api_secret": "sec1"})
        self.holding_at("Zerodha", "stocks")
        self.assertIn("kite.zerodha.com", sources.sync_type(self.conn, "stocks", fetch=fake)["login"])   # Kite logs in first
        with self.assertRaisesRegex(db.ValidationError, "sync"):
            sources.sync_type(self.conn, "gold")
        self.assertIsNotNone(upstox)

    def test_kite_sync_takes_in_coin_funds_typed_by_hand(self):
        today = date(2026, 11, 14)
        connections.save(self.conn, "kite", {"api_key": "key1", "api_secret": "sec1"})
        stocks = self.holding_at("Zerodha Kite", "stocks", value=900, day="2026-10-31", name="Stocks")
        nifty = self.holding_at("Zerodha Coin", "mf", value=500, day="2026-10-31", name="Nifty 50 index fund")
        flexi = self.holding_at("Zerodha Coin", "mf", value=300, day="2026-10-31", name="Flexi cap fund")
        elsewhere = self.holding_at("Kuvera", "mf", value=100, day="2026-10-31", name="Kuvera fund")
        held = {"/portfolio/holdings": [{"tradingsymbol": "INFY", "exchange": "NSE", "quantity": 10,
                                         "average_price": 80.0, "last_price": 100.0}],
                "/mf/holdings": [{"fund": "Nifty 50", "tradingsymbol": "INF1", "folio": "1", "quantity": 10,
                                  "average_price": 50.0, "last_price": 55.0},
                                 {"fund": "Flexi cap", "tradingsymbol": "INF2", "folio": "2", "quantity": 10,
                                  "average_price": 30.0, "last_price": 32.0}]}
        fake = lambda m, p, headers=None, form=None: {"access_token": "t"} if p == "/session/token" else held[p]
        kite.finish("tok", today=today, fetch=fake)
        r = sources.sync_type(self.conn, "mf", today=today, fetch=fake)     # the funds card syncs stocks too
        self.assertIn("1 stocks and 2 funds updated", r["messages"][0])
        self.assertIn("Nifty 50 index fund and Flexi cap fund are now part of the sync", r["messages"][0])
        self.assertEqual(r["file"], [self.me])                               # Kuvera's fund wants a CAS
        self.assertEqual(sorted(x["holding"] for x in r["reports"]), ["Mutual funds", "Stocks"])
        w = wealth.summary(self.conn, today=today)
        listed = {h["name"]: h for p in w["places"] for h in p["holdings"] if h["source"] == "holding"}
        self.assertEqual(sorted(listed), ["Kuvera fund", "Mutual funds", "Stocks"])
        self.assertEqual((listed["Stocks"]["id"], listed["Stocks"]["value_paise"]), (stocks, 100000))   # the only one: adopted
        self.assertEqual((listed["Mutual funds"]["value_paise"], len(listed["Mutual funds"]["items"])), (87000, 2))
        self.assertEqual(listed["Kuvera fund"]["id"], elsewhere)                  # not at a Kite place: untouched
        october = next(t for t in w["timeline"] if t["day"] == "2026-10-31")
        self.assertEqual(october["parts"]["t:mf"], 90000)                     # typed values stay as history
        for gone in (nifty, flexi):
            self.assertEqual(self.conn.execute("SELECT note FROM holdings WHERE id = ?", (gone,)).fetchone()[0], wealth.MERGED)
        self.assertEqual(kite.message(kite.sync(self.conn, today=today, fetch=fake)), "Kite: 1 stocks and 2 funds updated.")
        self.assertIsNotNone(flexi)

    def cams(self, *schemes, day=date(2026, 11, 28)):
        return {"statement_period": {"from_": "01-Apr-2026", "to": "28-Nov-2026"}, "file_type": "CAMS", "parse_warnings": [],
                "folios": [{"folio": folio, "schemes": [{"scheme": name, "isin": isin, "close": units,
                                                         "valuation": {"date": day, "nav": 10, "value": value, "cost": cost}}]}
                           for folio, name, isin, units, value, cost in schemes]}

    def statement(self, asset_class, parse, password="ABCDE1234F", name="cas.pdf", data=b"%PDF fake", today=date(2026, 11, 30)):
        return sources.read_statement(self.conn, {"asset_class": asset_class, "person_id": self.me, "name": name,
                                                  "file": base64.b64encode(data).decode(), "password": password},
                                      today=today, parse=parse)

    def test_cas_reads_funds_and_leaves_out_synced_ones(self):
        today = date(2026, 11, 30)
        connections.save(self.conn, "kite", {"api_key": "key1", "api_secret": "sec1"})
        held = {"/portfolio/holdings": [],
                "/mf/holdings": [{"fund": "Nifty 50", "tradingsymbol": "INF1", "folio": "123/4",
                                  "quantity": 10, "average_price": 10.0, "last_price": 12.0}]}
        kite.finish("tok", today=today, fetch=lambda m, p, headers=None, form=None: {"access_token": "t"})
        kite.sync(self.conn, today=today, fetch=lambda m, p, headers=None, form=None: held[p])
        groww_mf = self.holding_at("Groww", "mf", value=900, day="2026-11-10", name="Groww funds")
        kuvera = self.holding_at("Kuvera", "mf", value=200, day="2026-11-10", name="Kuvera funds")   # the CAS covers it too
        statement = self.cams(("123 / 4", "Nifty 50", "INF1", 10, 120, 100),      # on Coin: Kite has it
                              ("999", "Nifty 50", "INF1", 5, 60, 50),              # same fund, another folio
                              ("555", "Flexi cap", "INF2", 20.5, 410.25, 300),
                              ("777", "Sold", "INF3", 0, 0, None))
        calls = []

        def parse(pdf, password):
            calls.append((pdf, password))
            return statement

        r = self.statement("mf", parse, password=" ABCDE1234F ")
        self.assertEqual(calls, [(b"%PDF fake", "ABCDE1234F")])
        report = r["reports"][0]
        self.assertEqual((report["holding"], report["source"], report["after_paise"], report["as_of"]),
                         ("Groww funds", "CAS", 47025, "2026-11-28"))
        self.assertIn("Kuvera funds is now part of this sync", report["changes"][0])
        w = wealth.summary(self.conn, today=today)
        h = next(h for p in w["places"] for h in p["holdings"] if h["id"] == groww_mf)
        self.assertEqual((h["value_paise"], h["invested_paise"], h["note"]), (47025, 35000, cas.MARK))
        self.assertEqual([(i["name"], i["detail"], i["quantity"]) for i in h["items"]],
                         [("Flexi cap", "Folio 555", 20.5), ("Nifty 50", "Folio 999", 5)])
        self.assertNotIn(kuvera, [h["id"] for p in w["places"] for h in p["holdings"]])   # taken in, history kept
        self.assertEqual(self.source_of(groww_mf)["via"], "cas")             # stays a CAS holding

        with self.assertRaisesRegex(db.ValidationError, "older"):
            self.statement("mf", lambda *a: self.cams(("555", "Flexi cap", "INF2", 1, 10, 5), day=date(2026, 10, 31)))
        self.holding_at("Upstox", "stocks")
        with self.assertRaisesRegex(db.ValidationError, "mutual funds only"):
            self.statement("stocks", parse)
        with self.assertRaisesRegex(db.ValidationError, "password"):
            self.statement("mf", parse, password="")
        with self.assertRaisesRegex(db.ValidationError, "bonds"):
            self.statement("mf", parse, name="report.xlsx")

    def test_cas_reads_shares_from_a_depository_statement(self):
        upstox = self.holding_at("Upstox", "stocks", value=100, day="2026-10-01")
        nsdl = {"statement_period": {"from_": "01-Nov-2026", "to": "30-Nov-2026"}, "file_type": "NSDL",
                "accounts": [{"name": "UPSTOX SECURITIES", "equities": [
                    {"name": "INFOSYS LTD", "symbol": "INFY", "isin": "INE009A01021", "num_shares": 3, "price": 1500, "value": 4500},
                    {"name": "GONE LTD", "isin": "INE000000009", "num_shares": 0, "price": 1, "value": 0}],
                    "mutual_funds": [{"name": "A fund", "isin": "INF9", "balance": 1, "nav": 10, "value": 10}]}]}
        r = self.statement("stocks", lambda *a: nsdl)
        self.assertEqual(r["reports"][0]["rows"][0]["status"], "new")
        h = next(h for p in wealth.summary(self.conn, today=date(2026, 11, 30))["places"] for h in p["holdings"] if h["id"] == upstox)
        self.assertEqual((h["value_paise"], h["invested_paise"], h["gain_paise"], h["as_of"]), (450000, None, None, "2026-11-30"))
        self.assertEqual([(i["name"], i["detail"]) for i in h["items"]], [("INFY", "Upstox Securities · no cost in CAS")])

    def test_cas_with_casparser(self):
        h = self.holding_at("Kuvera", "mf")
        with self.assertRaisesRegex(db.ValidationError, "could not be read|does not read as a CAS|password"):
            self.statement("mf", None, data=b"%PDF-1.4 broken", password="x")
        self.assertEqual(self.conn.execute("SELECT note FROM holdings WHERE id = ?", (h,)).fetchone()[0], "")   # untouched

    def test_groww_relogs_once_and_approval_flow(self):
        now = datetime(2026, 11, 14, 10, 0)
        connections.save(self.conn, "groww", {"api_key": "key1", "api_secret": "sec1"})
        calls = []
        result = groww.check(now, fetch=self.groww_fake([{"trading_symbol": "INFY", "quantity": 1, "average_price": 1.0}],
                                                        {}, calls, refuse=1))
        self.assertEqual(result, {"ok": True, "message": "Connected to Groww. Readable: 1 stocks."})
        stamp = str(int(now.timestamp()))
        self.assertEqual(calls[0][3], {"key_type": "approval", "timestamp": stamp,
                                       "checksum": hashlib.sha256(f"sec1{stamp}".encode()).hexdigest()})
        self.assertEqual([c[1] for c in calls], ["/v1/token/api/access", "/v1/holdings/user",     # refused,
                                                 "/v1/token/api/access", "/v1/holdings/user"])    # so one fresh login
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM holdings").fetchone()[0], 0)   # checking saves nothing
        result = groww.check(now, fetch=self.groww_fake([], {}, [], refuse=2))
        self.assertFalse(result["ok"])
        self.assertIn("subscription", result["message"])

        def unapproved(method, path, headers=None, body=None, query=None):
            raise groww.TokenError("Groww refused the login (not approved).")
        with self.assertRaisesRegex(db.ValidationError, "Approve the key"):
            groww.sync(self.conn, now=now, fetch=unapproved)

    def test_groww_is_read_only(self):
        for method, path in [("POST", "/v1/order/create"), ("POST", "/v1/order/modify"), ("POST", "/v1/order/cancel"),
                             ("GET", "/v1/order/list"), ("POST", "/v1/holdings/user"), ("GET", "/v1/holdings/user?x=1"),
                             ("GET", "/v1/margins/detail/user"), ("DELETE", "/v1/token/api/access")]:
            with self.assertRaisesRegex(db.ValidationError, "only reads"):
                groww._fetch(method, path)
        self.assertTrue(all(m == "GET" or p == "/v1/token/api/access" for m, p in groww.READ_ONLY))

    # ---------- upgrade and demo ----------

    def test_upgrades_a_0_1_database(self):
        self.conn.close()
        path = db.db_path()
        os.remove(path)
        import sqlite3
        old = sqlite3.connect(path)
        old.executescript("""
            CREATE TABLE accounts (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                kind TEXT NOT NULL DEFAULT 'bank', opening_paise INTEGER NOT NULL DEFAULT 0,
                archived INTEGER NOT NULL DEFAULT 0);
            INSERT INTO accounts (name, kind) VALUES ('Old bank', 'bank');""")
        old.commit()
        old.close()
        db.init()
        self.conn = db.connect()
        accounts = ledger.accounts(self.conn)
        self.assertEqual([(a["name"], a["person"]) for a in accounts], [("Old bank", "Me")])

    def test_a_second_budgy_only_opens_the_page(self):
        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            with mock.patch.object(server, "_open_browser") as opened, mock.patch.object(db, "init") as init, \
                    contextlib.redirect_stdout(io.StringIO()):
                server.serve("0.0.0.0", port, browser=True)
                opened.assert_called_once_with(f"http://127.0.0.1:{port}")
                server.serve(port=port)                                  # without --open
                opened.assert_called_once()
                init.assert_not_called()                                 # the running one's data is left alone
        finally:
            httpd.shutdown()
            httpd.server_close()
        self.assertFalse(server._running("127.0.0.1", port))

    def test_data_beside_the_code_is_brought_over_once(self):
        old, new = (db.Path(tempfile.mkdtemp()) for _ in range(2))
        self.assertFalse(db.bring_over(old, new))                       # nothing there: a new user
        live = db.connect(old / "budgy.db")                             # still open, so its rows sit in the -wal
        live.executescript("CREATE TABLE t (x); INSERT INTO t VALUES (7);")
        (old / "budgy-documents").mkdir()
        (old / "budgy-documents" / "a.pdf").write_bytes(b"bill")
        (old / "budgy.secrets.json").write_text("{}")
        (old / "budgy.secrets.json").chmod(0o600)
        (old / "demo.db").write_bytes(b"")
        (new / "backups").mkdir()                                       # the backups were always here
        self.assertTrue(db.bring_over(old, new))
        live.close()
        self.assertEqual({p.name for p in new.iterdir()}, {"backups", "budgy.db", "budgy-documents", "budgy.secrets.json"})
        self.assertEqual((new / "budgy-documents" / "a.pdf").read_bytes(), b"bill")
        self.assertEqual((new / "budgy.secrets.json").stat().st_mode & 0o777, 0o600)
        conn = db.connect(new / "budgy.db")
        self.assertEqual(conn.execute("SELECT x FROM t").fetchone()[0], 7)
        conn.execute("INSERT INTO t VALUES (8)")
        conn.commit()
        self.assertFalse(db.bring_over(old, new))                       # never over newer data
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM t").fetchone()[0], 2)
        conn.close()
        self.assertTrue((old / "budgy.db").exists())

    def test_demo_builds_and_leaves_real_data_alone(self):
        real = os.environ["BUDGY_DB"]
        self.add(77, day="2026-11-03")
        old_demo = db.DEMO_DB
        db.DEMO_DB = type(old_demo)(tempfile.mkdtemp()) / "demo.db"
        try:
            demo.build(today=date(2026, 11, 14))
            conn = db.connect()
            self.assertTrue(db.is_demo(conn))
            self.assertGreater(income.plan(conn, 2026, 11, today=date(2026, 11, 14))["free_paise"], 0)
            w = wealth.summary(conn, today=date(2026, 11, 14))
            self.assertGreaterEqual(len(w["timeline"]), 12)
            self.assertGreater(w["net_paise"], 0)
            conn.close()
        finally:
            db.DEMO_DB = old_demo
            os.environ["BUDGY_DB"] = real
        self.assertFalse(db.is_demo(self.conn))
        self.assertEqual(ledger.month_summary(self.conn, 2026, 11, today=date(2026, 11, 14))["total_paise"], 7700)


def tl(name, **fields):
    """A stand-in for a Telethon request or peer: only the class name and fields matter to the guard."""
    return type(name, (), {})() if not fields else type(name, (), fields)()


class ServerTest(unittest.TestCase):
    def test_routes_load(self):
        from budgy import server
        paths = {pattern.pattern for _method, pattern, _handler in server.ROUTES}
        self.assertIn(r"^/api/inbox/(\d+)/approve$", paths)
        self.assertIn(r"^/api/transactions/(\d+)$", paths)


class TelegramGuardTest(unittest.TestCase):
    CHAT = -1001234   # a supergroup's marked id

    def check(self, request, chat=CHAT, docs=(), login=False):
        return telegram.check(request, chat, 42, set(docs), login)

    def test_only_the_chat_can_be_read_and_written(self):
        chat = tl("InputPeerChannel", channel_id=1234)
        other = tl("InputPeerChannel", channel_id=999)
        self.assertIsNone(self.check(tl("GetHistoryRequest", peer=chat)))
        self.assertIsNotNone(self.check(tl("GetHistoryRequest", peer=other)))
        self.assertIsNotNone(self.check(tl("GetHistoryRequest", peer=tl("InputPeerUser", user_id=7))))
        self.assertIsNone(self.check(tl("SendMessageRequest", peer=chat, message=telegram.REPLY_MARK + "hi")))
        self.assertIsNotNone(self.check(tl("SendMessageRequest", peer=chat, message="unmarked")))
        self.assertIsNotNone(self.check(tl("SendMessageRequest", peer=other, message=telegram.REPLY_MARK + "hi")))

    def test_saved_messages(self):
        me = tl("InputPeerSelf")
        self.assertIsNone(self.check(tl("GetHistoryRequest", peer=me), chat="me"))
        self.assertIsNone(self.check(tl("GetHistoryRequest", peer=tl("InputPeerUser", user_id=42)), chat="me"))
        self.assertIsNotNone(self.check(tl("GetHistoryRequest", peer=tl("InputPeerUser", user_id=7)), chat="me"))
        self.assertIsNotNone(self.check(tl("GetHistoryRequest", peer=me)))   # chat is a group, not you

    def test_everything_else_is_refused(self):
        for name in ("GetDialogsRequest", "DeleteMessagesRequest", "ForwardMessagesRequest", "GetContactsRequest",
                     "SendCodeRequest", "UpdateProfileRequest", "ResetAuthorizationsRequest"):
            self.assertIsNotNone(self.check(tl(name)), name)
        self.assertIsNotNone(self.check(tl("GetDialogsRequest"), login=True))   # never lists your chats or contacts
        self.assertIsNone(self.check(tl("CheckChatInviteRequest"), login=True))  # one group, by its link, while logging in
        self.assertIsNotNone(self.check(tl("CheckChatInviteRequest")))
        self.assertIsNone(self.check(tl("GetUsersRequest", id=[tl("InputUserSelf")])))
        self.assertIsNotNone(self.check(tl("GetUsersRequest", id=[tl("InputUser", user_id=7)])))

    def test_login_does_not_fetch_all_chats(self):
        # Telethon's own _on_login asks for GetDifference (new messages in every chat); Budgy's must not.
        import asyncio
        client = telegram._client({"api_id": "1", "api_hash": "x", "chat_id": None, "self_id": None}, login=True)
        async def no_requests(*args, **kwargs):
            raise AssertionError("_on_login sent a request")
        client._call = no_requests
        user = type("User", (), {"id": 42, "bot": False, "access_hash": 7})()
        self.assertIs(asyncio.run(client._on_login(user)), user)
        self.assertIsNotNone(self.check(tl("GetDifferenceRequest")))
        self.assertIsNotNone(self.check(tl("GetDifferenceRequest"), login=True))

    def test_session_file_name(self):
        # Telethon saves the login as <db>.telegram.session; Budgy must look for that same file.
        self.assertEqual(telegram.session_path().name, db.db_path().stem + ".telegram.session")

    def test_server_list_and_phone_numbers(self):
        self.assertIsNone(self.check(tl("GetConfigRequest")))                 # needed to reach another data centre
        self.assertEqual(telegram.phone_number("98765 43210"), "+919876543210")
        self.assertEqual(telegram.phone_number("+91 98765-43210"), "+919876543210")
        self.assertEqual(telegram.phone_number("919876543210"), "+919876543210")
        self.assertEqual(telegram.phone_number("+1 415 555 0100"), "+14155550100")

    def test_only_attached_media_is_downloaded(self):
        # A group's new photo (a service message) and a link's preview look like photos to Telethon's
        # `m.photo`; downloading them is refused by the guard and stopped every check.
        from datetime import datetime
        from telethon.tl import types
        from telethon.tl.custom.message import Message
        when, peer = datetime(2026, 12, 3), types.PeerChat(1)
        photo = types.Photo(id=9, access_hash=1, file_reference=b"", date=when, sizes=[], dc_id=1)
        doc = lambda mime, attrs=(): types.Document(id=8, access_hash=1, file_reference=b"", date=when, mime_type=mime,
                                                     size=100, dc_id=1, attributes=list(attrs))
        service = Message(id=1, peer_id=peer, date=when, message="", action=types.MessageActionChatEditPhoto(photo=photo))
        preview = Message(id=2, peer_id=peer, date=when, message="see this", media=types.MessageMediaWebPage(
            webpage=types.WebPage(id=1, url="u", display_url="u", hash=0, photo=photo)))
        bill = Message(id=3, peer_id=peer, date=when, message="", media=types.MessageMediaPhoto(photo=photo))
        voice = Message(id=4, peer_id=peer, date=when, message="", media=types.MessageMediaDocument(
            document=doc("audio/ogg", [types.DocumentAttributeAudio(duration=3, voice=True)])))
        pdf = Message(id=5, peer_id=peer, date=when, message="", media=types.MessageMediaDocument(document=doc("application/pdf")))
        zip_ = Message(id=6, peer_id=peer, date=when, message="", media=types.MessageMediaDocument(document=doc("application/zip")))
        self.assertTrue(service.photo and preview.photo)   # what Telethon says
        self.assertEqual([telegram.media_mime(m) for m in (service, preview, bill, voice, pdf, zip_)],
                         [None, None, "image/jpeg", "audio/ogg", "application/pdf", None])

    def test_files_only_from_messages_read_in_the_chat(self):
        self.assertIsNone(self.check(tl("GetFileRequest", location=tl("InputDocumentFileLocation", id=5)), docs={5}))
        self.assertIsNotNone(self.check(tl("GetFileRequest", location=tl("InputDocumentFileLocation", id=6)), docs={5}))
        self.assertIsNotNone(self.check(tl("ExportAuthorizationRequest")))
        self.assertIsNone(self.check(tl("ExportAuthorizationRequest"), docs={5}))
        self.assertIsNone(self.check(tl("GetChannelsRequest", id=[tl("InputChannel", channel_id=1234)])))
        self.assertIsNotNone(self.check(tl("GetChannelsRequest", id=[tl("InputChannel", channel_id=1)])))


class TelegramLoginTest(unittest.TestCase):
    def setUp(self):
        self.tearDown()

    def tearDown(self):
        connections.path().unlink(missing_ok=True)
        telegram.session_path().unlink(missing_ok=True)   # other tests' clients leave one
        telegram._login.clear()

    def test_steps_need_keys_and_order(self):
        with self.assertRaises(db.ValidationError):
            telegram.send_code({"phone": "9876543210"})                   # no API ID and hash yet
        connections.save(None, "telegram", {"api_id": "1", "api_hash": "x"})
        self.assertEqual(telegram.problem(), telegram.LOGIN_HINT)
        with self.assertRaises(db.ValidationError):
            telegram.send_code({"phone": "12"})                           # not a phone number
        with self.assertRaises(db.ValidationError):
            telegram.sign_in({"code": "12345"})                           # no code was sent
        with self.assertRaises(db.ValidationError):
            telegram.pick_chat({"chat_id": "me"})                         # no chats were listed

    def test_picking_the_chat(self):
        connections.save(None, "telegram", {"api_id": "1", "api_hash": "x"})
        with self.assertRaises(db.ValidationError):
            telegram.pick_chat({"chat": "me"})                            # not logged in yet
        telegram.session_path().write_bytes(b"")
        connections.put("telegram", self_id=42)
        for link in ("", "Budgy", "https://t.me/somegroup"):             # only invite links, never a name search
            with self.subTest(link=link), self.assertRaises(db.ValidationError):
                telegram.pick_chat({"chat": "group", "link": link})
        self.assertEqual(telegram.invite_hash("https://t.me/+AbCd_12"), "AbCd_12")
        self.assertEqual(telegram.invite_hash("t.me/joinchat/XyZ"), "XyZ")
        done = telegram.pick_chat({"chat": "me"})
        self.assertEqual(done["chat_title"], "Saved Messages")
        self.assertEqual(connections.get("telegram", "chat_id"), "me")
        tg = next(c for c in connections.status() if c["key"] == "telegram")
        self.assertEqual(tg["chat_title"], "Saved Messages")
        self.assertIsNone(telegram.problem())
        telegram.session_path().unlink()
        tg = next(c for c in connections.status() if c["key"] == "telegram")
        self.assertIsNone(tg["chat_title"])                               # no login, nothing read

    def test_chat_address_comes_from_the_settings(self):
        from telethon import types
        peer = lambda chat, hash=None: telegram._peer({"chat_id": chat, "chat_hash": hash})
        self.assertIsInstance(peer("me"), types.InputPeerSelf)
        self.assertEqual(peer(-5041876246), types.InputPeerChat(5041876246))
        self.assertEqual(peer(-1001234), types.InputPeerChat(1001234))                    # a basic group that only looks like -100…
        self.assertEqual(peer(-1003962093462, "77"), types.InputPeerChannel(3962093462, 77))
        with self.assertRaises(db.ValidationError):
            peer(-1003962093462)                                                         # a supergroup needs its hash

    def test_session_keeps_no_one(self):
        import sqlite3
        settings = {"api_id": "1", "api_hash": "x", "chat_id": None, "self_id": None}
        telegram._client(settings, login=True).session.close()          # a real session file, as Telethon makes it
        conn = sqlite3.connect(telegram.session_path())
        conn.execute("INSERT INTO entities VALUES (7, 1, 'friend', 919800000000, 'A Friend', 0)")   # as an old login kept them
        conn.commit()
        conn.close()
        client = telegram._client(settings, login=True)
        self.assertFalse(client.session.save_entities)
        client.session.close()
        conn = sqlite3.connect(telegram.session_path())
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0], 0)
        conn.close()


class PromptFilesTest(unittest.TestCase):
    """The prompts and schemas in budgy/prompts/ are edited by hand; catch what would break."""

    def test_voice_schema_kinds_match_the_code(self):
        kind = prompts.schema("voice")["properties"]["spends"]["items"]["properties"]["kind"]
        self.assertEqual(kind["enum"], list(voice.KINDS))

    def test_every_placeholder_is_filled(self):
        note = {"sent_at": "2026-12-01T13:05:00", "text": "lunch 120"}
        ctx = {"accounts": [(1, "Cash")], "owner": {1: 1}, "people": {}, "usual": [], "debtors": [],
               "categories": {"expense": [(1, "Food", 1)], "income": []}}
        for text in (voice.prompt(ctx, note), bonds.prompt("2026-12-02", ["Wint"])):
            self.assertNotRegex(text, r"\{\w+\}")
            self.assertNotIn("\n#", text)
        self.assertIn('"""lunch 120"""', voice.prompt(ctx, note))
        self.assertNotRegex(voice.prompt(ctx, note), r"(?m)^\[\w+\]")      # conditional marks never sent

    def test_past_entries_teach_the_model(self):
        """Recent filings go in grouped by category, the sender's own first, each note once at
        its latest category; a note that only names its category is left out unless it has tags."""
        past = [{"note": "tea", "category": "Tiffin", "person_id": 2, "tags": ["snacks"]},
                {"note": "Poha", "category": "Lunch", "person_id": 1, "tags": []},
                {"note": "poha", "category": "Tiffin", "person_id": 1, "tags": []},          # older: fixed since
                {"note": "Commute back home", "category": "Commute", "person_id": 1, "tags": []},
                {"note": "Commute to office", "category": "Commute", "person_id": 1, "tags": ["auto"]},
                {"note": "Commute back", "category": "Commute", "person_id": 1, "tags": ["auto"]}]
        lines = voice.past_lines({"past": past}, {"id": 2}).splitlines()
        self.assertEqual(lines, ["- Tiffin: tea #snacks", "- Lunch: Poha", "- Commute: Commute to office #auto"])
        ctx = {"accounts": [(1, "Cash")], "owner": {1: 1}, "people": {}, "debtors": [], "tags": ["auto", "snacks"],
               "past": past, "categories": {"expense": [(1, "Food", 1)], "income": []},
               "usual": [{"person_id": 1, "label": "Lunch", "category": "Lunch", "amount_paise": 4000, "account": "Cash"}]}
        text = voice.prompt(ctx, {"sent_at": "2026-12-01T13:05:00", "text": "panipuri 50"})
        self.assertIn("Tags in use: auto, snacks.", text)
        self.assertIn("- Lunch: Poha", text)
        self.assertNotIn("Usual", text)                     # a text that does not say "usual"
        self.assertNotIn("transcript", text)                # a text is not copied back
        self.assertIn("Usual", voice.prompt(ctx, {"sent_at": "2026-12-01T13:05:00", "text": "usual day"}))


class VoiceTest(unittest.TestCase):
    TODAY = date(2026, 11, 14)
    add = BudgyTest.add              # the same fresh database, without running BudgyTest's tests again
    tearDown = BudgyTest.tearDown

    def setUp(self):
        BudgyTest.setUp(self)
        shutil.rmtree(voice.folder(), ignore_errors=True)
        connections.save(None, "gemini", {"api_key": "test-key"})
        self.sent_to_gemini = []
        ai.RETRY_WAITS = (0, 0)

    def gemini(self, spends, transcript="lunch 120 cash", status=200):
        def fetch(url, body, key):
            self.sent_to_gemini.append(body)
            if status != 200:
                return status, json.dumps({"error": {"message": "slow down"}})
            text = json.dumps({"transcript": transcript, "spends": spends})
            return 200, json.dumps({"candidates": [{"content": {"parts": [{"text": text}]}}]})
        return fetch

    def chat(self, messages, replies):
        def exchange(after, answer):
            fresh = [m for m in messages if m["message_id"] > after]
            out = answer(fresh)
            replies.extend(out)
            return fresh, list(range(900, 900 + len(out)))
        return exchange

    def note(self, message_id, text="", audio=b"OggS fake", sent_at="2026-11-13T13:05:00", mime="audio/ogg"):
        return {"message_id": message_id, "sent_at": sent_at, "sender": "You", "sender_key": "me", "text": text,
                "media": audio, "mime": mime if audio else None}

    def test_bill_photo_becomes_an_entry_with_its_bill(self):
        spends = [{"kind": "expense", "amount": 640, "account": "Bank (UPI)", "category": "Grocery", "note": "DMart", "confidence": 0.9}]
        bill = self.note(70, text="gpay", audio=b"\xff\xd8 jpeg", mime="image/jpeg")
        voice.check(self.conn, exchange=self.chat([bill], []), fetch=self.gemini(spends, transcript="DMart 12 Nov 640"), today=self.TODAY)
        parts = self.sent_to_gemini[0]["contents"][0]["parts"]
        self.assertIn("photo of a bill or receipt", parts[0]["text"])
        self.assertIn('Caption: "gpay"', parts[0]["text"])
        self.assertEqual(parts[1]["inline_data"]["mime_type"], "image/jpeg")
        n = voice.listing(self.conn)["waiting"][0]
        self.assertEqual((n["bill"], n["voice"]), (True, False))
        self.assertEqual([b["id"] for b in voice.bills(self.conn)], [n["id"]])
        voice.approve(self.conn, n["id"], {"index": 0}, today=self.TODAY)
        txn = voice.listing(self.conn)["history"][0]["entries"][0]
        [doc] = documents.for_entry(self.conn, txn["id"])
        self.assertEqual((doc["title"], doc["filename"]), ("DMart", "telegram-70.jpg"))
        self.assertEqual(documents.read_file(self.conn, doc["id"])[2], b"\xff\xd8 jpeg")
        self.assertEqual(voice.bills(self.conn), [])

    def test_bill_from_the_chat_attached_by_hand(self):
        spends = [{"kind": "expense", "amount": 640, "account": "Bank (UPI)", "category": "Grocery", "confidence": 0.9}]
        bill = self.note(71, audio=b"%PDF bill", mime="application/pdf")
        voice.check(self.conn, exchange=self.chat([bill], []), fetch=self.gemini(spends), today=self.TODAY)
        self.assertIn("PDF of a bill", self.sent_to_gemini[0]["contents"][0]["parts"][0]["text"])
        [b] = voice.bills(self.conn)
        t = self.add(640, "Grocery")
        voice.attach(self.conn, b["id"], {"transaction_id": t["id"]}, today=self.TODAY)
        self.assertEqual([d["filename"] for d in documents.for_entry(self.conn, t["id"])], ["telegram-71.pdf"])
        # The note is dealt with: what Gemini proposed is dropped, so it is not logged twice.
        self.assertEqual((voice.listing(self.conn)["waiting"], voice.bills(self.conn)), ([], []))
        self.assertIsNone(voice.attach(self.conn, 999, {"transaction_id": t["id"]}))

    def test_note_to_approved_entry(self):
        replies = []
        spends = [{"kind": "expense", "amount": 120, "account": "cash", "category": "Lunch", "note": "canteen", "confidence": 0.9},
                  {"kind": "expense", "amount": 30, "account": "paytm", "category": "Tiffin", "confidence": 0.9, "days_ago": 1}]
        r = voice.check(self.conn, exchange=self.chat([self.note(10)], replies), fetch=self.gemini(spends), today=self.TODAY)
        self.assertEqual((r["received"], r["read"]), (1, 1))
        # The audio went to Gemini with the household's names; the log keeps the request without the audio.
        sent = self.sent_to_gemini[0]["contents"][0]["parts"]
        self.assertIn("Cash", sent[0]["text"])
        self.assertEqual(sent[1]["inline_data"]["mime_type"], "audio/ogg")
        n = voice.listing(self.conn)["waiting"][0]
        self.assertNotIn("OggS", n["request"])
        self.assertNotIn("test-key", n["request"])
        self.assertIn("canteen", n["response"])
        self.assertEqual(n["transcript"], "lunch 120 cash")
        first, second = n["proposals"]
        self.assertEqual((first["account_id"], first["category_id"], first["day"], first["problems"]),
                         (self.acc["Cash"], self.cat["Lunch"], "2026-11-13", []))
        self.assertEqual((second["day"], second["problems"]), ("2026-11-12", ['which account? (heard "paytm")']))
        self.assertEqual(ledger.month_summary(self.conn, 2026, 11, today=self.TODAY)["total_paise"], 0)   # nothing yet

        self.assertEqual(voice.approve(self.conn, n["id"], {"index": "clear"}, today=self.TODAY), {"approved": 1})
        with self.assertRaises(db.ValidationError):        # still needs an account
            voice.approve(self.conn, n["id"], {"index": 1})
        voice.approve(self.conn, n["id"], {"index": 1, "account_id": self.acc["UPI Lite"], "amount": 35}, today=self.TODAY)
        self.assertEqual(ledger.month_summary(self.conn, 2026, 11, today=self.TODAY)["total_paise"], 15500)
        done = voice.listing(self.conn)["history"][0]
        self.assertEqual((done["status"], done["resolved_at"]), ("done", "2026-11-14"))
        self.assertEqual(voice.waiting(self.conn)["count"], 0)

        # Read again later: nothing is fetched twice.
        r = voice.check(self.conn, exchange=self.chat([self.note(10)], replies), fetch=self.gemini(spends), today=self.TODAY)
        self.assertEqual(r["received"], 0)

    def test_note_about_money_owed(self):
        ledger.create_transaction(self.conn, {"amount": 100, "day": "2026-11-01", "kind": "lent",
                                                      "account_id": self.acc["Cash"], "person": "Rohit"})
        spends = [{"kind": "borrowed", "amount": 500, "account": "bank", "person": "rohit bhai", "confidence": 0.9},
                  {"kind": "repaid", "amount": 60, "account": "cash", "person": "Rohit", "confidence": 0.9},
                  {"kind": "repaid", "amount": 600, "account": "cash", "person": "Rohit", "confidence": 0.9},
                  {"kind": "returned", "amount": 50, "account": "cash", "confidence": 0.9},
                  {"kind": "lent", "amount": 50, "account": "cash", "confidence": 0.9}]
        voice.check(self.conn, exchange=self.chat([self.note(30)], []), fetch=self.gemini(spends), today=self.TODAY)
        self.assertIn("lent to or borrowed from before: Rohit.", self.sent_to_gemini[0]["contents"][0]["parts"][0]["text"])
        n = voice.listing(self.conn)["waiting"][0]
        borrowed, repaid, too_much, returned, lent = n["proposals"]
        # A name heard before is written the same way; no category is asked for.
        self.assertEqual((borrowed["person"], borrowed["category_id"], borrowed["problems"]), ("Rohit", None, []))
        # Paying back is matched to what that person still owes.
        self.assertEqual((repaid["person"], repaid["problems"]), ("Rohit", []))
        self.assertEqual(too_much["problems"], ["more than the ₹100 left"])
        self.assertEqual(returned["problems"], ["paid back to whom?"])  # nothing was borrowed before this note
        self.assertEqual(lent["problems"], ["with whom?"])
        voice.approve(self.conn, n["id"], {"index": 0}, today=self.TODAY)
        voice.approve(self.conn, n["id"], {"index": 1}, today=self.TODAY)
        self.assertEqual([(d["kind"], d["left_paise"]) for d in ledger.debts(self.conn)], [("lent", 4000), ("borrowed", 50000)])

    def test_partner_notes_use_their_accounts(self):
        mou = db.add_person(self.conn, {"name": "Mou"})["id"]
        gpay = ledger.add_account(self.conn, {"name": "Mou GPay", "person_id": mou})["id"]
        db.update_person(self.conn, mou, {"name": "Mou", "telegram": "4242"})
        hers = dict(self.note(20), sender="Mou", sender_key="4242")
        mine = self.note(21)
        spends = [{"kind": "expense", "amount": 80, "account": "gpay", "category": "Lunch", "confidence": 0.9},
                  {"kind": "expense", "amount": 40, "account": "", "category": "Tiffin", "confidence": 0.9}]
        voice.check(self.conn, exchange=self.chat([hers, mine], []), fetch=self.gemini(spends), today=self.TODAY)
        her_prompt, my_prompt = (b["contents"][0]["parts"][0]["text"] for b in self.sent_to_gemini)
        self.assertIn("From Mou. Their accounts: Mou GPay.", her_prompt)
        self.assertIn("Other accounts", her_prompt)
        self.assertNotIn("Usual", her_prompt)                           # my usual day is not hers
        self.assertIn("Accounts: Bank (UPI), Cash, UPI Lite, RailOne wallet, Mou GPay.", my_prompt)   # "You" is not linked
        her, me = voice.listing(self.conn)["waiting"]
        # Her "gpay" is her account, and with none named she paid from her only one.
        self.assertEqual([x["account_id"] for x in her["proposals"]], [gpay, gpay])
        self.assertEqual([x["warnings"] for x in her["proposals"]], [[], ["no account said, used Mou GPay (their only one)"]])
        self.assertEqual((her["voice"], her["person"]), (True, "Mou"))
        self.assertEqual([x["account_id"] for x in me["proposals"]], [gpay, None])
        self.assertEqual(voice.senders(self.conn), [{"key": "me", "name": "You (this Telegram account)"},
                                                    {"key": "4242", "name": "Mou"}])
        # A sender belongs to one person: linking it to me takes it from Mou.
        db.update_person(self.conn, self.me, {"name": "Me", "telegram": "4242"})
        self.assertEqual([p["telegram"] for p in db.people(self.conn)], ["4242", None])
        db.update_person(self.conn, self.me, {"name": "Me again"})        # left out: unchanged
        self.assertEqual(db.people(self.conn)[0]["telegram"], "4242")

    def test_phone_popup_message_belongs_to_the_person_it_names(self):
        mou = db.add_person(self.conn, {"name": "Mou Das", "telegram": "4242"})["id"]
        sbi = ledger.add_account(self.conn, {"name": "Mou SBI", "person_id": mou})["id"]
        ledger.add_account(self.conn, {"name": "Mou cash", "kind": "cash", "person_id": mou})
        bot = lambda i, text: dict(self.note(i, text=text, audio=None), sender="Budgy phones", sender_key="777", bot=True)
        spends = [{"kind": "expense", "amount": 80, "account": "SBI", "category": "Lunch", "note": "Lunch", "confidence": 0.9}]
        voice.check(self.conn, exchange=self.chat([bot(60, "mou | 80 | SBI | ABC STORES | Lunch"),
                                                   bot(61, "Nobody | 80 | SBI | ABC STORES | Lunch"),
                                                   dict(bot(62, "lunch 80"), sender="Mou", sender_key="4242", bot=False)], []),
                    fetch=self.gemini(spends), today=self.TODAY)
        phone, unknown, typed = voice.listing(self.conn)["waiting"]
        self.assertEqual([n["person"] for n in (phone, unknown, typed)], ["Mou Das", None, "Mou Das"])
        self.assertEqual((phone["proposals"][0]["account_id"], phone["proposals"][0]["problems"]), (sbi, []))
        prompts_sent = [b["contents"][0]["parts"][0]["text"] for b in self.sent_to_gemini]
        self.assertIn("From Mou Das. Their accounts: Mou SBI, Mou cash.", prompts_sent[0])
        self.assertEqual(["payment popup" in p for p in prompts_sent], [True, False, False])
        self.assertNotIn("Other accounts", prompts_sent[0])
        # A phone never spends from someone else's account; a typed note may name one.
        heard = [{"kind": "expense", "amount": 80, "account": "RailOne wallet", "category": "Lunch", "confidence": 0.9}]
        mine = voice.proposals(heard, self.TODAY, voice.context(self.conn), f"person:{mou}")[0]
        self.assertEqual((mine["account_id"], mine["problems"]), (None, ['which account? (heard "RailOne wallet")']))
        self.assertIsNotNone(voice.proposals(heard, self.TODAY, voice.context(self.conn), "4242")[0]["account_id"])
        # The bot is never offered for linking, even for a message that names nobody.
        self.assertEqual([n["bot"] for n in (phone, unknown, typed)], [False, True, False])
        self.assertEqual([s["key"] for s in voice.senders(self.conn)], ["4242"])
        # A first name two people share names nobody.
        db.add_person(self.conn, {"name": "Mou Sen"})
        self.assertIsNone(voice.phone_key(self.conn, "Mou | 80"))
        self.assertEqual(voice.phone_key(self.conn, "Mou Das | 80"), f"person:{mou}")
        self.assertIsNone(voice.phone_key(self.conn, "lunch 80"))
        lines = "Mou Das\nDate: 2026-12-16 13:52\nCategory: Lunch\nAmount: 80"
        self.assertEqual(voice.phone_key(self.conn, lines), f"person:{mou}")
        self.assertIsNone(voice.phone_key(self.conn, "{me}" + lines[7:]))          # MacroDroid's variable not filled in
        self.assertIsNone(voice.phone_key(self.conn, "Mou Das\nlunch 80"))             # typed by hand: not a popup
        # Removing the person hands their phone's messages over too.
        db.remove_person(self.conn, mou, {"into": self.me})
        self.assertEqual(voice.listing(self.conn)["waiting"][0]["person_id"], self.me)

    def test_the_apps_voice_notes_and_bills(self):
        mou = db.add_person(self.conn, {"name": "Mou Das"})["id"]
        sbi = ledger.add_account(self.conn, {"name": "Mou SBI", "person_id": mou})["id"]
        spends = [{"kind": "expense", "amount": 150, "account": "SBI", "category": "Lunch", "note": "Lunch", "confidence": 0.9}]
        made = self.TODAY - timedelta(days=2)
        say = lambda what, more="": f"Mou Das\nDate: {made} 13:05:09\nSent: {what}\n{more}".strip()
        def post(i, text, mime, **more):
            return {**self.note(i, text=text, audio=b"bytes"), "mime": mime, "sender": "Budgy phones", "sender_key": "777", "bot": True, **more}
        voice.check(self.conn, exchange=self.chat([
            post(70, say("voice note", "Amount: 150\nPaid to: ABC STORES"), "audio/ogg"), post(71, say("bill"), "image/jpeg"),
            post(72, say("bill"), "image/jpeg", bot=False)], []), fetch=self.gemini(spends), today=self.TODAY)
        spoken, bill, other = voice.listing(self.conn)["waiting"]
        self.assertEqual([n["person"] for n in (spoken, bill, other)], ["Mou Das", "Mou Das", None])
        self.assertEqual([(n["voice"], n["bill"], n["text"]) for n in (spoken, bill)],
                         [(True, False, "Amount: 150; Paid to: ABC STORES"), (False, True, "")])
        # The day it was made, not the day the phone found internet.
        self.assertEqual((spoken["sent_at"], spoken["proposals"][0]["day"], spoken["proposals"][0]["account_id"]),
                         (f"{made}T13:05:09", made.isoformat(), sbi))
        sent = [b["contents"][0]["parts"][0]["text"] for b in self.sent_to_gemini]
        self.assertIn('The phone adds: "Amount: 150; Paid to: ABC STORES"', sent[0])
        self.assertNotIn("payment popup", sent[0])
        self.assertNotIn("Caption", sent[1])
        self.assertNotIn("Mou Das\n", sent[0] + sent[1])

    def test_the_chat_is_checked_as_the_server_starts(self):
        from unittest import mock
        from budgy import server
        done = []
        def sleep(seconds):
            done.append(seconds)
            if len(done) == 4:
                raise KeyboardInterrupt
        with mock.patch.object(server.time, "sleep", sleep), mock.patch.object(telegram, "problem", lambda: None), \
                mock.patch.object(voice, "polling", False), mock.patch.object(voice, "check", lambda conn: done.append("check")):
            with self.assertRaises(KeyboardInterrupt):
                server._poll()
        self.assertEqual(done, ["check", 30, "check", 300])

    def test_phone_share_and_tags_decide_the_entries(self):
        # What a small local model made of them: the split not split, a pay-back the wrong way, the Share line as tags.
        head = "Me\nDate: 2026-12-19 13:10\n"
        said = lambda kind="expense", amount=300, **more: [{"kind": kind, "amount": amount, "category": "Lunch", "note": "Zomato",
                                                             "tags": ["lent to Rahul"], "confidence": 0.4, "days_ago": 1, **more}]
        got = voice.phone_spends(head + "Category: Lunch\nAmount: 300\nAccount: SBI\nTags: office, trip\nShare: split with Rahul, their part 120", said())
        self.assertEqual([(s["kind"], s["amount"], s.get("category"), s.get("person"), s["tags"], s["account"], s["days_ago"]) for s in got],
                         [("expense", 180, "Lunch", None, ["office", "trip"], "SBI", 1), ("lent", 120, None, "Rahul", ["office", "trip"], "SBI", 1)])
        self.assertEqual(got[0]["confidence"], 1.0)                                    # picked on the form
        back = voice.phone_spends(head + "Category: \nAmount: 100\nAccount: SBI\nShare: paid Riya back", said("repaid", 100, person="Riya"))
        self.assertEqual([(s["kind"], s["amount"], s["person"], s["tags"]) for s in back], [("returned", 100, "Riya", [])])
        got_back = voice.phone_spends(head + "Category: \nAmount: 50\nAccount: SBI\nShare: Rahul paid me back", said())
        self.assertEqual([(s["kind"], s["person"]) for s in got_back], [("repaid", "Rahul")])
        dinner = voice.phone_spends(head + "Category: Dinner\nAmount: 180\nAccount: Cash\nShare: borrowed from Riya", said("borrowed", 180))
        self.assertEqual([(s["kind"], s["amount"], s.get("category")) for s in dinner], [("borrowed", 180, None), ("expense", 180, "Dinner")])
        cash = voice.phone_spends(head + "Category: \nAmount: 500\nAccount: Cash\nShare: borrowed from Riya", said())
        self.assertEqual([s["kind"] for s in cash], ["borrowed"])
        # A voice note's amount may be only the phone's guess (Heard): the one the laptop made out counts.
        spoken = voice.phone_spends("Me\nSent: voice note\nHeard: 30\nShare: lent to Rahul", said())
        self.assertEqual([(s["kind"], s["amount"], s["person"]) for s in spoken], [("lent", 300, "Rahul")])
        # Tags alone set the tags; a popup with neither line (an older page) is left as read.
        self.assertEqual(voice.phone_spends(head + "Category: Lunch\nAmount: 300\nTags: office", said())[0]["tags"], ["office"])
        self.assertEqual(voice.phone_spends(head + "Category: Lunch\nAmount: 300", said()), said())

    def test_phone_form_is_built_from_the_person(self):
        telegram.session_path().unlink(missing_ok=True)
        with self.assertRaisesRegex(db.ValidationError, "group"):
            phone.form(self.conn, self.me)                                # no group to post to yet
        telegram.session_path().write_bytes(b"")
        self.addCleanup(telegram.session_path().unlink, missing_ok=True)
        connections.save(None, "telegram", {"api_id": "1", "api_hash": "hash-s3cret"})
        connections.put("telegram", chat_id=-55, chat_title="Budgy")
        self.addCleanup(connections.clear, None, "telegram")
        d = phone.details(self.conn, self.me)
        self.assertEqual((d["chat"], d["accounts"]), ("-55", [a["name"] for a in ledger.accounts(self.conn)]))
        self.assertNotIn("Fixed costs", d["kinds"])
        items = usual.listing(self.conn, self.me)
        everyday = [c for c in ledger.categories(self.conn, self.me) if c["kind"] == "expense" and not c["fixed"]]
        self.assertEqual(d["kinds"], [c["name"] for c in everyday])
        ledger.reorder_categories(self.conn, {"ids": [c["id"] for c in reversed(everyday)]})   # the order set in Prefs
        self.assertEqual(phone.details(self.conn, self.me)["kinds"], [c["name"] for c in reversed(everyday)])
        self.assertEqual(d["usual"][0]["amount"], items[0]["amount_paise"] / 100)
        # Suggestions baked into the page: their tags, most used first, and names money was owed with.
        ledger.create_transaction(self.conn, {"kind": "lent", "amount": "50", "person": "Rahul", "account_id": ledger.accounts(self.conn)[0]["id"], "day": "2026-12-01"})
        for tag in ("office", "office, trip", "trip, office"):
            ledger.create_transaction(self.conn, {"kind": "expense", "amount": "20", "tags": tag, "account_id": ledger.accounts(self.conn)[0]["id"],
                                               "category_id": everyday[0]["id"], "day": "2026-12-01"})
        d = phone.details(self.conn, self.me)
        self.assertEqual((d["tags"][:2], d["people"]), (["office", "trip"], ["Rahul"]))
        self.assertEqual(d["open"], {"lent": [{"name": "Rahul", "left": 50.0}], "borrowed": []})   # what Got back pairs with
        html = phone.form(self.conn, self.me)["html"]
        code = base64.b64decode(re.search(r'id="code">(.*?)</script>', html, re.S)[1]).decode()
        self.assertIn('"chat": "-55"', code)
        self.assertNotIn("DETAILS", code)
        self.assertIn(phone.LOGO.read_text().strip(), html)
        self.assertNotIn("s3cret", html + code)
        # Nothing MacroDroid would rewrite but its own variable; the bot's token is pasted in on the phone.
        self.assertEqual(set(re.findall(r"[{\[]\w[\w=]*[}\]]", html)), {"{v=alert}"})
        self.assertIn('<meta name="bot-token" content="PASTE-THE-BOT-TOKEN-HERE">', html)
        self.assertFalse(phone.form(self.conn, self.me, copy=True)["token"])   # none saved: the slot stays
        # A saved bot token goes into the copied page only, never the preview, nor in status.
        bot = "1234567890:AAH" + "x" * 32
        connections.save(None, "bot", {"token": bot})
        self.addCleanup(connections.clear, None, "bot")
        self.assertNotIn(bot, str(connections.status()))
        self.assertNotIn(bot, phone.form(self.conn, self.me)["html"])
        copied = phone.form(self.conn, self.me, copy=True)
        self.assertTrue(copied["token"])
        self.assertIn(f'<meta name="bot-token" content="{bot}">', copied["html"])
        self.assertEqual(set(re.findall(r"[{\[]\w[\w=]*[}\]]", copied["html"])), {"{v=alert}"})
        connections.save(None, "bot", {"token": 'x" onload="evil'})
        with self.assertRaisesRegex(db.ValidationError, "does not look like"):
            phone.form(self.conn, self.me, copy=True)
        self.assertNotIn("\\", html)
        with self.assertRaisesRegex(db.ValidationError, "whose phone"):
            phone.form(self.conn, None)
        ledger.add_account(self.conn, {"name": "Odd {word} </script>", "person_id": self.me})
        self.assertNotIn("{word}", phone.form(self.conn, self.me)["html"])

    def test_pushing_the_form_to_a_phone(self):
        from unittest import mock
        telegram.session_path().write_bytes(b"")
        self.addCleanup(telegram.session_path().unlink, missing_ok=True)
        connections.put("telegram", chat_id=-55, chat_title="Budgy")
        self.addCleanup(connections.clear, None, "telegram")
        self.addCleanup(connections.clear, None, phone.LINKS)
        with self.assertRaisesRegex(db.ValidationError, "not seen this phone"):
            phone.push(self.conn, self.me)
        # Sync to phone's sheet waits all the same: its QR may be scanned instead.
        self.assertEqual(phone.push(self.conn, self.me, wait=0, scan=True)["said"], "Not scanned yet.")
        for bad in ("8.8.8.8", "192.168.1.5/x", "a b"):
            with self.subTest(bad=bad), self.assertRaises(db.ValidationError):
                phone.set_address(self.conn, self.me, {"address": bad})
        with mock.patch.object(phone, "lan_address", lambda: "192.168.1.9"):
            key = phone.link(self.conn, self.me)["url"].rsplit("/", 1)[1]
        # Its first fetch (the QR) tells Budgy where the phone is; nothing needs typing.
        phone.pulled(self.conn, key, seen="192.168.1.23")
        phone.pulled(self.conn, key, seen="8.8.8.8")          # never somewhere outside the home
        self.assertEqual(phone.phones(self.conn)[self.me]["seen"], "192.168.1.23")
        # Asked for is not had: only a phone that got all of it counts.
        self.assertFalse(phone.push(self.conn, self.me, fetch=lambda url, timeout: phone.pulled(db.connect(), key), wait=0)["ok"])
        called = []

        def fetch_form():
            conn = db.connect()
            phone.received(conn, key, phone.pulled(conn, key, seen="192.168.1.23"))

        def phone_fetches(url, timeout):              # the phone answers, and its macro fetches the form
            called.append(url)
            fetch_form()
        r = phone.push(self.conn, self.me, fetch=phone_fetches, wait=2)
        self.assertEqual((r["ok"], r["by"], called), (True, "app", ["http://192.168.1.23:8768/budgy-update"]))   # no link in it
        # Budgy's app first; a phone without it has MacroDroid.
        called.clear()

        def only_macrodroid(url, timeout):
            if ":8768" in url:
                called.append(url)
                raise OSError("refused")
            phone_fetches(url, timeout)
        r = phone.push(self.conn, self.me, fetch=only_macrodroid, wait=2)
        self.assertEqual((r["ok"], r["by"]), (True, "other"))      # so Prefs can say Budgy's app did not get it
        self.assertEqual(called, ["http://192.168.1.23:8768/budgy-update", "http://192.168.1.23:8080/budgy-update"])
        # A typed address (a name the router knows, here an address) is tried first, the seen one after.
        phone.set_address(self.conn, self.me, {"address": "http://192.168.1.40:8090/"})
        called.clear()

        def first_away(url, timeout):
            called.append(url)
            if "1.40" in url:
                raise OSError("no route")
            phone_fetches(url, timeout)
        self.assertTrue(phone.push(self.conn, self.me, fetch=first_away, wait=2)["ok"])
        self.assertEqual(called[:2], ["http://192.168.1.40:8768/budgy-update", "http://192.168.1.40:8090/budgy-update"])
        phone.set_address(self.conn, self.me, {"address": ""})
        import threading
        later = threading.Timer(0.2, fetch_form)   # scanned meanwhile
        later.start()
        self.assertTrue(phone.push(self.conn, self.me, fetch=lambda url, timeout: None, wait=3, scan=True)["ok"])
        later.join()
        self.assertTrue(phone.phones(self.conn)[self.me]["last"]["ok"])
        called.clear()
        self.assertEqual(phone.push_changed(self.conn, fetch=phone_fetches, wait=2), {})   # nothing changed: not sent,
        self.assertEqual(called, ["http://192.168.1.23:8768/budgy-update"])                # only rung, for fresh figures
        ledger.add_category(self.conn, {"name": "Snacks", "kind": "expense", "person_id": self.me})
        self.assertTrue(phone.push_changed(self.conn, fetch=phone_fetches, wait=2)[self.me]["ok"])

        def asleep(url, timeout):
            raise OSError("timed out")
        ledger.add_category(self.conn, {"name": "Chai", "kind": "expense", "person_id": self.me})
        r = phone.push_changed(self.conn, fetch=asleep, wait=0)[self.me]
        self.assertEqual(r["ok"], False)
        self.assertIn("did not answer", r["said"])
        self.assertIn("did not fetch", phone.push(self.conn, self.me, fetch=lambda url, timeout: None, wait=0)["said"])

    def test_the_app_is_told_today(self):
        import hashlib
        from unittest import mock
        from budgy import income, reminders
        self.addCleanup(connections.clear, None, phone.LINKS)
        key = phone._key(self.me)
        mou = db.add_person(self.conn, {"name": "Mou"})["id"]
        hers = ledger.add_account(self.conn, {"name": "Mou SBI", "person_id": mou})["id"]
        lunch = next(c["id"] for c in ledger.categories(self.conn, mou) if c["name"] == "Lunch")
        self.add(100, day=self.TODAY.isoformat())
        self.add(900, day=self.TODAY.isoformat(), account_id=hers, category_id=lunch)
        text = lambda i, words: dict(self.note(i, text=words, audio=None), sender="Budgy phones", sender_key="777", bot=True)
        said = ["Me\nAmount: 80", "Me\nAmount: 90", "Me\nAmount: 70"]
        spends = [{"kind": "expense", "amount": 80, "account": "Bank (UPI)", "category": "Lunch", "note": "Lunch", "confidence": 0.9}]
        db.update_person(self.conn, self.me, {"name": "Me"})
        voice.check(self.conn, exchange=self.chat([text(80 + i, w) for i, w in enumerate(said)], []), fetch=self.gemini(spends), today=self.TODAY)
        notes = voice.listing(self.conn)["waiting"]
        self.assertEqual(len(notes), 3)
        voice.approve(self.conn, notes[0]["id"], {"index": 0}, today=self.TODAY)
        voice.reject(self.conn, notes[1]["id"], {}, today=self.TODAY)
        reminders.add(self.conn, {"title": "Pay the maid", "repeat": "month", "days": [self.TODAY.day], "person_id": None})
        with mock.patch.object(phone, "tailscale_address", lambda: None):
            got = phone.glance(self.conn, key, seen="192.168.1.23", today=self.TODAY)
            self.assertIsNone(phone.glance(self.conn, "x" * 32))
        plan = income.plan(self.conn, self.TODAY.year, self.TODAY.month, who=self.me, today=self.TODAY)
        self.assertEqual(got["spent_today_paise"], plan["spent_today_paise"])
        self.assertNotIn("Mou", str(got))                         # only their own money
        self.assertNotIn(90000, [e["amount_paise"] for e in got["entries"]])
        self.assertIsNone(got["plan"])                            # no income yet: no daily figure made up
        self.assertEqual(got["notes"], [[hashlib.sha256(w.encode()).hexdigest()[:16], *s] for w, s in
                                        zip(said, (["counted"], ["dropped"], ["waiting", 8000, -8000]))])   # what it was read as
        self.assertIn("Pay the maid", [r["title"] for r in got["reminders"]])
        # Figures over the open Wi-Fi: only the reminders, the day's limit and where to ask instead, when Tailscale is there to encrypt them.
        with mock.patch.object(phone, "tailscale_address", lambda: "100.64.0.9"):
            bare = {"tailscale": "100.64.0.9:8767", "day": self.TODAY.isoformat(), "form": None, "limit_paise": None, "reminders": got["reminders"]}
            self.assertEqual(phone.glance(self.conn, key, seen="192.168.1.23", today=self.TODAY), bare)
            income.set_income(self.conn, {"person_id": self.me, "amount": "60000", "payday": 1, "effective_from": f"{self.TODAY:%Y-%m}"})
            plan = income.plan(self.conn, self.TODAY.year, self.TODAY.month, who=self.me, today=self.TODAY)
            self.assertGreater(plan["today_paise"], 0)
            now = phone.glance(self.conn, key, seen="192.168.1.23", today=self.TODAY)
            self.assertEqual({**now, "reminders": None}, {**bare, "limit_paise": plan["today_paise"], "reminders": None})
            self.assertIn("notes", phone.glance(self.conn, key, seen="100.64.0.7", today=self.TODAY))

    def test_phone_update_link_serves_only_the_form(self):
        import threading
        import urllib.error
        import urllib.request
        from http.server import ThreadingHTTPServer
        from unittest import mock
        from budgy import server
        telegram.session_path().write_bytes(b"")
        self.addCleanup(telegram.session_path().unlink, missing_ok=True)
        connections.put("telegram", chat_id=-55, chat_title="Budgy")
        self.addCleanup(connections.clear, None, "telegram")
        self.addCleanup(connections.clear, None, phone.LINKS)
        bot = "1234567890:AAH" + "x" * 32
        connections.save(None, "bot", {"token": bot})
        self.addCleanup(connections.clear, None, "bot")
        with mock.patch.object(phone, "lan_address", lambda: "192.168.1.9"):
            url = phone.link(self.conn, self.me)["url"]
            self.assertEqual(url, phone.link(self.conn, self.me)["url"])      # the same link every time
            with mock.patch.object(phone, "tailscale_address", lambda: None):
                self.assertNotIn("away", phone.sync(self.conn, self.me)["scan"])
            with mock.patch.object(phone, "tailscale_address", lambda: "100.64.0.9"):
                sync = phone.sync(self.conn, self.me)
        # The QR hands the link to MacroDroid's own server on the phone, and the macro's check takes it.
        from urllib.parse import parse_qs, urlparse
        scan = urlparse(sync["scan"])
        self.assertEqual((scan.netloc, scan.path, parse_qs(scan.query)["link"]), ("localhost:8080", "/budgy-update", [url]))
        self.assertEqual(parse_qs(scan.query)["away"], ["100.64.0.9:8767"])     # Budgy's own app: from anywhere
        self.assertRegex(url, sync["safe"])
        self.assertNotRegex("http://evil.example:8767/phone/abc", sync["safe"])
        self.assertTrue(sync["svg"].startswith("<svg viewBox"))
        self.assertTrue(url.startswith(f"http://192.168.1.9:{phone.LINK_PORT}/phone/"))
        key = url.rsplit("/", 1)[1]
        self.assertNotIn(key, str(connections.status()))
        page = phone.pulled(self.conn, key)
        self.assertTrue(page.startswith(phone.MARK))
        html = base64.b64decode(page[len(phone.MARK):]).decode()
        self.assertIn(bot, html)
        self.assertIn("{v=alert}", html)
        self.assertIsNone(phone.pulled(self.conn, "x" * 32))
        # The loader holds nothing MacroDroid would rewrite but its two variables.
        self.assertEqual(set(re.findall(r"[{\[]\w[\w=]*[}\]]", phone.SCENE_LOADER)), {"{v=budgy_page}", "{v=alert}"})
        # The Wi-Fi port answers the link and nothing else.
        port = ThreadingHTTPServer(("127.0.0.1", 0), server.PhoneHandler)
        threading.Thread(target=port.serve_forever, daemon=True).start()
        self.addCleanup(port.server_close)
        self.addCleanup(port.shutdown)
        base = f"http://127.0.0.1:{port.server_address[1]}"
        got = phone._event(self.me)
        got.clear()
        with urllib.request.urlopen(f"{base}/phone/{key}") as r:
            self.assertEqual(r.read().decode(), page)
        self.assertTrue(got.wait(3))
        # A phone whose network drops in the middle has not got it.
        got.clear()
        with socket.create_connection(port.server_address) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))      # gone without a goodbye
            s.sendall(f"GET /phone/{key} HTTP/1.0\r\n\r\n".encode())
            s.recv(100)
        self.assertFalse(got.wait(1))
        with mock.patch.object(phone, "tailscale_address", lambda: None), urllib.request.urlopen(f"{base}/phone/{key}/today") as r:
            self.assertEqual(json.loads(r.read())["reminders"], phone.glance(self.conn, key)["reminders"])
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(f"{base}/phone/{'x' * 32}/today")
        # Configure MacroDroid: the newest export in data/<db>-content, its form scene given the loader.
        with self.assertRaisesRegex(db.ValidationError, "as Budgy.mdr"):
            phone.mdr()
        folder = db.sibling_path(phone.CONTENT)
        folder.mkdir()
        self.addCleanup(shutil.rmtree, folder)
        export = {"macroList": [{"m_name": "Budgy-Update"}], "sharedScenes": [{"sceneDescription": {
            "sceneConfig": {"name": "Budgy form"}, "itemList": {"items": [{"sceneWebViewConfig": {"contentType": "HTML", "url": "old"}}]}}}]}
        (folder / "Budgy.mdr").write_text(json.dumps(export))
        made = json.loads(phone.mdr())
        self.assertEqual(made["sharedScenes"][0]["sceneDescription"]["itemList"]["items"][0]["sceneWebViewConfig"]["url"], phone.SCENE_LOADER)
        self.assertEqual(made["sharedScenes"][0]["sceneDescription"]["sceneConfig"]["backgroundColor"], -14539218)   # #22262e
        self.assertEqual(made["macroList"], export["macroList"])
        with mock.patch.object(phone, "lan_address", lambda: "192.168.1.9"):
            setup = phone.setup_sync("Budgy.mdr")
            project = phone.setup_sync("Budgy.prj.xml")
            with self.assertRaises(db.ValidationError):
                phone.setup_sync("budgy.db")
        self.assertRegex(setup["url"], rf"^http://192\.168\.1\.9:{phone.LINK_PORT}/setup/[\w-]+/Budgy\.mdr$")
        self.assertIsNone(phone.pulled(self.conn, setup["url"].split("/")[-2]))   # each link opens only its own
        with urllib.request.urlopen(base + setup["url"].split(str(phone.LINK_PORT))[1]) as r:
            self.assertEqual((r.read(), r.headers["Content-Disposition"]), (phone.mdr(), 'attachment; filename="Budgy.mdr"'))
        with urllib.request.urlopen(base + project["url"].split(str(phone.LINK_PORT))[1]) as r:
            self.assertEqual((r.read(), r.headers["Content-Disposition"]), (tasker.project(), 'attachment; filename="Budgy.prj.xml"'))
        mdr_key = setup["url"].split("/")[-2]
        for path in ("/phone/" + "x" * 32, "/api/meta", "/", "/index.html", f"/setup/{key}/Budgy.mdr", f"/setup/{key}/Budgy.prj.xml", f"/setup/{mdr_key}/Budgy.db", f"/mdr/{mdr_key}/Budgy.mdr"):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(base + path)
            self.assertEqual(caught.exception.code, 404, path)

    def test_the_tasker_project(self):
        import xml.etree.ElementTree as ET
        root = ET.fromstring(tasker.project())
        project = root.find("Project")
        tasks = {t.find("id").text: t.find("nme").text for t in root.iter("Task")}
        profiles = {p.find("id").text: p for p in root.iter("Profile")}
        # Everything the project names is in the file, and every task it starts or performs is there: Tasker refuses it otherwise.
        self.assertEqual(set(project.find("tids").text.split(",")), set(tasks))
        self.assertEqual(set(project.find("pids").text.split(",")), set(profiles))
        self.assertEqual([s.find("nme").text for s in root.iter("Scene")], [project.find("scenes").text])
        for p in profiles.values():
            self.assertTrue([m for m in ("mid0", "mid1") if p.find(m) is not None and p.find(m).text in tasks])
        for a in root.iter("Action"):
            if a.find("code").text == "130":
                self.assertIn(a.find("Str").text, tasks.values())
        # It answers where the QR, the pushes and the form's own closing call.
        called = {e.find("Str[@sr='arg3']").text for e in root.iter("Event") if e.find("code").text == "2089"}
        self.assertEqual(called, {"/budgy-update*", "/budgy-close"})
        self.assertIn(f"localhost:{phone.PHONE_PORT}/budgy-update?", phone.SYNC)
        self.assertIn(f"http://localhost:{phone.PHONE_PORT}/budgy-close", phone.TEMPLATE.read_text())
        self.assertIn(phone.SAFE_LINK % phone.LINK_PORT, [c.find("rhs").text for c in root.iter("Condition")])
        # Payments, and what only mentions one.
        for text, pays in (("A/C X1234 debited by 120.00 trf to RAMESH", True), ("Rs 40 paid to METRO", True),
                           ("123456 is your OTP for 500.00 paid to SWIGGY", False), ("Rs 200 received from ASHA", False),
                           ("NACH debit of Rs 5000 paid", False)):
            self.assertEqual(bool(re.match(tasker.PAYMENT, text)), pays, text)

    def test_the_apps_newest_version(self):
        said = json.dumps({"code": 11, "name": "0.10", "file": "Budgy-0.10.apk"}).encode()
        got = phone.app_release(fetch=lambda url: said)
        self.assertEqual((got["name"], got["url"]), ("0.10", phone.APP + "Budgy-0.10.apk"))

        def offline(url):
            raise OSError("no route")
        for broken in (offline, lambda url: b"<html>"):
            with self.assertRaisesRegex(db.ValidationError, "GitHub did not answer"):
                phone.app_release(fetch=broken)

    def test_installing_over_wifi(self):
        class Phone(adb.Adb):
            """A phone that scans and pairs, and an adb that only says so."""
            def __init__(self, says="Success", pairs=True):
                self.says, self.pairs, self.did = says, pairs, []

            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.did.append("closed")

            def _ask(self, *args, timeout=20):
                self.did.append(" ".join(args))
                if args[:2] == ("mdns", "services"):
                    name = re.search(r"S:([^;]+);", self.qr).group(1)
                    return ("List of discovered mdns services\n"
                            f"{name}\t_adb-tls-pairing._tcp\t192.168.1.9:40001\n"
                            "adb-OTHER-x\t_adb-tls-connect._tcp\t192.168.1.8:40009\n"
                            "adb-MINE-y (2)\t_adb-tls-connect._tcp\t192.168.1.9:40002\n")
                if args[0] == "pair":
                    return "Successfully paired to 192.168.1.9:40001 [guid=adb-MINE-y]" if self.pairs else "Failed: Wrong password"
                return {"connect": f"connected to {args[-1]}", "-s": self.says if "install" in args else "device"}[args[0]]

        def install(fake, typed=None):
            job = adb.Job()
            with mock.patch.object(phone, "_qr", lambda text: setattr(fake, "qr", text) or "<svg>"):
                adb._run(job, typed, tool=lambda job: fake, apk=lambda folder: folder / "Budgy.apk")
            return job.status()

        ok = Phone()
        self.assertEqual(install(ok)["state"], "done")
        self.assertRegex(ok.qr, r"^WIFI:T:ADB;S:budgy-\w+;P:\w{12};;$")
        self.assertIn("connect 192.168.1.9:40002", ok.did)                  # its own, under the name "(2)"
        self.assertTrue(all("192.168.1.9:40002" in d for d in ok.did if d.startswith("-s")))
        self.assertIn("adb_wifi_enabled 0", ok.did[-2])
        self.assertEqual(ok.did[-1], "closed")

        typed = adb._typed({"address": "100.64.0.7", "code": "123 456", "pair_port": "37123", "port": "41235"})
        far = Phone()
        self.assertEqual((typed, install(far, typed)["state"]), (("100.64.0.7:37123", "123456", "100.64.0.7:41235"), "done"))
        self.assertNotIn("mdns services", far.did)

        for fake, why in ((Phone(pairs=False), "did not pair"), (Phone("Failure [INSTALL_FAILED_USER_RESTRICTED: x]"), "Install via USB"),
                          (Phone("Failure [INSTALL_FAILED_NEW_ONE]"), "INSTALL_FAILED_NEW_ONE")):
            got = install(fake)
            self.assertEqual(got["state"], "failed")
            self.assertIn(why, got["say"])
            self.assertEqual(fake.did[-1], "closed")

        job = adb.Job()
        job.stop()
        adb._run(job, tool=lambda job: ok, apk=lambda folder: folder / "x")
        self.assertEqual(job.status()["state"], "stopped")

        good = {"address": "192.168.1.9", "code": "123456", "pair_port": "1", "port": "2"}
        for wrong in ({"address": ""}, {"address": "8.8.8.8"}, {"address": "127.0.0.1"}, {"code": "12345"}, {"port": "x"}, {"port": "1"}, {"port": "99999"}):
            with self.assertRaises(db.ValidationError):
                adb._typed(good | wrong)

    def test_the_app_to_install_is_the_one_released(self):
        def github(sha):
            latest = json.dumps({"file": "Budgy-1.apk", "sha256": sha}).encode()
            return lambda url, most: latest if url.endswith("latest.json") else b"the app"
        with tempfile.TemporaryDirectory() as folder:
            file = adb._apk(Path(folder), fetch=github(hashlib.sha256(b"the app").hexdigest()))
            self.assertEqual(file.read_bytes(), b"the app")
            with self.assertRaisesRegex(db.ValidationError, "could not be fetched"):
                adb._apk(Path(folder), fetch=github("0" * 64))

    def test_default_account_fills_in_with_a_warning(self):
        mou = db.add_person(self.conn, {"name": "Mou", "telegram": "4242"})["id"]
        gpay = ledger.add_account(self.conn, {"name": "Mou GPay", "person_id": mou})["id"]
        cash = ledger.add_account(self.conn, {"name": "Mou cash", "kind": "cash", "person_id": mou})["id"]
        with self.assertRaises(db.ValidationError):                       # only one of her own
            db.update_person(self.conn, mou, {"name": "Mou", "default_account_id": self.acc["Cash"]})
        db.update_person(self.conn, mou, {"name": "Mou", "default_account_id": cash})
        text = dict(self.note(40, text="tea 20", audio=None), sender="Mou", sender_key="4242")
        spends = [{"kind": "expense", "amount": 20, "category": "Tiffin", "confidence": 0.9},
                  {"kind": "expense", "amount": 30, "account": "gpay", "category": "Tiffin", "confidence": 0.9},
                  {"kind": "expense", "amount": 40, "account": "paytm", "category": "Tiffin", "confidence": 0.9}]
        voice.check(self.conn, exchange=self.chat([text], []), fetch=self.gemini(spends, transcript="tea 20"), today=self.TODAY)
        n = voice.listing(self.conn)["waiting"][0]
        none_said, named, unknown = n["proposals"]
        self.assertEqual((none_said["account_id"], none_said["problems"], none_said["warnings"]),
                         (cash, [], ["no account said, used Mou cash (default)"]))
        self.assertEqual((named["account_id"], named["warnings"]), (gpay, []))
        self.assertEqual((unknown["account_id"], unknown["warnings"]), (None, []))   # a name not known is asked, not guessed
        # A text message is not a voice note, even though Gemini sends a transcript back; the sender's person is given.
        self.assertEqual((n["voice"], n["person"], n["person_id"]), (False, "Mou", mou))
        # Warned ones are approved with the rest.
        self.assertEqual(voice.approve(self.conn, n["id"], {"index": "clear"}, today=self.TODAY), {"approved": 2})
        # Handed to someone else, or deleted, it is nobody's default any more.
        ledger.update_account(self.conn, cash, {"name": "Mou cash", "kind": "cash", "person_id": self.me})
        self.assertIsNone(db.people(self.conn)[1]["default_account_id"])
        db.update_person(self.conn, mou, {"name": "Mou", "default_account_id": gpay})
        ledger.delete_account(self.conn, gpay, {"entries": "move", "into": self.acc["Cash"]})
        self.assertIsNone(db.people(self.conn)[1]["default_account_id"])

    def test_old_logs_are_cleared_but_entries_stay(self):
        replies = []
        spends = [{"kind": "expense", "amount": 50, "account": "Cash", "category": "Dinner", "confidence": 1}]
        voice.check(self.conn, exchange=self.chat([self.note(11)], replies), fetch=self.gemini(spends), today=self.TODAY)
        n = voice.listing(self.conn)["waiting"][0]
        voice.approve(self.conn, n["id"], {"index": 0}, today=self.TODAY)
        self.assertTrue((voice.folder() / "11.ogg").exists())
        self.assertEqual(voice.clear_old(self.conn, today=date(2026, 12, 13)), 0)   # 29 days on
        self.assertEqual(voice.clear_old(self.conn, today=date(2026, 12, 14)), 1)
        self.assertFalse((voice.folder() / "11.ogg").exists())
        # The voice and Gemini log are gone; the history (what was said, what it became) stays.
        row = voice.listing(self.conn)["history"][0]
        self.assertEqual((row["request"], row["response"], row["audio"]), (None, None, False))
        self.assertEqual(row["transcript"], "lunch 120 cash")
        self.assertEqual([e["amount_paise"] for e in row["entries"]], [5000])
        # A year on, the history goes too, but never the entry.
        self.assertEqual(voice.clear_old(self.conn, today=date(2027, 11, 13)), 0)
        self.assertEqual(voice.clear_old(self.conn, today=date(2027, 11, 14)), 1)
        self.assertEqual(voice.listing(self.conn)["history"], [])
        self.assertEqual(ledger.month_summary(self.conn, 2026, 11, today=self.TODAY)["total_paise"], 5000)
        # Shorter limits in Prefs take effect on the next clear.
        health.set_prefs(self.conn, {"voice_keep_days": 1, "history_keep_days": 7})
        with self.assertRaises(db.ValidationError):
            health.set_prefs(self.conn, {"history_keep_days": 0})

    def test_busy_gemini_is_retried_then_waits(self):
        calls = []
        def busy_then_ok(url, body, key):
            calls.append(1)
            if len(calls) < 3:
                return 503, json.dumps({"error": {"message": "This model is currently experiencing high demand."}})
            return self.gemini([{"kind": "expense", "amount": 40, "account": "Cash", "category": "Tiffin", "confidence": 1}])(url, body, key)
        r = voice.check(self.conn, exchange=self.chat([self.note(50)], []), fetch=busy_then_ok, today=self.TODAY)
        self.assertEqual((r["read"], len(calls)), (1, 3))                # two retries were enough
        always_busy = lambda url, body, key: (503, json.dumps({"error": {"message": "high demand"}}))
        r = voice.check(self.conn, exchange=self.chat([self.note(51)], []), fetch=always_busy, today=self.TODAY)
        self.assertIn("busy", r["message"])
        n = [w for w in voice.listing(self.conn)["waiting"] if w["message_id"] == 51][0]
        self.assertEqual(n["status"], "new")                             # waits for the next check, not failed

    def test_unapproved_notes_are_kept(self):
        voice.check(self.conn, exchange=self.chat([self.note(12)], []), fetch=self.gemini([]), today=self.TODAY)
        self.assertEqual(voice.clear_old(self.conn, today=date(2027, 6, 1)), 0)
        self.assertEqual(voice.waiting(self.conn), {"count": 1, "oldest": "2026-11-13T13:05:00"})
        n = voice.listing(self.conn)["waiting"][0]
        voice.reject(self.conn, n["id"], {}, today=self.TODAY)          # dismissed: now it is dealt with
        self.assertEqual(voice.waiting(self.conn)["count"], 0)
        self.assertEqual(voice.listing(self.conn)["history"], [])         # nothing became an entry

    def test_rate_limit_leaves_the_rest_for_later(self):
        notes = [self.note(20), self.note(21, text="dinner 90", audio=None)]
        r = voice.check(self.conn, exchange=self.chat(notes, []), fetch=self.gemini([], status=429), today=self.TODAY)
        self.assertEqual(r["read"], 0)
        self.assertIn("limit", r["message"])
        self.assertEqual([n["status"] for n in voice.listing(self.conn)["waiting"]], ["new", "new"])
        self.assertEqual(len(self.sent_to_gemini), 1)                    # stopped after the first
        spends = [{"kind": "expense", "amount": 90, "account": "Cash", "category": "Dinner", "confidence": 1}]
        r = voice.check(self.conn, exchange=self.chat(notes, []), fetch=self.gemini(spends), today=self.TODAY)
        self.assertEqual(r["read"], 2)
        self.assertIn('"""dinner 90"""', self.sent_to_gemini[-1]["contents"][0]["parts"][0]["text"])

    def test_commands_are_answered_in_the_chat(self):
        self.add(500, "Grocery", day="2026-10-04", note="big shop")
        self.add(120, "Lunch", day="2026-10-05")
        self.add(9000, "Fixed costs", day="2026-10-06", note="rent")
        replies = []
        cmd = self.note(30, text="/report", audio=None)
        r = voice.check(self.conn, exchange=self.chat([cmd], replies), fetch=self.gemini([]), today=self.TODAY)
        self.assertEqual(r["replies"], 1)
        self.assertTrue(replies[0].startswith("October 2026: ₹620 everyday spending"))
        self.assertIn("Fixed costs: ₹9,000", replies[0])                # its own line, never ranked
        self.assertIn("1. Grocery ₹500", replies[0])
        self.assertNotIn("(rent)", replies[0])
        self.assertIn("(big shop)", replies[0])
        self.assertEqual(self.sent_to_gemini, [])                        # commands never go to Gemini
        # Kept with its reply, but not in History, which lists only what became entries.
        row = self.conn.execute("SELECT kind, reply FROM inbox WHERE message_id = 30").fetchone()
        self.assertEqual((row["kind"], row["reply"]), ("command", replies[0]))
        self.assertEqual(voice.listing(self.conn)["history"], [])
        self.assertIn("/today", voice.answer(self.conn, "/what", self.TODAY))
        self.assertEqual(voice.inr(12345678), "₹1,23,457")
        self.assertEqual(voice.inr(-99900), "-₹999")

    def test_models_routes_and_verify(self):
        listed = {"models": [
            {"name": "models/gemini-2.5-flash", "displayName": "Gemini 2.5 Flash", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-flash-latest", "displayName": "Gemini Flash Latest", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-2.5-flash-preview-tts", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
            {"name": "models/gemma-3-4b-it", "supportedGenerationMethods": ["generateContent"]},
        ]}
        get = lambda url, key: (200, json.dumps(listed))
        self.assertEqual([m["id"] for m in ai.models("gemini", get)["models"]], ["gemini-flash-latest", "gemini-2.5-flash"])
        with self.assertRaises(db.ValidationError):
            ai.models("gemini", lambda url, key: (400, json.dumps({"error": {"message": "API key not valid"}})))
        # Before routes, the one Gemini model picked is the main route.
        connections.put("gemini", model="gemini-2.5-flash")
        self.assertEqual(ai.routes(), {"primary": {"provider": "gemini", "model": "gemini-2.5-flash"}, "fallback": None})

        # OpenRouter offers only models that hear audio; Groq leaves out its speech and safety models.
        connections.save(None, "openrouter", {"api_key": "or-key"})
        connections.save(None, "groq", {"api_key": "groq-key"})
        router = {"data": [{"id": "google/gemini-2.5-flash", "name": "Gemini 2.5 Flash", "architecture": {"input_modalities": ["text", "audio"]}},
                           {"id": "x/text-only", "architecture": {"input_modalities": ["text"]}}]}
        self.assertEqual([m["id"] for m in ai.models("openrouter", lambda url, key: (200, json.dumps(router)))["models"]],
                         ["google/gemini-2.5-flash"])
        groq = {"data": [{"id": "whisper-large-v3"}, {"id": "llama-3.3-70b-versatile"}, {"id": "meta-llama/llama-guard-4-12b"}]}
        self.assertEqual([m["id"] for m in ai.models("groq", lambda url, key: (200, json.dumps(groq)))["models"]],
                         ["llama-3.3-70b-versatile"])

        ai.set_routes({"primary": {"provider": "gemini", "model": "gemini-3-flash"},
                       "fallback": {"provider": "groq", "model": "llama-3.3-70b-versatile"}})
        self.assertEqual(connections.get("gemini", "api_key"), "test-key")   # keys untouched
        self.assertEqual(ai.routes()["fallback"]["provider"], "groq")
        for bad in ({"primary": {}}, {"primary": {"provider": "nope", "model": "m"}},
                    {"primary": {"provider": "gemini", "model": "../../etc"}}):
            with self.assertRaises(db.ValidationError):
                ai.set_routes(bad)
        self.assertEqual(ai.status()["providers"][0], {"key": "gemini", "name": "Gemini", "ready": True,
                                                       "models_page": ai.PROVIDERS["gemini"]["models_page"]})

        def answers(url, body, key):
            if "groq" in url:
                return 200, json.dumps({"choices": [{"message": {"content": '{"ok": true}'}}]})
            return self.gemini([])(url, body, key)
        r = ai.check(fetch=answers)
        self.assertTrue(r["ok"])
        self.assertIn("Gemini gemini-3-flash answered", r["results"][0]["message"])
        self.assertEqual(self.sent_to_gemini[-1]["generationConfig"]["thinkingConfig"], {"thinkingLevel": "low"})
        r = ai.check(fetch=lambda url, body, key: (429, "{}") if "groq" in url else answers(url, body, key))
        self.assertFalse(r["ok"])
        self.assertIn("limit", r["results"][1]["message"])

    def test_fallback_reads_when_the_main_model_does_not_answer(self):
        connections.save(None, "groq", {"api_key": "groq-key"})
        ai.set_routes({"primary": {"provider": "gemini", "model": "gemini-3-flash"},
                       "fallback": {"provider": "groq", "model": "llama-3.3-70b-versatile"}})
        spends = [{"kind": "expense", "amount": 40, "account": "Cash", "category": "Tiffin", "confidence": 1}]
        sent = []

        def fetch(url, body, key):
            sent.append((url, body, key))
            if "generativelanguage" in url:
                raise ai.ProviderError("Gemini did not answer within 60 s.", stop=True)
            if url.endswith("/audio/transcriptions"):
                return 200, json.dumps({"text": "tiffin chalis rupay cash"})
            return 200, json.dumps({"choices": [{"message": {"content": "```json\n" + json.dumps(
                {"transcript": "tiffin chalis rupay cash", "spends": spends}) + "\n```"}}]})
        r = voice.check(self.conn, exchange=self.chat([self.note(80)], []), fetch=fetch, today=self.TODAY)
        self.assertEqual(r["read"], 1)
        self.assertEqual([u.rsplit("/", 1)[-1] for u, _b, _k in sent],
                         ["gemini-3-flash:generateContent", "transcriptions", "completions"])   # no retries before the fallback
        self.assertEqual(sent[1][1]["file"][1], b"OggS fake")                 # Whisper hears the note as it came
        self.assertEqual(sent[2][2], "groq-key")
        self.assertIn("tiffin chalis rupay cash", sent[2][1]["messages"][0]["content"][0]["text"])
        n = voice.listing(self.conn)["waiting"][0]
        self.assertEqual((n["provider"], n["transcript"]), ("groq:llama-3.3-70b-versatile", "tiffin chalis rupay cash"))
        self.assertEqual(n["proposals"][0]["amount"], 40)

        # A PDF bill skips a route that cannot read one; both down leaves the note for the next check.
        bill = self.note(81, audio=b"%PDF", mime="application/pdf")
        sent.clear()
        r = voice.check(self.conn, exchange=self.chat([bill], []), fetch=fetch, today=self.TODAY)
        self.assertEqual(len(sent), 1)
        self.assertIn("cannot read a PDF", r["message"])
        self.assertEqual([w["status"] for w in voice.listing(self.conn)["waiting"] if w["message_id"] == 81], ["new"])

    def test_sync_answers_soon_and_reads_on(self):
        import threading
        go = threading.Event()
        spends = [{"kind": "expense", "amount": 40, "account": "Cash", "category": "Tiffin", "confidence": 1}]
        slow = lambda url, body, key: (go.wait(5), self.gemini(spends)(url, body, key))[1]
        voice._take(self.conn, [self.note(90)], self.TODAY, {"notes": 0})
        note_id = voice.listing(self.conn)["waiting"][0]["id"]
        r = voice._soon(lambda c: voice.read_waiting(c, slow), 0.2)
        self.assertIsNone(r)                                              # not done yet: Review shows the note
        for _ in range(50):
            if voice.reading.get(note_id):
                break
            go.wait(0.02)
        self.assertEqual(voice.reading[note_id]["with"], f"Gemini {ai.DEFAULT_MODEL}")
        go.set()
        for _ in range(100):
            if not voice.reading:
                break
            threading.Event().wait(0.02)
        self.assertEqual(voice.listing(self.conn)["waiting"][0]["status"], "review")

    def test_request_is_logged_when_gemini_does_not_answer(self):
        def timeout(url, body, key):
            raise voice.ProviderError("Could not reach Gemini (The read operation timed out).", stop=True)
        voice.check(self.conn, exchange=self.chat([self.note(60, text="lunch 80", audio=None)], []), fetch=timeout, today=self.TODAY)
        n = voice.listing(self.conn)["waiting"][0]
        self.assertEqual(n["status"], "new")
        self.assertIn("lunch 80", n["request"])          # what was sent is in the log
        self.assertIsNone(n["response"])

    def test_no_gemini_key_waits(self):
        connections.clear(None, "gemini")
        r = voice.check(self.conn, exchange=self.chat([self.note(40)], []), fetch=self.gemini([]), today=self.TODAY)
        self.assertIn("Gemini API key", r["message"])
        self.assertEqual(voice.listing(self.conn)["waiting"][0]["status"], "new")


if __name__ == "__main__":
    unittest.main()
