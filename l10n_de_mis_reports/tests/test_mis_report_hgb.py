# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from collections import Counter

from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.mis_builder.models.accounting_none import AccountingNone


@tagged("post_install", "-at_install")
class TestMisReportHgbSKR03(AccountTestInvoicingCommon):
    country_code = "DE"
    chart_template = "de_skr03"
    # Debit positive, credit negative; the bank account takes the difference
    lines_2025 = {"8400": -1000}
    lines_2026 = {
        "0490": 2000,
        "1510": 300,
        "7200": 800,
        "3955": -800,
        "1718": -1000,
        "0990": -300,
        "0730": -5000,
        "0961": -400,
        "8400": -10000,
        "2700": -500,
        "4120": 5000,
        "4830": 600,
        "4870": 200,
        "2200": 1500,
    }
    total = 11700
    profit = 4000

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for date, lines in (
            ("2025-06-30", cls.lines_2025),
            ("2026-06-30", cls.lines_2026),
        ):
            cls._book(date, lines)

    @classmethod
    def _book(cls, date, lines):
        account_model = cls.env["account.account"]
        bank_account = cls.company_data["default_journal_bank"].default_account_id
        line_vals = [
            {
                "account_id": account_model.search([("code", "=", code)]).id,
                "balance": balance,
                "tax_ids": [],
            }
            for code, balance in lines.items()
        ]
        line_vals.append(
            {"account_id": bank_account.id, "balance": -sum(lines.values())}
        )
        cls.env["account.move"].create(
            {
                "date": date,
                "journal_id": cls.company_data["default_journal_misc"].id,
                "line_ids": [(0, 0, vals) for vals in line_vals],
            }
        ).action_post()

    def _evaluate(self, xmlid):
        report = self.env.ref(xmlid)
        return report.evaluate(
            report._prepare_aep(self.env.company), "2026-01-01", "2026-12-31"
        )

    def _account_counts(self, xmlid):
        """Count how many lines of the report pick up each account"""
        report = self.env.ref(xmlid)
        aep = report._prepare_aep(self.env.company)
        counts = Counter()
        for kpi in report.kpi_ids.filtered(lambda k: k.name != "ohne_tag"):
            for match in aep._ACC_RE.finditer(kpi.expression or ""):
                # balu[] selects all accounts, but only adds the result of
                # previous years that is not yet booked to an account
                if not match.group(0).startswith("balu"):
                    counts.update(aep.get_account_ids_for_expr(match.group(0)))
        return counts

    def test_balance_sheet(self):
        kpis = self._evaluate("l10n_de_mis_reports.mis_report_bs_hgb")
        self.assertEqual(kpis["aktiva"], self.total)
        self.assertEqual(kpis["passiva"], -self.total)
        self.assertIs(kpis["differenz"], AccountingNone)
        self.assertIs(kpis["ohne_tag"], AccountingNone)
        self.assertEqual(kpis["gewinn_verlustvortrag"], -1000)

    def test_profit_and_loss(self):
        kpis = self._evaluate("l10n_de_mis_reports.mis_report_pl_hgb")
        self.assertEqual(kpis["jahresergebnis"], self.profit)
        self.assertIs(kpis["ohne_tag"], AccountingNone)
        bs_kpis = self._evaluate("l10n_de_mis_reports.mis_report_bs_hgb")
        self.assertEqual(bs_kpis["jahresergebnis"], -self.profit)

    def test_balance_sheet_accounts(self):
        counts = self._account_counts("l10n_de_mis_reports.mis_report_bs_hgb")
        accounts = self.env["account.account"].search(
            [("company_ids", "=", self.env.company.id)]
        )
        wrong = accounts.filtered(lambda a: counts[a.id] != 1)
        self.assertFalse([f"{a.code} ({counts[a.id]}x)" for a in wrong.sorted("code")])

    def test_account_without_tag(self):
        # New accounts get the tags of the account with the next lower code
        account = self.env["account.account"].create(
            {"code": "1234567", "name": "No tag", "account_type": "asset_current"}
        )
        account.tag_ids = False
        self._book("2026-06-30", {"1234567": 100})
        kpis = self._evaluate("l10n_de_mis_reports.mis_report_bs_hgb")
        self.assertEqual(kpis["ohne_tag"], 100)
        self.assertEqual(kpis["differenz"], -100)


@tagged("post_install", "-at_install")
class TestMisReportHgbSKR04(TestMisReportHgbSKR03):
    allow_inherited_tests_method = True
    chart_template = "de_skr04"
    lines_2025 = {"4400": -1000}
    lines_2026 = {
        "1000": 800,
        "5880": -800,
        "1180": 300,
        "2000": -7000,
        "3740": -1000,
        "4400": -10000,
        "4800": -500,
        "6020": 5000,
        "6110": 1000,
        "6220": 600,
        "7600": 1000,
    }
    total = 12700
    profit = 3700
