"""Bonds: schedules, payouts landing in Spend, and reading files. Run with the rest:
uv run python -m unittest discover -s tests"""

import base64
import io
import json
import os
import tempfile
import unittest
import zipfile
from datetime import date

os.environ.setdefault("BUDGY_DB", os.path.join(tempfile.mkdtemp(), "test.db"))

from budgy import bonds, connections, db, health, income, ledger, sources, wealth, wint  # noqa: E402

TODAY = date(2026, 11, 16)
WINT = 4   # seeded places: Zerodha Kite, Zerodha Coin, smallcase, Wint Wealth

# Five real Wint Wealth bonds as bought, with what the platform's repayment report says each
# payout was before TDS (oldest first), so the schedule can be checked against real money.
BONDS = {
    "Progfin": ({"units": 2, "face": 10000, "invested": 19898.09, "bought": "2026-01-01", "coupon": 11, "months": 1,
                 "first_payout": "2026-02-13", "period_start": "2026-01-13", "principal": "parts",
                 "parts": [{"day": "2026-12-13", "percent": 50}, {"day": "2027-01-13", "percent": 50}]},
                [186.84, 168.76, 186.84, 180.82, 186.84, 180.82, 186.84, 186.84, 180.82, 186.84]),
    "Finkurve Financial": ({"units": 1, "face": 10000, "invested": 10064.14, "bought": "2026-01-11", "coupon": 11.16,
                            "months": 1, "first_payout": "2026-02-07", "period_start": "2025-12-31", "maturity": "2027-07-07"},
                           [116.19, 85.61, 94.78, 91.73, 94.78, 91.73, 94.78, 94.78, 91.73, 94.78]),
    "Wint Capital": ({"units": 1, "face": 10000, "invested": 10014.78, "bought": "2026-01-11", "coupon": 11.16,
                      "months": 1, "first_payout": "2026-02-19", "period_start": "2026-01-06", "maturity": "2028-01-19",
                      "tds": 0},
                     [134.53, 85.61, 94.78, 91.73, 94.78, 91.73, 94.78, 94.78, 91.73]),
    "Spandana Sphoorty": ({"units": 1, "face": 10000, "invested": 9965.23, "bought": "2026-06-12", "coupon": 11.25,
                           "months": 1, "first_payout": "2026-07-26", "principal": "parts",
                           "parts": [{"day": d, "percent": 25} for d in ("2026-10-26", "2027-04-26", "2027-10-26", "2028-04-26")]},
                          [92.47, 95.56, 95.56, 92.47]),
    "Rupeek Capital": ({"units": 1, "face": 10000, "invested": 9954.63, "bought": "2026-09-18", "coupon": 11,
                        "months": 1, "first_payout": "2026-10-26", "maturity": "2028-02-26"},
                       [90.41]),
}


class BondTest(unittest.TestCase):
    def setUp(self):
        path = db.db_path()
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(f"{path}{suffix}"):
                os.remove(f"{path}{suffix}")
        db.init()
        connections.path().unlink(missing_ok=True)
        self.conn = db.connect()
        self.bank = next(a["id"] for a in ledger.accounts(self.conn) if a["name"] == "Bank (UPI)")
        self.me = db.people(self.conn)[0]["id"]

    def tearDown(self):
        self.conn.close()

    def bond(self, name, **extra):
        terms = {**BONDS[name][0], "name": name, "place_id": WINT, "person_id": self.me, "account_id": self.bank,
                 "in_bank_from": TODAY.isoformat(), **extra}
        return bonds.add(self.conn, terms, today=TODAY)

    def balance(self):
        return next(a["balance_paise"] for a in ledger.accounts(self.conn) if a["id"] == self.bank)

    def holding(self):
        return next(h for p in wealth.summary(self.conn, today=TODAY)["places"] for h in p["holdings"] if h["bonds"])

    def statement(self, parse, name="cas.pdf", data=b"%PDF x", today=TODAY):
        return sources.read_statement(self.conn, {"asset_class": "bonds", "person_id": self.me, "name": name,
                                                  "file": base64.b64encode(data).decode(), "password": "ABCDE1234F"},
                                      today=today, parse=parse)

    def test_checked_against_a_cas(self):
        self.bond("Progfin", isin="INE0MYJ07138")
        self.bond("Finkurve Financial", isin="INE734I07065")
        self.bond("Rupeek Capital", isin="INE0DG907388")
        self.bond("Wint Capital")                                       # no ISIN saved
        h = self.holding()
        self.assertEqual(sources.source(self.conn, {**h, "place": "Wint Wealth"})["via"], "file")
        nsdl = {"statement_period": {"from_": "01-Nov-2026", "to": "30-Nov-2026"}, "file_type": "NSDL", "accounts": [
            {"name": "ZERODHA", "equities": [], "mutual_funds": [], "bonds": [
                {"name": "PROGFIN PVT LTD", "isin": "INE0MYJ07138", "num_bonds": 2, "value": 20100},
                {"name": "FINKURVE", "isin": "INE734I07065", "num_bonds": 2, "value": 20000},
                {"name": "NEW ISSUER NCD", "isin": "INE000NEW001", "num_bonds": 3, "value": 30000, "face_value": 10000,
                 "coupon_rate": 10.5, "coupon_frequency": "Monthly", "maturity_date": "15-03-2028"}]}]}
        r = self.statement(lambda *a: nsdl)["check"]
        self.assertEqual(r["day"], "2026-11-16")                         # never after today
        self.assertEqual([b["name"] for b in r["matched"]], ["Progfin"])
        self.assertEqual([(b["name"], b["units"], b["cas_units"]) for b in r["differ"]], [("Finkurve Financial", 1, 2)])
        self.assertEqual([b["name"] for b in r["missing"]], ["Rupeek Capital", "Wint Capital"])
        g = r["found"][0]
        self.assertEqual((g["name"], g["isin"], g["units"], g["face"], g["coupon"], g["months"], g["maturity"], g["place_id"]),
                         ("New Issuer Ncd", "INE000NEW001", 3, 10000.0, 10.5, 1, "2028-03-15", WINT))
        self.assertEqual(self.holding()["value_paise"], h["value_paise"])   # nothing written
        with self.assertRaisesRegex(db.ValidationError, "NSDL or CDSL"):
            self.statement(lambda *a: {"folios": [], "statement_period": {}})

    def test_typed_bonds_holding_read_from_a_cas(self):
        self.bond("Progfin", isin="INE0MYJ07138")                    # kept with its terms: not counted again
        place = wealth.add_place(self.conn, {"name": "Golden Pi", "kind": "platform", "person_id": self.me})["id"]
        typed = wealth.add_holding(self.conn, {"place_id": place, "person_id": self.me, "name": "Golden Pi bonds",
                                               "asset_class": "bonds", "value": 5000, "day": "2026-10-01"})["id"]
        row = next(h for p in wealth.summary(self.conn, today=TODAY)["places"] for h in p["holdings"] if h["id"] == typed)
        self.assertEqual(sources.source(self.conn, {**row, "place": "Golden Pi"})["via"], "cas")
        nsdl = {"statement_period": {"from_": "01-Nov-2026", "to": "15-Nov-2026"}, "file_type": "CDSL", "accounts": [
            {"name": "ZERODHA", "equities": [], "mutual_funds": [], "bonds": [
                {"name": "PROGFIN PVT LTD", "isin": "INE0MYJ07138", "num_bonds": 2, "value": 20100},
                {"name": "KRAZYBEE NCD", "isin": "INE000KB0001", "num_bonds": 1, "value": 10250}]}]}
        r = self.statement(lambda *a: nsdl)
        self.assertEqual([(x["name"], x["status"]) for x in r["reports"][0]["rows"]], [("Krazybee Ncd", "new")])
        self.assertEqual(r["check"]["matched"][0]["name"], "Progfin")    # and the bonds with terms are checked

    # ---------- Wint's Master Report ----------

    def master_report(self, sold=True, twins=False):
        """A Master Report like Wint's: Progfin (held, bought before Budgy), Rupeek (new here) and
        Spandana (sold on 30th Nov after a quarter of its principal came back)."""
        tds = lambda i: round((round(i * 100) + 5) // 10 / 100, 2)   # 10%, half up, as the schedule does
        rows = [["CONSOLIDATED INVESTMENT REPORT WINT WEALTH"],
                ["Bond Name", "ISIN", "No. Of Units", "Invested Amount", "Face Value", "Acquisition Cost*", "Date of Investment",
                 "Maturity Date", "XIRR", "Frequency of Interest Payment", "Frequency Of Principal Repayment"],
                ["Progfin", "INE0MYJ07138", 2, 19898.09, 20000, "-", "01/01/2026", "13/01/2027", "11.75%", "Monthly", "Staggered"],
                ["Spandana Sphoorty", "INE572J07810", 1, 9965.23, 10000, "-", "12/06/2026", "26/04/2028", "11.75%", "Monthly", "Semi-annually"],
                ["Rupeek Capital", "INE0DG907388", 1, 9954.63, 10000, "-", "18/09/2026", "26/02/2028", "11.75%", "Monthly", "At Maturity"],
                *([["Rupeek Capital", "INE0DG907396", 1, 9971.1, 10000, "-", "20/11/2026", "12/06/2028", "11.75%", "Monthly", "Last 2M"],
                   ["Satin Finserv", "INE03K307249", 1, 10014.15, 10000, 14.15, "20/11/2026", "26/02/2029", "11.35%", "Every 9M", "Every 9M"]]
                  if twins else []),
                ["", "Total:", 4, 39818.0],
                ["Disclaimer: for information only."],
                ["Date", "Name Of Bond", "ISIN", "No. Of Units", "Amount in Bank", "Principal Repaid",
                 "Interest Paid (Before TDS Deduction)", "Interest Paid (After TDS Deduction)", "TDS Deducted"]]
        pay = lambda day, name, isin, i, principal=0: [day, name, isin, 1, 0, principal, i, round(i - tds(i), 2), tds(i)]
        for k, i in enumerate(BONDS["Progfin"][1]):
            rows.append(pay(f"13/{k + 2:02d}/2026", "Progfin", "INE0MYJ07138", i))
        rows += [pay("24/07/2026", "Spandana Sphoorty", "INE572J07810", 92.47), pay("25/08/2026", "Spandana Sphoorty", "INE572J07810", 95.56),
                 pay("25/09/2026", "Spandana Sphoorty", "INE572J07810", 95.56),
                 pay("25/10/2026", "Spandana Sphoorty", "INE572J07810", 92.47, 2500),
                 pay("25/11/2026", "Spandana Sphoorty", "INE572J07810", 71.66),
                 pay("23/10/2026", "Rupeek Capital", "INE0DG907388", 90.41), pay("24/11/2026", "Rupeek Capital", "INE0DG907388", 93.42),
                 ["", "", "Total:", 17]]
        if sold:
            rows += [["Date", "ISIN", "Bond Name", "No of Units", "Sold Amount"],
                     ["30/11/2026", "INE572J07810", "Spandana Sphoorty", 1, 7472.06]]
        rows += [["Name Of Bond", "ISIN", "Date", "Amount in Bank", "Principal Repaid", "Interest Paid (After TDS deduction)",
                  "Interest Paid (Before TDS deduction)", "TDS", "Sell Value", "Transactiontype"],
                 ["Progfin", "INE0MYJ07138", "13-12-2026", 0, 10000, 0, 180.82, 18.08, "", "PRINCIPAL AND INTEREST"],
                 ["Rupeek Capital", "INE0DG907388", "26-12-2026", 0, "", 0, 90.41, 9.04, "", "INTEREST"],
                 ["Progfin", "INE0MYJ07138", "13-01-2027", 0, 10000, 0, 93.42, 9.34, "", "PRINCIPAL AND INTEREST"],
                 ["Rupeek Capital", "INE0DG907388", "26-02-2028", 0, 10000, 0, 93.42, 9.34, "", "PRINCIPAL AND INTEREST"]]
        if twins:   # Wint's figures: the second Rupeek pays on the 12th; Satin every 9 months, a third of it each time
            rows += [["Rupeek Capital", "INE0DG907396", "12-01-2027", 0, "", 0, 93.42, 9.34, "", "INTEREST"],
                     ["Rupeek Capital", "INE0DG907396", "12-02-2027", 0, "", 0, 93.42, 9.34, "", "INTEREST"],
                     ["Rupeek Capital", "INE0DG907396", "12-03-2027", 0, "", 0, 84.38, 8.44, "", "INTEREST"],
                     ["Rupeek Capital", "INE0DG907396", "12-05-2028", 0, 5000, 0, 90.16, 9.02, "", "PRINCIPAL AND INTEREST"],
                     ["Rupeek Capital", "INE0DG907396", "12-06-2028", 0, 5000, 0, 46.58, 4.66, "", "PRINCIPAL AND INTEREST"],
                     ["Satin Finserv", "INE03K307249", "26-08-2027", 0, 3333.33, 0, 822.74, 82.27, "", "PRINCIPAL AND INTEREST"],
                     ["Satin Finserv", "INE03K307249", "26-05-2028", 0, 3333.33, 0, 549.0, 54.9, "", "PRINCIPAL AND INTEREST"],
                     ["Satin Finserv", "INE03K307249", "26-02-2029", 0, 3333.34, 0, 277.26, 27.73, "", "PRINCIPAL AND INTEREST"]]
        rows += [["Date of report generation:", "01/12/2026"]]
        return workbook(rows)

    def test_wint_report_makes_the_bonds_match(self):
        day = date(2026, 12, 1)
        self.bond("Progfin", isin="INE0MYJ07138")                        # in Budgy since 16th Nov
        r = self.statement(None, name="WintWealth_Master_Report.xlsx", data=self.master_report(), today=day)
        report = r["reports"][0]
        self.assertEqual(report["source"], "Wint Wealth report")
        self.assertEqual({x["name"]: x["status"] for x in report["rows"]},
                         {"Progfin": "same", "Rupeek Capital": "added", "Spandana Sphoorty": "added, sold"})
        self.assertEqual((report["before_paise"], report["after_paise"]), (2000000, 3000000))
        self.assertEqual(report["warnings"], ["Spandana Sphoorty: coupon 11.25% worked out from its payouts; the schedule is off "
                                              "Wint's on 2 of 5 by up to ₹0.01 (payouts logged use Wint's figures)"])   # its 31-day months
        found = {b["name"]: b for b in bonds._bonds(self.conn)}
        self.assertEqual((found["Rupeek Capital"]["coupon"], found["Rupeek Capital"]["first_payout"]), (11.0, "2026-10-26"))
        self.assertEqual((found["Spandana Sphoorty"]["coupon"], found["Spandana Sphoorty"]["sold_on"],
                          found["Spandana Sphoorty"]["sold_paise"]), (11.25, "2026-11-30", 747206))
        self.assertEqual(found["Progfin"]["yield"], 11.75)
        logged = [(t["day"], t["kind"], t["amount_paise"]) for t in self.conn.execute(
            "SELECT day, kind, amount_paise FROM transactions WHERE source = 'bond' ORDER BY day, id")]
        self.assertEqual(logged, [("2026-11-24", "income", 8408), ("2026-11-25", "income", 6449),
                                  ("2026-11-30", "from_wealth", 747206)])   # Progfin's 13th Nov was before Budgy: not logged
        spandana = bonds.get(self.conn, found["Spandana Sphoorty"]["id"], day)
        self.assertEqual((spandana["out_paise"], spandana["matured"], spandana["next"]), (0, True, None))
        # Payouts before Budgy count at Wint's figures too (95.56, a paisa over the schedule's), never logged.
        self.assertEqual(spandana["earned_paise"], 92_47 + 95_56 + 95_56 + 92_47 + 71_66 + 250000 + 747206 - 996523)
        self.assertIn("Spandana Sphoorty: 2 earlier payouts set to Wint's figures", report["changes"])

        # The platform's figures count every bond held there, the sold one too.
        totals = bonds.by_holding(self.conn, day)[found["Progfin"]["holding_id"]]["totals"]
        views = [bonds.get(self.conn, b["id"], day) for b in found.values()]
        self.assertEqual((totals["invested_paise"], totals["out_paise"]), (1989809 + 995463 + 996523, 3000000))
        self.assertEqual(totals["locked_paise"], 1989809 + 995463)       # what was paid for what is still out; sold: none
        self.assertEqual(totals["interest_paise"], sum(v["interest_paise"] for v in views))
        self.assertEqual(totals["banked_paise"], totals["interest_paise"] - totals["tds_paise"] + 250000 + 747206)
        self.assertEqual(self.holding()["bond_totals"], totals)

        kept = wealth.reports(self.conn)
        again = self.statement(None, name="report.xlsx", data=self.master_report(), today=day)
        self.assertEqual(again["reports"], [])                           # nothing twice: no new report
        self.assertEqual(wealth.reports(self.conn), kept)
        h = self.holding()
        self.assertEqual([b["name"] for b in h["ended_bonds"]], ["Spandana Sphoorty"])   # listed under the held ones
        undone = self.statement(None, name="report.xlsx", data=self.master_report(sold=False), today=day)["reports"][0]
        self.assertIn("Spandana Sphoorty: sale taken back (not in the report)", undone["changes"])   # the file wins

    def test_wint_leaves_what_a_merged_statement_settled(self):
        day = date(2026, 12, 1)
        self.bond("Progfin", isin="INE0MYJ07138")
        read = lambda **k: self.statement(None, name="report.xlsx", data=self.master_report(**k), today=day)["reports"]
        read()
        payout = self.conn.execute("SELECT p.id, p.interest_entry_id FROM bond_payouts p WHERE day = '2026-11-24'").fetchone()
        sale = self.conn.execute("SELECT id, sale_entry_id FROM bonds WHERE sold_on IS NOT NULL").fetchone()
        with self.conn:
            sid = self.conn.execute("INSERT INTO statements (account_id, bank, number, first, last, opening_paise, closing_paise, filename, added_at, merged_at) "
                                    "VALUES (?, 'SBI', '1', '2026-11-01', '2026-11-30', 0, 0, 'x', 'x', 'x')", (self.bank,)).lastrowid
            for i, entry in enumerate((payout["interest_entry_id"], sale["sale_entry_id"])):
                rid = self.conn.execute("INSERT INTO statement_rows (statement_id, key, day, amount_paise, balance_paise, payee, handle, text) "
                                        "VALUES (?, ?, '2026-11-24', 1, 1, 'x', '', 'x')", (sid, f"k{i}")).lastrowid
                self.conn.execute("INSERT INTO statement_links VALUES (?, ?)", (rid, entry))
            bonds.take_bank(self.conn, [payout["interest_entry_id"]], 8500, "2026-11-24", self.bank)
            bonds.take_bank(self.conn, [sale["sale_entry_id"]], 747300, "2026-11-30", self.bank)
        self.assertEqual(read(), [])                                         # Wint's figures do not come back
        self.assertEqual(read(sold=False), [])
        self.assertEqual(ledger.get_transaction(self.conn, payout["interest_entry_id"])["amount_paise"], 8500)
        self.assertEqual(bonds.get(self.conn, sale["id"])["sold_paise"], 747300)

    def test_wint_report_keeps_two_bonds_of_one_name_apart(self):
        day = date(2026, 12, 1)
        rupeek = self.bond("Rupeek Capital", isin="INE0DG907388")["id"]
        report = self.statement(None, name="report.xlsx", data=self.master_report(twins=True), today=day)["reports"][0]
        found = {b["isin"]: b for b in bonds._bonds(self.conn)}
        self.assertEqual(found["INE0DG907388"]["id"], rupeek)              # kept as it was, not rewritten as the other
        self.assertEqual((found["INE0DG907388"]["bought"], found["INE0DG907388"]["first_payout"]), ("2026-09-18", "2026-10-26"))
        twin = found["INE0DG907396"]
        self.assertEqual((twin["name"], twin["bought"], twin["first_payout"], twin["parts"]),
                         ("Rupeek Capital", "2026-11-20", "2027-01-12", [["2028-05-12", 50.0], ["2028-06-12", 50.0]]))
        self.assertIn("Rupeek Capital: added (1 unit, ₹9,971.10 paid on 20th Nov'26), ₹9,971.10 taken from its account",
                      report["changes"])
        self.assertFalse(any("ISIN" in c for c in report["changes"]))
        satin = found["INE03K307249"]
        self.assertEqual((satin["months"], satin["coupon"], satin["first_payout"]), (9, 11.0, "2027-08-26"))
        self.assertEqual(bonds.get(self.conn, satin["id"], day)["frequency"], "Every 9 months")
        again = self.statement(None, name="report.xlsx", data=self.master_report(twins=True), today=day)
        self.assertEqual(again["reports"], [])                              # read again: still two, nothing changed

    def test_wint_twins_saved_without_an_isin_match_by_purchase_day(self):
        later = self.bond("Rupeek Capital", bought="2026-11-20", first_payout="2027-01-12", maturity="2028-06-12")["id"]
        earlier = self.bond("Rupeek Capital")["id"]
        self.statement(None, name="report.xlsx", data=self.master_report(twins=True), today=date(2026, 12, 1))
        isins = {b["id"]: b["isin"] for b in bonds._bonds(self.conn) if b["name"] == "Rupeek Capital"}
        self.assertEqual(isins, {earlier: "INE0DG907388", later: "INE0DG907396"})

    def test_wint_payouts_without_an_isin_go_to_one_bond(self):
        rows = [{"bond name": "Rupeek Capital", "isin": "INE0DG907388", "maturity date": "26/02/2028"},
                {"bond name": "Rupeek Capital", "isin": "INE0DG907396", "maturity date": "12/06/2028"}]
        upcoming = [{"name of bond": "Rupeek Capital", "isin": "", "date": "11-01-2027"},
                    {"name of bond": "Rupeek Capital", "isin": "", "date": "25-01-2027"}]
        found = {"upcoming": upcoming, "sold": []}
        self.assertEqual(wint._orphans(found, rows), {"INE0DG907396": [upcoming[0]], "INE0DG907388": [upcoming[1]]})
        found["sold"] = [{"isin": "INE0DG907388"}]                          # the sold one's last payouts lack the ISIN
        self.assertEqual(wint._orphans(found, rows), {"INE0DG907388": upcoming})

    def test_wint_report_is_all_or_nothing(self):
        self.bond("Progfin", isin="INE0MYJ07138")
        before = self.conn.execute("SELECT COUNT(*) FROM bonds").fetchone()[0]
        original = wint._apply
        calls = []

        def breaks(*a, **k):
            calls.append(1)
            if len(calls) == 2:
                raise db.ValidationError("broken half way")
            return original(*a, **k)

        wint._apply = breaks
        try:
            with self.assertRaisesRegex(db.ValidationError, "half way"):
                self.statement(None, name="report.xlsx", data=self.master_report(), today=date(2026, 12, 1))
        finally:
            wint._apply = original
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM bonds").fetchone()[0], before)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions WHERE source = 'bond'").fetchone()[0], 0)
        with self.assertRaisesRegex(db.ValidationError, "Master Report"):
            self.statement(None, name="other.xlsx", data=workbook([["Something else"]]))

    def test_sold_after_a_record_date_still_owes_a_payout(self):
        finkurve = self.bond("Finkurve Financial", isin="INE734I07065")
        self.bond("Progfin")
        day = date(2026, 12, 1)
        bonds.sell(self.conn, finkurve["id"], "2026-11-30", 1000806, "2026-12-07", day)
        h = bonds.by_holding(self.conn, day)[finkurve["holding_id"]]
        self.assertEqual([b["name"] for b in h["bonds"]], ["Progfin"])
        self.assertEqual([b["name"] for b in h["ended"]], ["Finkurve Financial"])   # sold: down with the ended ones
        self.assertEqual((h["next"]["name"], h["next"]["due"]), ("Finkurve Financial", "2026-12-07"))   # its coupon still comes
        self.assertFalse(h["ended"][0]["matured"])                       # not dimmed until that payout lands

    # ---------- the schedule ----------

    def test_schedule_matches_the_platforms_report(self):
        for name, (_, paid) in BONDS.items():
            b = self.bond(name)
            before = [r for r in b["payouts"] if r["status"] == "before"]
            got = [r["interest_paise"] / 100 for r in before]
            self.assertEqual(len(got), len(paid), name)
            # Spandana's 31-day months come out a paisa under what it paid; the rest to the paisa.
            slack = 0.011 if name == "Spandana Sphoorty" else 0
            for mine, theirs in zip(got, paid):
                self.assertAlmostEqual(mine, theirs, delta=slack + 1e-9, msg=name)
        wint = bonds.get(self.conn, 3, TODAY)
        self.assertTrue(all(r["tds_paise"] == 0 for r in wint["payouts"]))

    def test_progfin_comes_back_in_halves(self):
        b = self.bond("Progfin")
        waiting = [r for r in b["payouts"] if r["status"] == "waiting"]
        self.assertEqual([(r["due"], r["interest_paise"], r["tds_paise"], r["principal_paise"], r["lands_paise"]) for r in waiting],
                         [("2026-12-13", 18082, 1808, 1000000, 1016274), ("2027-01-13", 9342, 934, 1000000, 1008408)])
        self.assertEqual(b["maturity"], "2027-01-13")
        self.assertEqual(b["next"]["due"], "2026-12-13")

    def test_month_ends_and_quarters(self):
        b = {"units": 1, "face_paise": 1000000, "coupon": 12, "months": 3, "first_payout": "2026-01-31",
             "period_start": "2025-10-31", "parts": [["2026-12-31", 100]], "tds": 10}
        dues = [r["due"] for r in bonds.schedule(b)]
        self.assertEqual(dues, ["2026-01-31", "2026-04-30", "2026-07-31", "2026-10-31", "2026-12-31"])
        first = bonds.schedule(b)[0]
        self.assertEqual(first["interest_paise"], round(1000000 * 0.12 * 92 / 365))   # 31 Oct to 31 Jan

    def test_a_part_off_the_interest_days_pays_its_interest_with_it(self):
        b = {"units": 1, "face_paise": 1000000, "coupon": 10, "months": 1, "first_payout": "2026-02-01",
             "period_start": "2026-01-01", "parts": [["2026-02-15", 50], ["2026-04-01", 50]], "tds": 0}
        rows = bonds.schedule(b)
        self.assertEqual([r["due"] for r in rows], ["2026-02-01", "2026-02-15", "2026-03-01", "2026-04-01"])
        self.assertEqual(rows[1]["interest_paise"], round(1000000 * 0.10 * 14 / 365))
        self.assertEqual(rows[2]["interest_paise"], round(500000 * 0.10 * 14 / 365))
        self.assertEqual(sum(r["principal_paise"] for r in rows), 1000000)

    def test_thirds_add_up_to_the_face_value(self):
        b = {"units": 3, "face_paise": 1000000, "coupon": 9, "months": 6, "first_payout": "2026-06-30",
             "period_start": "2025-12-31", "parts": [["2026-06-30", 33.33], ["2026-12-31", 33.33], ["2027-06-30", 33.34]], "tds": 10}
        self.assertEqual(sum(r["principal_paise"] for r in bonds.schedule(b)), 3000000)

    # ---------- Wealth ----------

    def test_value_is_the_principal_still_out(self):
        for name in BONDS:
            self.bond(name)
        h = self.holding()
        self.assertEqual(h["value_paise"], 5750000)
        self.assertIsNone(h["gain_paise"])                     # no up and down like a share
        self.assertFalse(h["stale"])
        self.assertEqual((h["next_payout"]["name"], h["next_payout"]["due"]), ("Wint Capital", "2026-11-19"))
        self.assertEqual(len(h["bonds"]), 5)
        earned = sum(b["earned_paise"] for b in h["bonds"])
        self.assertAlmostEqual(earned, 422720, delta=2)        # Wint's gains less interest built up since each last payout
        history = {s["day"]: s["value_paise"] for s in self.conn.execute(
            "SELECT day, value_paise FROM snapshots WHERE holding_id = ?", (h["id"],))}
        self.assertEqual(history, {"2026-01-01": 2000000, "2026-01-11": 4000000, "2026-06-12": 5000000,
                                   "2026-09-18": 6000000, "2026-10-26": 5750000})

    def test_matured_bonds_drop_off_but_keep_their_history(self):
        self.bond("Rupeek Capital", in_bank_from="2028-03-01")
        self.assertFalse([h for p in wealth.summary(self.conn, today=date(2028, 3, 2))["places"] for h in p["holdings"] if h["bonds"]])
        net = {t["day"]: t["net_paise"] for t in wealth.summary(self.conn, today=date(2027, 1, 5))["timeline"]}
        self.assertEqual((net["2026-09-30"], net["2026-12-31"]), (1000000, 1000000))

    def test_a_hand_typed_bonds_holding_keeps_its_own_values(self):
        typed = wealth.add_holding(self.conn, {"place_id": WINT, "person_id": self.me, "name": "Old bonds",
                                               "asset_class": "bonds", "value": 5000, "day": "2026-10-01"})
        b = self.bond("Progfin")
        self.assertNotEqual(b["holding_id"], typed["id"])
        self.assertEqual(self.conn.execute("SELECT value_paise FROM snapshots WHERE holding_id = ?", (typed["id"],)).fetchone()[0], 500000)

    # ---------- payouts landing ----------

    def test_got_it_lands_interest_as_income_and_principal_back_from_wealth(self):
        b = self.bond("Progfin")
        start, net_before = self.balance(), wealth.summary(self.conn, today=date(2026, 12, 12))["net_paise"]
        bonds.payout(self.conn, b["id"], {"due": "2026-12-13", "day": "2026-12-11", "interest": 180.82, "tds": 18.08,
                                          "principal": 10000}, today=date(2026, 12, 12))
        self.assertEqual(self.balance() - start, 1016274)
        month = ledger.month_summary(self.conn, 2026, 12, today=date(2026, 12, 12))
        self.assertEqual(month["income_paise"], 16274)          # the principal is not income
        self.assertEqual(month["total_paise"], 0)               # nor spending
        kinds = sorted((t["kind"], t["amount_paise"], t["category"]) for t in month["transactions"])
        self.assertEqual(kinds, [("from_wealth", 1000000, None), ("income", 16274, "Bond interest")])
        w = wealth.summary(self.conn, today=date(2026, 12, 12))
        self.assertEqual(w["net_paise"] - net_before, 16274)    # only the interest is new money
        h = next(h for p in w["places"] for h in p["holdings"] if h["bonds"])
        self.assertEqual(h["value_paise"], 1000000)
        self.assertEqual(h["bonds"][0]["next"]["due"], "2027-01-13")

    def test_the_interest_category_is_reused(self):
        cat = ledger.add_category(self.conn, {"name": "Bond Interest", "kind": "income", "person_id": self.me})
        b = self.bond("Rupeek Capital")
        bonds.payout(self.conn, b["id"], {"due": "2026-11-26", "day": "2026-11-26", "interest": 93.42, "tds": 9.34}, today=TODAY)
        self.assertEqual(self.conn.execute("SELECT category_id FROM transactions WHERE kind = 'income'").fetchone()[0], cat["id"])

    def test_deleting_either_entry_takes_the_payout_back(self):
        b = self.bond("Progfin")
        start = self.balance()
        bonds.payout(self.conn, b["id"], {"due": "2026-12-13", "day": "2026-12-11", "interest": 180.82, "tds": 18.08,
                                          "principal": 10000}, today=TODAY)
        principal = self.conn.execute("SELECT id FROM transactions WHERE kind = 'from_wealth'").fetchone()[0]
        self.assertTrue(ledger.delete_transaction(self.conn, principal))
        self.assertEqual(self.balance(), start)
        self.assertFalse(self.conn.execute("SELECT 1 FROM transactions WHERE source = 'bond'").fetchone())
        b = bonds.get(self.conn, b["id"], TODAY)
        self.assertEqual((b["out_paise"], b["next"]["due"]), (2000000, "2026-12-13"))

    def test_bond_entries_cannot_be_changed_in_spend(self):
        b = self.bond("Progfin")
        bonds.payout(self.conn, b["id"], {"due": "2026-12-13", "day": "2026-12-11", "interest": 180.82, "tds": 18.08,
                                          "principal": 10000}, today=TODAY)
        ids = [r[0] for r in self.conn.execute("SELECT id FROM transactions")]
        with self.assertRaises(db.ValidationError):
            ledger.update_transaction(self.conn, ids[0], {"amount": 1, "day": "2026-12-11", "kind": "income",
                                                          "account_id": self.bank})
        with self.assertRaises(db.ValidationError):
            ledger.bulk_update(self.conn, {"ids": ids, "changes": {"note": {"op": "set", "value": "x"}}})
        with self.assertRaises(db.ValidationError):   # money to or from investments is never typed in
            ledger.create_transaction(self.conn, {"amount": 5, "day": "2026-12-11", "kind": "from_wealth", "account_id": self.bank})

    def test_payout_checks(self):
        b = self.bond("Progfin")
        pay = lambda **v: bonds.payout(self.conn, b["id"], {"due": "2026-12-13", "day": "2026-12-11", **v}, today=TODAY)
        with self.assertRaises(db.ValidationError):
            pay(interest=10, tds=11)
        with self.assertRaises(db.ValidationError):   # principal follows the schedule
            pay(interest=180.82, principal=5000)
        with self.assertRaises(db.ValidationError):
            pay(interest=0, principal=0)
        with self.assertRaises(db.ValidationError):   # already in the bank
            bonds.payout(self.conn, b["id"], {"due": "2026-11-13", "day": "2026-11-13", "interest": 1}, today=TODAY)
        pay(interest=180.82, tds=18.08, principal=10000)
        with self.assertRaises(db.ValidationError):   # once only
            pay(interest=180.82)

    def test_a_payout_can_land_early(self):
        b = self.bond("Finkurve Financial")
        bonds.payout(self.conn, b["id"], {"due": "2026-12-07", "day": "2026-12-04", "interest": 91.73, "tds": 9.17}, today=date(2026, 12, 4))
        self.assertEqual(bonds.get(self.conn, b["id"], date(2026, 12, 4))["next"]["due"], "2027-01-07")

    # ---------- changing and deleting ----------

    def test_edits_cannot_move_a_landed_payout(self):
        b = self.bond("Progfin")
        bonds.payout(self.conn, b["id"], {"due": "2026-12-13", "day": "2026-12-11", "interest": 180.82, "tds": 18.08,
                                          "principal": 10000}, today=TODAY)
        terms = {**BONDS["Progfin"][0], "name": "Progfin", "place_id": WINT, "person_id": self.me, "account_id": self.bank,
                 "in_bank_from": TODAY.isoformat()}
        with self.assertRaises(db.ValidationError):
            bonds.update(self.conn, b["id"], {**terms, "first_payout": "2026-02-12", "parts": [
                {"day": "2026-12-12", "percent": 50}, {"day": "2027-01-12", "percent": 50}]}, today=TODAY)
        with self.assertRaises(db.ValidationError):
            bonds.update(self.conn, b["id"], {**terms, "in_bank_from": "2026-12-20"}, today=TODAY)
        with self.assertRaises(db.ValidationError):   # less principal than has come back
            bonds.update(self.conn, b["id"], {**terms, "units": 1, "principal": "maturity", "maturity": "2027-01-13"}, today=TODAY)
        self.assertEqual(bonds.update(self.conn, b["id"], {**terms, "coupon": 11.5}, today=TODAY)["coupon"], 11.5)

    def test_delete(self):
        b = self.bond("Progfin")
        bonds.payout(self.conn, b["id"], {"due": "2026-12-13", "day": "2026-12-11", "interest": 180.82, "tds": 18.08,
                                          "principal": 10000}, today=TODAY)
        with self.assertRaises(db.ValidationError):
            bonds.delete(self.conn, b["id"])
        payout = self.conn.execute("SELECT id FROM bond_payouts").fetchone()[0]
        self.assertTrue(bonds.undo(self.conn, payout))
        self.assertTrue(bonds.delete(self.conn, b["id"]))
        self.assertFalse(self.conn.execute("SELECT 1 FROM holdings WHERE asset_class = 'bonds'").fetchone())

    def test_bought_with_money_from_spend(self):
        start = self.balance()
        b = self.bond("Rupeek Capital", paid_from=self.bank)
        self.assertEqual(start - self.balance(), 995463)
        entry = b["purchase_entry_id"]
        with self.assertRaises(db.ValidationError):
            ledger.delete_transaction(self.conn, entry)
        terms = {**BONDS["Rupeek Capital"][0], "name": "Rupeek Capital", "place_id": WINT, "person_id": self.me,
                 "account_id": self.bank, "in_bank_from": TODAY.isoformat(), "paid_from": self.bank, "invested": 9960}
        bonds.update(self.conn, b["id"], terms, today=TODAY)
        self.assertEqual(start - self.balance(), 996000)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0], 1)
        bonds.delete(self.conn, b["id"])
        self.assertEqual(self.balance(), start)

    def test_moving_to_another_platform(self):
        b = self.bond("Progfin")
        terms = {**BONDS["Progfin"][0], "name": "Progfin", "place_id": 1, "person_id": self.me, "account_id": self.bank,
                 "in_bank_from": TODAY.isoformat()}
        moved = bonds.update(self.conn, b["id"], terms, today=TODAY)
        self.assertNotEqual(moved["holding_id"], b["holding_id"])
        self.assertFalse(self.conn.execute("SELECT 1 FROM holdings WHERE id = ?", (b["holding_id"],)).fetchone())

    def test_form_checks(self):
        base = {**BONDS["Progfin"][0], "name": "Progfin", "place_id": WINT, "person_id": self.me, "account_id": self.bank}
        bad = [
            {"parts": [{"day": "2026-12-13", "percent": 50}, {"day": "2027-01-13", "percent": 40}]},
            {"parts": [{"day": "2026-12-13", "percent": 50}, {"day": "2026-12-13", "percent": 50}]},
            {"first_payout": "2026-01-01"},
            {"period_start": "2026-02-13"},
            {"months": 2},
            {"isin": "INE123"},
            {"principal": "maturity", "maturity": "2025-12-01"},
            {"units": 1.5},
            {"coupon": 55},
        ]
        for change in bad:
            with self.assertRaises(db.ValidationError, msg=change):
                bonds.add(self.conn, {**base, **change}, today=TODAY)

    def test_preview_saves_nothing(self):
        p = bonds.preview(self.conn, {**BONDS["Progfin"][0], "in_bank_from": TODAY.isoformat()}, today=TODAY)
        self.assertEqual(len(p["payouts"]), 12)
        self.assertEqual(p["left_lands_paise"], 1016274 + 1008408)
        self.assertFalse(self.conn.execute("SELECT 1 FROM bonds").fetchone())

    # ---------- health ----------

    def test_interest_alone_does_not_stand_in_for_salary(self):
        income.set_income(self.conn, {"person_id": self.me, "label": "Salary", "amount": 50000, "payday": 1, "effective_from": "2026-01"})
        b = self.bond("Rupeek Capital")
        bonds.payout(self.conn, b["id"], {"due": "2026-11-26", "day": "2026-11-26", "interest": 93.42, "tds": 9.34}, today=TODAY)
        cat = next(c["id"] for c in ledger.categories(self.conn) if c["name"] == "Lunch")
        ledger.create_transaction(self.conn, {"amount": 100, "day": "2026-11-20", "kind": "expense",
                                              "account_id": self.bank, "category_id": cat})
        spent = health.spent_of_income(self.conn, None, date(2026, 12, 5))
        self.assertEqual(spent["income_paise"], 5000000 + 8408)

    # ---------- reading files ----------

    def test_workbook_as_rows(self):
        raw = workbook([["Name", "Koustav"], ["Email", "someone@example.com"], ["Bond Name", "Date of Investment"],
                        ["Progfin", ("date", 46023)]])
        text = bonds.xlsx_text(raw)
        self.assertIn("A3=Bond Name | B3=Date of Investment", text)
        self.assertIn("B4=2026-01-01", text)
        self.assertNotIn("Koustav", text)
        self.assertNotIn("example.com", text)

    def test_read_files_with_gemini(self):
        connections.put("gemini", api_key="test-key")
        reply = {"bonds": [{"name": "Progfin", "isin": "INE0MYJ07138", "platform": "Wint", "units": 2, "face_value": 10000,
                            "invested": 19898.09, "bought": "2026-01-01", "coupon": 11, "coupon_worked_out": False,
                            "months": 1, "first_payout": "2026-02-13", "period_start": "13/01/2026",
                            "parts": [{"day": "2026-12-13", "percent": 50}, {"day": "2027-01-13", "percent": 50}],
                            "tds": 10, "yield": 11.75}],
                 "warnings": ["Progfin: coupon read from the pricing sheet"]}
        sent = {}

        def fetch(url, body, key):
            sent["body"] = body
            return 200, json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps(reply)}]}}]})

        files = [{"name": "report.xlsx", "data": base64.b64encode(workbook([["Progfin", 2]])).decode()},
                 {"name": "shot.png", "data": base64.b64encode(b"png").decode()}]
        found = bonds.read_files(self.conn, files, fetch=fetch, today=TODAY)
        b = found["bonds"][0]
        self.assertEqual((b["place_id"], b["principal"], b["period_start"], b["months"]), (WINT, "parts", "", 1))
        self.assertEqual(len(b["parts"]), 2)
        self.assertEqual(found["warnings"], reply["warnings"])
        parts = sent["body"]["contents"][0]["parts"]
        self.assertIn("A1=Progfin", parts[1]["text"])
        self.assertEqual(parts[3]["inline_data"]["mime_type"], "image/png")
        with self.assertRaises(db.ValidationError):
            bonds.read_files(self.conn, [{"name": "old.xls", "data": ""}], fetch=fetch)


def workbook(rows):
    """A minimal .xlsx: strings shared, a ("date", serial) cell styled as a date."""
    strings, xml_rows = [], []
    for r, cells in enumerate(rows, 1):
        out = []
        for c, value in enumerate(cells):
            ref = f"{'ABCDEFGHIJKLMNOP'[c]}{r}"
            if isinstance(value, tuple):
                out.append(f'<c r="{ref}" s="1"><v>{value[1]}</v></c>')
            elif isinstance(value, str):
                strings.append(value)
                out.append(f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>')
            else:
                out.append(f'<c r="{ref}"><v>{value}</v></c>')
        xml_rows.append(f'<row r="{r}">{"".join(out)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                   '<sheets><sheet name="Report" sheetId="1" r:id="rId1"/><sheet name="Calc" sheetId="2" state="hidden" r:id="rId2"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Target="worksheets/sheet2.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f'<sst {ns}>' + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
        z.writestr("xl/styles.xml", f'<styleSheet {ns}><numFmts><numFmt numFmtId="164" formatCode="dd/mm/yyyy"/></numFmts>'
                   '<cellXfs><xf numFmtId="0"/><xf numFmtId="164"/></cellXfs></styleSheet>')
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData>{"".join(xml_rows)}</sheetData></worksheet>')
        z.writestr("xl/worksheets/sheet2.xml", f'<worksheet {ns}><sheetData><row r="1"><c r="A1"><v>999</v></c></row></sheetData></worksheet>')
    return buf.getvalue()


if __name__ == "__main__":
    unittest.main()
