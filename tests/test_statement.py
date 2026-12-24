"""Bank statements: reading, pairing with entries, and merging. All made up."""

import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

os.environ.setdefault("BUDGY_DB", os.path.join(tempfile.mkdtemp(), "test.db"))

from budgy import bonds, db, documents, income, ledger, snapshots, statement, wealth  # noqa: E402


def upi(way, ref, name, handle="paytm.abc1", bank="YESB"):
    return f"{'WDL' if way == 'DR' else 'DEP'} TFR\nUPI/{way}/{ref}/{name}/{bank}/{handle}/UPI\n0097691162095 AT 10422\nSOMEWHERE"


def text(rows, opening=1000000, closing=None, first="01-12-2026", last="16-12-2026", account="11111114321"):
    """What pypdfium2 gives for an SBI statement: rows are (day, description, paise)."""
    money = lambda p: f"{p / 100:,.2f}"
    out = ["Home Branch", "99999990001", account, "Statement From : " + first + " to " + last,
           "STATEMENT OF ACCOUNT", " State Bank of India", "Balance"]
    running = opening
    for i, (day, what, paise) in enumerate(rows):
        running += paise
        if i == 2:
            out += ["Page no. 1", "Balance"]
        dr, cr = (money(-paise), "-") if paise < 0 else ("-", money(paise))
        out += [f"{day} {day}", what, f"- {dr}", f"{cr} {money(running)}"]
    dr, cr = [-p for _, _, p in rows if p < 0], [p for _, _, p in rows if p > 0]
    out += ["Statement Summary : x", f"{money(opening)}CR {len(dr)} {len(cr)} {money(sum(dr))} {money(sum(cr))} "
            f"{money(running if closing is None else closing)}CR"]
    return "\n".join(out)


class StatementTest(unittest.TestCase):
    def setUp(self):
        path = db.db_path()
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(f"{path}{suffix}"):
                os.remove(f"{path}{suffix}")
        db.init()
        shutil.rmtree(documents.folder(), ignore_errors=True)
        shutil.rmtree(snapshots.folder(), ignore_errors=True)
        self.conn = db.connect()
        self.acc = {a["name"]: a["id"] for a in ledger.accounts(self.conn)}
        self.cat = {c["name"]: c["id"] for c in ledger.categories(self.conn)}
        self.bank = self.acc["Bank (UPI)"]
        self.me = db.people(self.conn)[0]["id"]
        self.n = 0

    def tearDown(self):
        self.conn.close()

    def add(self, amount, category="Lunch", day="2026-12-02", **extra):
        body = {"amount": amount, "day": day, "kind": "expense", "account_id": self.bank, "category_id": self.cat.get(category)}
        return ledger.create_transaction(self.conn, {**body, **extra})["id"]

    def pay(self, day, name, paise, handle="paytm.abc1"):
        self.n += 1
        return (f"{day:02d}/12/2026", upi("DR" if paise < 0 else "CR", 600000000000 + self.n, name, handle), paise)

    def open(self, rows, **kw):
        sid = statement.start(self.conn, statement.parse(text(rows, **kw)), self.bank)["id"]
        return statement.review(self.conn, sid)

    def balance(self):
        return next(a["balance_paise"] for a in ledger.accounts(self.conn) if a["id"] == self.bank)

    def count(self):
        return self.conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]

    # ---------- reading ----------

    def test_reads_every_row(self):
        p = statement.parse(text([
            ("01/12/2026", "WDL TFR\nUPI/DR/633571373711/Laxmi\nHo/YESB/paytm.s26w/UPI\n0097691162095 AT 10422\nX", -4000),
            ("02/12/2026", "WDL TFR\nUPI/DR/671396571441/ZEPTONO\nW/HDFC/zeptonow.e/UPI\n0097 AT 10422\nX", -48900),
            ("03/12/2026", "ATM WDL ATM CASH\n633520002370 +MUMBAI\nSOMEWHERE", -100000),
            ("07/12/2026", "DEP TFR\nNEFT*YESB0000001*YESME6341\n0012248*ACME TECHNOL\n0099509044300 AT\nX", 4038000),
            ("07/12/2026", "DEP TFR\nCMPIFT/0712260038251/SOME\nBODY 0043141947133 OF ACME\nFINANCE AT 10422", 8300)]))
        self.assertEqual([r["payee"] for r in p["rows"]], ["Laxmi Ho", "ZEPTONOW", "ATM", "ACME TECHNOL", "ACME FINANCE"])
        self.assertEqual([r["ref"] for r in p["rows"]], ["UPI633571373711", "UPI671396571441", "ATM633520002370", "YESME63410012248", ""])
        self.assertEqual((p["first"], p["last"], p["number"], p["closing_paise"]), ("2026-12-01", "2026-12-16", "4321", 1000000 + 4046300 - 152900))

    def test_refuses_what_does_not_add_up(self):
        rows = [self.pay(1, "Shop", -4000), self.pay(2, "Shop", -5000)]
        with self.assertRaisesRegex(db.ValidationError, "balance does not add up"):
            statement.parse(text(rows).replace("- 50.00", "- 51.00"))
        with self.assertRaisesRegex(db.ValidationError, "own totals"):
            statement.parse(text(rows, closing=5))
        with self.assertRaisesRegex(db.ValidationError, "SBI account statement"):
            statement.parse("A letter")

    def test_locked_pdf_asks_for_the_password(self):
        body = {"file": "JVBERi0xLjQ=", "name": "s.pdf", "account_id": self.bank}
        with mock.patch.object(statement, "pdf_text", side_effect=statement.Locked):
            self.assertEqual(statement.open_file(self.conn, body), {"locked": True, "wrong": False})
            self.assertTrue(statement.open_file(self.conn, {**body, "password": "no"})["wrong"])
        with self.assertRaises(db.ValidationError):
            statement.open_file(self.conn, {**body, "file": "aGk="})

    def test_the_pdf_is_kept_with_the_statement(self):
        files = lambda: len(list(documents.folder().iterdir()))
        rows = [self.pay(2, "Canteen", -4000)]
        drop = lambda rows: statement.start(self.conn, statement.parse(text(rows)), self.bank, "SBI.PDF", b"%PDF-1.4 x")["id"]
        sid = drop(rows)
        [doc] = documents.listing(self.conn, fy="all")["documents"]
        self.assertEqual((doc["kind"], doc["title"], doc["day"], doc["person_id"]), ("statement", "Bank (UPI), 1st Dec to 16th Dec'26", "2026-12-16", self.me))
        drop(rows)                                                        # dropped again: the first one goes
        self.assertEqual(files(), 1)
        sid = statement.listing(self.conn)["open"]["id"]
        self.assertTrue(statement.discard(self.conn, sid))
        self.assertEqual(files(), 0)
        sid = drop(rows)
        statement.choose(self.conn, sid, {"rows": {str(statement.review(self.conn, sid)["rows"][0]["id"]): {"do": "skip"}}})
        statement.merge(self.conn, sid)
        kept = statement.listing(self.conn)["history"][0]["document_id"]
        self.assertEqual(documents.read_file(self.conn, kept)[2], b"%PDF-1.4 x")
        self.assertTrue(documents.delete(self.conn, kept))                # the merge stays without it
        self.assertIsNone(statement.listing(self.conn)["history"][0]["document_id"])

    # ---------- pairing ----------

    def test_pairs_conflicts_and_news(self):
        for day in (1, 2, 3):
            self.add(40, "Lunch", f"2026-12-0{day}")
            self.add(60, "Dinner", f"2026-12-0{day}")
        commute = self.add(35, "Commute", "2026-12-04")
        tiffin = self.add(30, "Tiffin", "2026-12-04")
        dinner = self.add(130, "Dinner", "2026-12-05")
        extra = self.add(130, "Dinner", "2026-12-05")
        self.add(30, "Tiffin", "2026-12-06")
        self.add(25, "Tiffin", "2026-12-09")
        v = self.open([r for d in (1, 2, 3) for r in (self.pay(d, "Canteen", -4000), self.pay(d, "SAI REST", -6000, "gpay-1"))]
                      + [self.pay(4, "SNACKS", -3500, "gpay-2"), self.pay(5, "SAI REST", -15000, "gpay-1"),
                         self.pay(6, "SNACKS", -3000, "gpay-2"), self.pay(7, "Canteen", -4000), self.pay(8, "Amazon", -26700, "amazon"),
                         self.pay(9, "SNACKS", -2500, "gpay-2")])
        by = [(r["state"], [t["id"] for t in r["entries"]]) for r in v["rows"]]
        self.assertEqual([s for s, _ in by[:6]], ["matched"] * 6)
        self.assertEqual(by[6], ("conflict", [tiffin]))          # not the commute of the same amount: snacks are tiffin
        self.assertEqual(by[7], ("conflict", [dinner]))
        self.assertEqual(by[8][0], "matched")
        self.assertEqual((by[9][0], v["rows"][9]["choice"]["entry"]["category_id"]), ("new", self.cat["Lunch"]))   # as this payee usually is
        self.assertEqual((by[10][0], v["rows"][10]["choice"]), ("new", None))
        self.assertEqual({t["id"]: t["twin"] for t in v["only"]}, {commute: False, extra: True})
        self.assertEqual([v["rows"][i]["choice"]["do"] for i in (6, 7)], ["bank", "bank"])       # the bank has the last word
        self.assertEqual(v["unresolved"], 1)

    def test_only_the_same_day_is_paired(self):
        self.add(40, "Lunch", "2026-12-01")
        lunch = self.add(40, "Lunch", "2026-12-06")
        v = self.open([self.pay(1, "Canteen", -4000), self.pay(5, "Canteen", -4000), self.pay(12, "Canteen", -4000)])
        _, r, far = v["rows"]
        self.assertEqual((r["state"], r["entries"], r["near"], r["choice"]), ("new", [], lunch, None))   # pointed out, and asked
        self.assertEqual((far["near"], far["choice"]["do"]), (None, "add"))
        self.assertEqual([t["id"] for t in v["only"]], [lunch])
        v = statement.choose(self.conn, v["id"], {"rows": {str(r["id"]): {"do": "bank", "entries": [lunch]}}})
        self.assertEqual((v["rows"][1]["state"], v["only"], v["unresolved"]), ("conflict", [], 0))
        statement.merge(self.conn, v["id"])
        self.assertEqual(ledger.get_transaction(self.conn, lunch)["day"], "2026-12-05")

    def test_keeping_both_gives_each_its_own_line(self):
        dinner = self.add(130, "Dinner", "2026-12-05")
        v = self.open([self.pay(5, "SAI REST", -15000)])
        r = v["rows"][0]
        v = statement.choose(self.conn, v["id"], {"rows": {str(r["id"]): {"do": "add", "entry": {**r["fill"]["entry"], "category_id": self.cat["Dinner"]}}}})
        self.assertEqual((v["rows"][0]["state"], v["rows"][0]["entries"], [t["id"] for t in v["only"]]), ("new", [], [dinner]))

    def test_split_bill_and_two_payments_for_one_entry(self):
        share, lent = self.add(35, "Commute"), self.add(20, kind="lent", person="Deva")
        veg = self.add(45, "Grocery", "2026-12-03")
        v = self.open([self.pay(2, "Auto", -5500), self.pay(3, "Stall", -2000), self.pay(3, "Stall", -1000), self.pay(3, "Stall", -2500)])
        self.assertEqual([{t["id"] for t in r["entries"]} for r in v["rows"]], [{share, lent}, {veg}, set(), {veg}])
        self.assertEqual([r["state"] for r in v["rows"]], ["matched", "matched", "new", "matched"])

    def test_fills_in_cash_household_bond_and_salary(self):
        meera = db.add_person(self.conn, {"name": "Meera"})["id"]
        hers = ledger.add_account(self.conn, {"name": "Her bank", "kind": "bank", "person_id": meera})["id"]
        income.set_income(self.conn, {"person_id": self.me, "label": "Salary", "amount": 37500, "payday": 7, "effective_from": "2026-11"})
        line = income.incomes_for(self.conn, "2026-12", self.me)[0]
        income.set_actual(self.conn, line["id"], {"month": "2026-12", "amount": 37500}, today=db.date(2026, 12, 8))
        v = self.open([("01/12/2026", "ATM WDL ATM CASH\n633520002370 +MUMBAI\nX", -100000), self.pay(2, "MEERA S", -50000, "meera@x"),
                       ("07/12/2026", "DEP TFR\nNEFT*YESB0000001*YESME12*ACME TECHNOL\n0099509044300 AT\nX", 4038000)])
        cash, her, salary = v["rows"]
        self.assertEqual((cash["choice"]["entry"]["kind"], cash["choice"]["entry"]["to_account_id"]), ("transfer", self.acc["Cash"]))
        self.assertEqual(her["choice"]["entry"]["to_account_id"], hers)
        self.assertIsNone(salary["choice"])                      # Plan says another figure: ask
        v = statement.choose(self.conn, v["id"], {"rows": {str(salary["id"]): {"do": "add", "entry": {
            **salary["fill"]["entry"], "category_id": self.cat["Salary"]}}}})
        self.assertEqual(v["unresolved"], 0)
        statement.merge(self.conn, v["id"])
        now = income.incomes_for(self.conn, "2026-12", self.me)[0]
        self.assertEqual((now["actual_paise"], bool(now["transaction_id"])), (4038000, True))
        self.assertEqual(self.balance(), v["closing_paise"])

    def test_a_place_in_wealth_is_not_spending(self):
        wealth.add_place(self.conn, {"name": "Slice Atom", "kind": "bank", "person_id": self.me})
        r = self.open([self.pay(10, "slice sm", -1000000, "sliceaddmo")])["rows"][0]
        self.assertEqual((r["fill"]["entry"]["kind"], r["choice"]), ("to_wealth", None))

    def test_bond_cost_goes_on_the_bond(self):
        place = wealth.add_place(self.conn, {"name": "Wint", "kind": "platform", "person_id": self.me})["id"]
        b = bonds.add(self.conn, {"name": "Acme", "place_id": place, "person_id": self.me, "units": 1, "face": 10000, "invested": 9971.1,
                                  "bought": "2026-12-10", "coupon": 10, "months": 1, "first_payout": "2027-01-10", "period_start": "2026-12-10",
                                  "maturity": "2027-12-10", "parts": [["2027-12-10", 100]], "tds": 10, "account_id": self.bank,
                                  "in_bank_from": "2026-12-10"}, today=db.date(2026, 12, 16))
        v = self.open([self.pay(10, "Wint Wea", -997110, "wint")])
        self.assertEqual(v["rows"][0]["choice"], {"do": "bond", "bond_id": b["id"]})
        statement.merge(self.conn, v["id"])
        entry = self.conn.execute("SELECT t.kind, t.amount_paise, t.source FROM bonds b JOIN transactions t ON t.id = b.purchase_entry_id").fetchone()
        self.assertEqual(tuple(entry), ("to_wealth", 997110, "bond"))

    def bond(self, **extra):
        place = wealth.add_place(self.conn, {"name": "Wint", "kind": "platform", "person_id": self.me})["id"]
        return bonds.add(self.conn, {"name": "Acme", "place_id": place, "person_id": self.me, "units": 1, "face": 10000, "invested": 9971.1,
                                     "bought": "2026-11-01", "coupon": 10, "months": 1, "first_payout": "2026-12-05", "period_start": "2026-11-05",
                                     "principal": "parts", "parts": [{"day": "2026-12-05", "percent": 50}, {"day": "2027-12-05", "percent": 50}],
                                     "tds": 10, "account_id": self.bank, "in_bank_from": "2026-11-01", **extra}, today=db.date(2026, 12, 16))

    def test_the_banks_figure_corrects_the_bond(self):
        b = self.bond(paid_from=self.bank)
        bonds.payout(self.conn, b["id"], {"due": "2026-12-05", "day": "2026-12-04", "interest": 82.19, "tds": 8.22}, today=db.date(2026, 12, 16))
        v = self.open([self.pay(4, "ACME", 507400, "")], opening=5000000)
        r = v["rows"][0]
        self.assertEqual((r["state"], len(r["entries"]), r["choice"]["do"]), ("conflict", 2, "bank"))      # interest and principal
        ids = r["choice"]["entries"]
        self.assertEqual(v["after_paise"] - v["now_paise"], 507400 - 507397)
        with self.assertRaisesRegex(db.ValidationError, "changed in Wealth"):
            statement.choose(self.conn, v["id"], {"rows": {str(r["id"]): {"do": "edit", "entries": ids[:1], "entry": {}}}})
        statement.merge(self.conn, v["id"])
        p = self.conn.execute("SELECT interest_paise, tds_paise, principal_paise, day FROM bond_payouts").fetchone()
        self.assertEqual(tuple(p), (8222, 822, 500000, "2026-12-04"))
        self.assertEqual(sum(ledger.get_transaction(self.conn, i)["amount_paise"] for i in ids), 507400)
        self.assertEqual(wealth._last_value(self.conn, b["holding_id"]), 500000)
        self.assertTrue(bonds.at_bank(self.conn, *ids))
        self.assertIn(" + ", statement.listing(self.conn)["history"][0]["rows"][0]["was"])

    def test_principal_follows_the_bonds_terms(self):
        b = self.bond()
        bonds.payout(self.conn, b["id"], {"due": "2026-12-05", "day": "2026-12-04", "interest": 82.19, "tds": 8.22}, today=db.date(2026, 12, 16))
        ids = [r[0] for r in self.conn.execute("SELECT id FROM transactions WHERE source = 'bond'")]
        v = self.open([self.pay(4, "ACME", 400000, "")])
        with self.assertRaisesRegex(db.ValidationError, "by its terms"):
            statement.choose(self.conn, v["id"], {"rows": {str(v["rows"][0]["id"]): {"do": "bank", "entries": ids}}})

    def test_the_banks_figure_corrects_a_purchase_and_a_sale(self):
        b = self.bond(paid_from=self.bank, bought="2026-12-01")
        bonds.sell(self.conn, b["id"], "2026-12-03", 990000, today=db.date(2026, 12, 16))
        b = bonds.get(self.conn, b["id"])
        v = self.open([self.pay(2, "Wint Wea", -997200, "wint"), self.pay(3, "ACME", 989900, "")], opening=5000000)
        buy, sale = (str(r["id"]) for r in v["rows"])
        statement.choose(self.conn, v["id"], {"rows": {buy: {"do": "bank", "entries": [b["purchase_entry_id"]]}, sale: {"do": "bank", "entries": [b["sale_entry_id"]]}}})
        statement.merge(self.conn, v["id"])
        now = bonds.get(self.conn, b["id"])
        self.assertEqual((now["invested_paise"], now["bought"], now["sold_paise"], now["purchase_entry_id"]), (997200, "2026-12-02", 989900, b["purchase_entry_id"]))
        self.assertEqual(ledger.get_transaction(self.conn, b["purchase_entry_id"])["day"], "2026-12-02")

    def test_the_banks_figure_corrects_a_fund(self):
        place = wealth.add_place(self.conn, {"name": "Slice", "kind": "bank", "person_id": self.me})["id"]
        fund = wealth.add_holding(self.conn, {"name": "Fund", "place_id": place, "person_id": self.me, "asset_class": "emergency",
                                              "value": 1000, "day": "2026-12-01"})["id"]
        entry = wealth.move(self.conn, {"holding_id": fund, "way": "in", "amount": 500, "day": "2026-12-10", "account_id": self.bank})["transaction_id"]
        v = self.open([self.pay(9, "slice", -45000, "slice")])
        statement.choose(self.conn, v["id"], {"rows": {str(v["rows"][0]["id"]): {"do": "bank", "entries": [entry]}}})
        statement.merge(self.conn, v["id"])
        self.assertEqual([tuple(r) for r in self.conn.execute("SELECT day, value_paise FROM snapshots WHERE holding_id = ? ORDER BY day", (fund,))],
                         [("2026-12-01", 100000), ("2026-12-09", 145000), ("2026-12-10", 145000)])
        ledger.delete_transaction(self.conn, entry)                         # and can still be taken back
        self.assertEqual(wealth._last_value(self.conn, fund), 100000)

    # ---------- choosing and merging ----------

    def test_merge_carries_out_every_choice(self):
        dinner = self.add(130, "Dinner", "2026-12-05", note="thali", tags="team")
        cash = self.add(35, "Commute", "2026-12-03")
        gone = self.add(99, "Lunch", "2026-12-04")
        kept = self.add(15, "Commute", "2026-12-06")
        v = self.open([self.pay(5, "SAI REST", -15000), self.pay(8, "Amazon", -26700, "amazon"), self.pay(9, "Odd", -100, "odd"),
                       self.pay(10, "slice", -1000000, "slice")], opening=5000000)
        ids = [str(r["id"]) for r in v["rows"]]
        with self.assertRaisesRegex(db.ValidationError, "still to resolve"):
            statement.merge(self.conn, v["id"])
        spend = {**v["rows"][1]["fill"]["entry"], "category_id": self.cat["Grocery"]}
        with self.assertRaisesRegex(db.ValidationError, "the entry has to say the same"):
            statement.choose(self.conn, v["id"], {"rows": {ids[1]: {"do": "add", "entry": {**spend, "amount": 200}}}})
        v = statement.choose(self.conn, v["id"], {
            "rows": {ids[0]: {"do": "bank", "entries": [dinner]}, ids[1]: {"do": "add", "entry": spend}, ids[2]: {"do": "skip"},
                     ids[3]: {"do": "add", "entry": {**v["rows"][3]["fill"]["entry"], "kind": "to_wealth"}}},
            "entries": {str(cash): {"do": "move", "account_id": self.acc["Cash"]}, str(gone): {"do": "delete"}}})
        self.assertEqual((v["unresolved"], self.count()), (0, 4))          # nothing written yet
        after = v["after_paise"]
        done = statement.merge(self.conn, v["id"], {"fix_balance": False})
        self.assertEqual(self.balance(), after)                            # what the screen promised
        self.assertEqual(done["counts"], {"changed": 1, "added": 2, "skipped": 1, "moved": 1, "deleted": 1, "kept": 1})
        t = ledger.get_transaction(self.conn, dinner)
        self.assertEqual((t["amount_paise"], t["note"], t["tags"], t["category"]), (15000, "thali", ["team"], "Dinner"))
        self.assertEqual(ledger.get_transaction(self.conn, cash)["account"], "Cash")
        self.assertIsNone(ledger.get_transaction(self.conn, gone))
        self.assertEqual(ledger.get_transaction(self.conn, kept)["account_id"], self.bank)
        h = statement.listing(self.conn)
        self.assertIsNone(h["open"])
        self.assertIn("130", h["history"][0]["rows"][0]["was"])
        self.assertEqual(h["history"][0]["rows"][1]["entries"][0]["source"], "statement")

    def test_balance_ends_on_the_banks(self):
        self.add(40, "Lunch", "2026-12-02")
        self.add(75, "Lunch", "2026-12-18")                                # after the statement: still counts on top
        v = self.open([self.pay(2, "Canteen", -4000)])
        statement.merge(self.conn, v["id"])
        self.assertEqual(self.balance(), v["closing_paise"] - 7500)
        older = self.open([("01/11/2026", upi("DR", 5, "Old"), -100)], first="01-11-2026", last="30-11-2026")
        self.assertTrue(older["newer"])
        statement.choose(self.conn, older["id"], {"rows": {str(older["rows"][0]["id"]): {"do": "skip"}}})
        self.assertEqual(statement.merge(self.conn, older["id"])["fixed_paise"], 0)

    def test_overlapping_statement_skips_merged_rows_and_learns(self):
        rows = [self.pay(2, "Canteen", -4000), self.pay(3, "Amazon", -26700, "amazon")]
        v = self.open(rows)
        for r in v["rows"]:
            statement.choose(self.conn, v["id"], {"rows": {str(r["id"]): {"do": "add", "entry": {**r["fill"]["entry"], "category_id": self.cat["Grocery"]}}}})
        statement.merge(self.conn, v["id"])
        with self.assertRaisesRegex(db.ValidationError, "merged before"):
            statement.start(self.conn, statement.parse(text(rows)))        # the account is known by its number now
        sid = statement.start(self.conn, statement.parse(text(rows + [self.pay(9, "Amazon", -5000, "amazon")])))["id"]
        v = statement.review(self.conn, sid)
        self.assertEqual((v["seen"], len(v["rows"]), v["only"]), (2, 1, []))
        self.assertEqual(v["rows"][0]["choice"]["entry"]["category_id"], self.cat["Grocery"])

    def debt(self, amount, kind, day, person="Soma"):
        return self.add(amount, day=day, kind=kind, person=person, category_id=None)

    def debts(self, person="Soma"):
        return [(t["kind"], t["day"], t["amount_paise"]) for t in self.conn.execute(
            "SELECT * FROM transactions WHERE person = ? ORDER BY id", (person,))]

    def test_a_payback_logged_on_another_day_for_less_is_pointed_out(self):
        self.debt(2300.40, "lent", "2026-12-01")
        logged = self.debt(2300.40, "repaid", "2026-12-07")
        v = self.open([self.pay(6, "SOMA SPECIALITI", 336700, "soma@x")])
        r = v["rows"][0]
        self.assertEqual((r["near"], r["choice"], v["unresolved"]), (logged, None, 1))
        v = statement.choose(self.conn, v["id"], {"rows": {str(r["id"]): {"do": "bank", "entries": [logged]}}})
        self.assertEqual((v["unresolved"], v["rows"][0]["extra"]), (0, {"paise": 106660, "kind": "borrowed", "person": "Soma"}))
        after = v["after_paise"]
        statement.merge(self.conn, v["id"], {"fix_balance": False})
        self.assertEqual(self.balance(), after)
        self.assertEqual(self.debts(), [("lent", "2026-12-01", 230040), ("repaid", "2026-12-06", 230040), ("borrowed", "2026-12-06", 106660)])
        self.assertEqual(len(statement.listing(self.conn)["history"][0]["rows"][0]["entries"]), 2)

    def test_a_payback_just_after_the_statement_is_pointed_out(self):
        self.debt(100, "lent", "2026-12-01")
        logged = self.debt(100, "repaid", "2026-12-17")
        v = self.open([self.pay(16, "Soma", 10000, "soma@x")])
        self.assertEqual((v["rows"][0]["near"], [t["id"] for t in v["around"]], v["only"][0]["kind"]), (logged, [logged], "lent"))

    def test_a_cash_entry_and_one_from_early_in_the_month_can_be_paired_by_hand(self):
        cash = self.add(80, "Lunch", "2026-12-09", account_id=self.acc["Cash"])
        early = self.add(500, "Grocery", "2026-12-02")
        v = self.open([self.pay(12, "Canteen", -9000), self.pay(13, "Mart", -50000)], first="10-12-2026")
        self.assertEqual(({t["id"] for t in v["around"]}, v["only"], v["unresolved"]), ({cash, early}, [], 2))   # offered, never paired unasked
        a, b = (str(r["id"]) for r in v["rows"])
        v = statement.choose(self.conn, v["id"], {"rows": {a: {"do": "bank", "entries": [cash]}, b: {"do": "bank", "entries": [early]}}})
        self.assertEqual((v["around"], v["unresolved"]), ([], 0))
        after = v["after_paise"]
        statement.merge(self.conn, v["id"], {"fix_balance": False})
        t = ledger.get_transaction(self.conn, cash)
        self.assertEqual((t["account_id"], t["amount_paise"], t["day"]), (self.bank, 9000, "2026-12-12"))
        self.assertEqual(self.balance(), after)

    def test_a_payback_within_what_is_open_needs_no_word(self):
        self.debt(100, "lent", "2026-12-01")
        self.debt(50, "borrowed", "2026-12-01", "Deva")
        v = self.open([self.pay(6, "Soma", 8000, "soma@x"), self.pay(8, "Deva", -5000, "deva@x")])
        self.assertEqual([r["choice"]["entry"]["kind"] for r in v["rows"]], ["repaid", "returned"])
        self.assertEqual(v["unresolved"], 0)

    def test_a_payback_beyond_what_is_open_never_blocks(self):
        self.debt(20, "lent", "2026-12-01", "Deva")
        self.debt(20, "borrowed", "2026-12-01", "Ravi")
        v = self.open([self.pay(6, "Deva", 22000, "deva"), self.pay(7, "Deva", 5000, "deva"), self.pay(8, "Ravi", -3000, "ravi")])
        self.assertIn("₹20 is open with them", v["rows"][0]["fill"]["why"])
        self.assertEqual(v["unresolved"], 3)                                 # a new debt is never made unasked
        v = statement.choose(self.conn, v["id"], {"rows": {str(r["id"]): {"do": "add", "entry": r["fill"]["entry"]} for r in v["rows"]}})
        self.assertEqual((v["unresolved"], [r["extra"]["paise"] for r in v["rows"]]), (0, [20000, 5000, 1000]))
        after = v["after_paise"]
        statement.merge(self.conn, v["id"], {"fix_balance": False})
        self.assertEqual(self.balance(), after)
        self.assertEqual(self.debts("Deva")[1:], [("repaid", "2026-12-06", 2000), ("borrowed", "2026-12-06", 20000), ("borrowed", "2026-12-07", 5000)])
        self.assertEqual(self.debts("Ravi")[1:], [("returned", "2026-12-08", 2000), ("lent", "2026-12-08", 1000)])

    def test_the_banks_larger_payback_the_same_day_is_asked(self):
        self.debt(100, "lent", "2026-12-01")
        logged = self.debt(100, "repaid", "2026-12-06")
        v = self.open([self.pay(6, "Soma", 15000, "soma@x")])
        r = v["rows"][0]
        self.assertEqual((r["state"], r["choice"], r["stuck"]), ("conflict", None, "Soma paid ₹50 more than you lent"))
        v = statement.choose(self.conn, v["id"], {"rows": {str(r["id"]): {"do": "bank", "entries": [logged]}}})
        statement.merge(self.conn, v["id"])
        self.assertEqual(self.debts()[1:], [("repaid", "2026-12-06", 10000), ("borrowed", "2026-12-06", 5000)])

    def test_merge_is_all_or_nothing(self):
        dinner = self.add(130, "Dinner", "2026-12-05")
        lent = self.add(200, day="2026-12-06", kind="lent", person="Deva", category_id=None)
        self.add(200, day="2026-12-20", kind="repaid", person="Deva", category_id=None)
        v = self.open([self.pay(5, "SAI REST", -15000)])
        before = self.balance()
        v = statement.choose(self.conn, v["id"], {"rows": {str(v["rows"][0]["id"]): {"do": "bank", "entries": [dinner]}},
                                                  "entries": {str(lent): {"do": "delete"}}})
        with self.assertRaisesRegex(db.ValidationError, "Nothing was merged. Deva"):
            statement.merge(self.conn, v["id"])
        self.assertEqual((self.balance(), ledger.get_transaction(self.conn, dinner)["amount_paise"], self.count()), (before, 13000, 3))
        self.assertEqual(statement.review(self.conn, v["id"])["unresolved"], 0)       # still open, choices kept

    def test_choice_lapses_when_its_entry_is_deleted(self):
        dinner = self.add(130, "Dinner", "2026-12-05")
        v = self.open([self.pay(5, "SAI REST", -15000)])
        statement.choose(self.conn, v["id"], {"rows": {str(v["rows"][0]["id"]): {"do": "bank", "entries": [dinner]}}})
        ledger.delete_transaction(self.conn, dinner)
        r = statement.review(self.conn, v["id"])["rows"][0]
        self.assertEqual((r["state"], r["choice"]), ("new", None))

    def test_fund_entry_goes_without_touching_the_fund(self):
        place = wealth.add_place(self.conn, {"name": "Slice", "kind": "bank", "person_id": self.me})["id"]
        fund = wealth.add_holding(self.conn, {"name": "Fund", "place_id": place, "person_id": self.me, "asset_class": "emergency",
                                              "value": 1000, "day": "2026-12-01"})["id"]
        entry = wealth.move(self.conn, {"holding_id": fund, "way": "in", "amount": 500, "day": "2026-12-10", "account_id": self.bank})["transaction_id"]
        v = self.open([self.pay(3, "Canteen", -4000)])
        v = statement.choose(self.conn, v["id"], {"rows": {str(v["rows"][0]["id"]): {"do": "skip"}}, "entries": {str(entry): {"do": "delete"}}})
        statement.merge(self.conn, v["id"])
        self.assertIsNone(ledger.get_transaction(self.conn, entry))
        self.assertEqual(wealth._last_value(self.conn, fund), 150000)

    def test_discard_and_deleting_the_account(self):
        v = self.open([self.pay(3, "Canteen", -4000)])
        self.assertTrue(statement.discard(self.conn, v["id"]))
        self.assertIsNone(statement.review(self.conn, v["id"]))
        self.open([self.pay(3, "Canteen", -4000)])
        ledger.delete_account(self.conn, self.bank, {"entries": "delete"})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM statement_rows").fetchone()[0], 0)

    # ---------- going back ----------

    def test_a_snapshot_before_each_statement_to_go_back_to(self):
        lunch = self.add(150, "Lunch", "2026-12-05")
        v = self.open([self.pay(5, "SAI REST", -15000), self.pay(8, "Amazon", -26700, "amazon")])
        self.assertIsNone(statement.listing(self.conn)["snapshot"])          # not while the review is open
        self.assertEqual(len(snapshots.listing()), 1)
        statement.discard(self.conn, v["id"])
        self.assertEqual(snapshots.listing(), [])                            # discarded: nothing to go back from

        v = self.open([self.pay(5, "SAI REST", -15000), self.pay(8, "Amazon", -26700, "amazon")])
        rows = [self.pay(5, "SAI REST", -15000), self.pay(8, "Amazon", -26700, "amazon")]
        v = statement.review(self.conn, statement.start(self.conn, statement.parse(text(rows)), self.bank, "SBI.PDF", b"%PDF-1.4 x")["id"])
        self.assertEqual(len(snapshots.listing()), 1)                        # a new drop replaced it
        rid = str(v["rows"][1]["id"])
        statement.choose(self.conn, v["id"], {"rows": {rid: {"do": "add", "entry": {**v["rows"][1]["fill"]["entry"], "category_id": self.cat["Grocery"]}}}})
        statement.merge(self.conn, v["id"], {"fix_balance": False})
        self.add(60, "Dinner", "2026-12-20")                                  # done after the merge: goes too
        self.assertEqual(self.count(), 3)
        snap = statement.listing(self.conn)["snapshot"]
        self.assertEqual((snap["what"], snap["label"]), ("statement", "a bank statement"))
        self.assertIsNone(snapshots.revert(self.conn, "1999-01-01-000000-000000"))
        done = snapshots.revert(self.conn, snap["id"])
        self.assertEqual(self.count(), 1)
        self.assertIsNotNone(ledger.get_transaction(self.conn, lunch))
        self.assertFalse(statement.listing(self.conn)["history"])
        self.assertEqual(documents.listing(self.conn, fy="all")["documents"], [])
        self.assertEqual(list(documents.folder().iterdir()), [])            # the statement's PDF went with its row
        # Going back can itself be undone, for a week.
        self.assertEqual(done["kept"]["what"], "revert")
        snapshots.revert(self.conn, done["kept"]["id"])
        self.assertEqual(self.count(), 3)
        later = datetime.fromisoformat(snapshots.listing()[0]["done_at"]) + timedelta(days=snapshots.KEEP_DAYS, minutes=1)
        self.assertEqual(snapshots.listing(now=later), [])
        self.assertEqual(list(snapshots.folder().glob("*.db")), [])


if __name__ == "__main__":
    unittest.main()
