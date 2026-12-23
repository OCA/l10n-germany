# Copyright 2018 Onestein (<http://www.onestein.eu>)
# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

from datetime import date

from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from odoo.addons.base.tests.common import BaseCommon


@tagged("-at_install", "post_install")
class TestTaxStatementZM(BaseCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env["res.company"].create(
            {
                "name": "Test company",
                "country_id": cls.env.ref("base.de").id,
                "state_id": cls.env.ref("base.state_de_bw").id,
                "currency_id": cls.env.ref("base.EUR").id,
                "street": "Testgasse 13",
                "zip": "08151",
                "city": "Musterstadt",
            }
        )
        cls.company.l10n_de_stnr = "93815/08152"
        cls.env.company = cls.company
        cls.env["account.chart.template"].try_loading("de_skr03", cls.company)
        cls.tax_products = cls.env.ref(f"account.{cls.company.id}_tax_eu_sale_skr03")
        cls.tax_services = cls.env.ref(f"account.{cls.company.id}_tax_free_eu_skr03")
        cls.journal = cls.env["account.journal"].search(
            [("company_id", "=", cls.company.id), ("type", "=", "sale")], limit=1
        )
        cls.partner = cls.env["res.partner"].create(
            {
                "name": "Test partner",
                "country_id": cls.env.ref("base.nl").id,
                "vat": "NL000099998B57",
            }
        )
        cls.statement = cls.env["l10n.de.tax.statement"].create(
            {"year": 2025, "period": "03"}
        )

    def _create_invoice(
        self, products=0.0, services=0.0, partner=None, move_type="out_invoice"
    ):
        invoice_form = Form(
            self.env["account.move"].with_context(
                default_move_type=move_type, default_journal_id=self.journal.id
            )
        )
        invoice_form.partner_id = partner or self.partner
        invoice_form.invoice_date = date(2025, 3, 15)
        for price_unit, tax in (
            (products, self.tax_products),
            (services, self.tax_services),
        ):
            if not price_unit:
                continue
            with invoice_form.invoice_line_ids.new() as line:
                line.name = "Test line"
                line.price_unit = price_unit
                line.tax_ids.clear()
                line.tax_ids.add(tax)
        invoice = invoice_form.save()
        invoice.action_post()
        return invoice

    def _check_posting(self):
        """Check the statement like its posting does, with or without
        a module which sends it"""
        self.statement.action_update()
        self.statement._check_post()

    def test_zm(self):
        self._create_invoice(products=100.0, services=50.0)
        self.assertFalse(self.statement.zm_line_ids)
        self.statement.action_update()
        self.assertRecordValues(
            self.statement.zm_line_ids,
            [
                {
                    "partner_id": self.partner.id,
                    "country_code": "NL",
                    "vat": "NL000099998B57",
                    "amount_products": 100.0,
                    "amount_services": 50.0,
                }
            ],
        )
        self.assertEqual(
            self.statement._generate_zm_download_lines()[3:],
            [["NL000099998B57", 100, "L"], ["NL000099998B57", 50, "S"]],
        )
        self._check_posting()
        self.assertEqual(
            sorted(self.statement._get_posting_attachments().mapped("name")),
            ["UStVA_2025_03.xml", "ZM_2025_03.csv"],
        )

    def test_zm_create(self):
        """A new statement computes its ZM lines as well"""
        self._create_invoice(products=100.0)
        statement = self.env["l10n.de.tax.statement"].create(
            {
                "company_id": self.company.id,
                "year": 2025,
                "period": "03",
                "is_corrected": True,
            }
        )
        self.assertEqual(statement.zm_line_ids.amount_products, 100.0)

    def test_zm_corrected_zero(self):
        """A corrected ZM declares the gone rows of the corrected statement
        with 0, also without ZM lines of its own"""
        self._create_invoice(products=100.0, services=50.0)
        self._check_posting()
        self.statement._action_post()
        # a credit note for the products
        self._create_invoice(products=100.0, move_type="out_refund")
        corrected = self.statement.copy({"is_corrected": True})
        self.assertEqual(
            corrected._get_zm_rows(),
            [("NL000099998B57", 50, "S"), ("NL000099998B57", 0, "L")],
        )
        # and for the services
        self._create_invoice(services=50.0, move_type="out_refund")
        corrected.action_update()
        self.assertEqual(
            sorted(corrected._get_zm_rows()),
            [("NL000099998B57", 0, "L"), ("NL000099998B57", 0, "S")],
        )
        self.assertIn(
            "ZM_2025_03.csv", corrected._get_upload_attachments().mapped("name")
        )

    def test_zm_posted_lines(self):
        """The ZM lines of a posted statement can't be changed"""
        self._create_invoice(products=100.0)
        self._check_posting()
        self.statement._action_post()
        line = self.statement.zm_line_ids
        with self.assertRaises(UserError):
            line.amount_products = 0.0
        with self.assertRaises(UserError):
            line.unlink()
        with self.assertRaises(UserError):
            line.copy()

    def test_zm_changed(self):
        """The posting fails if the ZM changed since the last update"""
        self.statement.action_update()
        self._create_invoice(products=100.0)
        with self.assertRaises(UserError):
            self.statement.action_post()

    def test_zm_wrong_country(self):
        self._create_invoice(products=100.0)
        self.partner.country_id = self.env.ref("base.de")
        # a draft shows the wrong line, its posting fails
        self.statement.action_update()
        self.assertEqual(self.statement.zm_line_ids.country_code, "DE")
        with self.assertRaises(UserError):
            self._check_posting()
        self.partner.country_id = self.env.ref("base.us")
        with self.assertRaises(UserError):
            self._check_posting()

    def test_zm_wrong_vat_country(self):
        """The prefix of the VAT number must be of another EU country, the
        partner may have no country"""
        self._create_invoice(products=100.0)
        partner = self.partner.with_context(no_vat_validation=True)
        partner.write({"country_id": False, "vat": "DE123456788"})
        with self.assertRaisesRegex(UserError, "VAT prefix of another EU country"):
            self._check_posting()
        partner.vat = "CHE-123.456.788"
        with self.assertRaisesRegex(UserError, "VAT prefix of another EU country"):
            self._check_posting()
        # a VAT number without a prefix or with a lowercase one is rejected
        partner.write({"country_id": self.env.ref("base.fr").id, "vat": "23334175221"})
        with self.assertRaisesRegex(UserError, "VAT prefix of another EU country"):
            self._check_posting()
        partner.country_id = False
        partner.vat = "fr23334175221"
        with self.assertRaisesRegex(UserError, "VAT prefix of another EU country"):
            self._check_posting()
        partner.write(
            {"country_id": self.env.ref("base.fr").id, "vat": "FR 23334175221"}
        )
        self._check_posting()
        self.assertEqual(self.statement._get_zm_rows(), [("FR23334175221", 100, "L")])

    def test_zm_greece(self):
        """Greece uses EL as VAT prefix, not its country code GR"""
        self._create_invoice(products=100.0)
        partner = self.partner.with_context(no_vat_validation=True)
        partner.write({"country_id": self.env.ref("base.gr").id, "vat": "GR094259216"})
        with self.assertRaisesRegex(UserError, "VAT prefix of another EU country"):
            self._check_posting()
        partner.vat = "EL094259216"
        self._check_posting()
        self.assertEqual(self.statement._get_zm_rows(), [("EL094259216", 100, "L")])

    def test_zm_northern_ireland(self):
        """A customer in Northern Ireland has a VAT number of XI, its country
        is GB, a VAT number of GB isn't part of the ZM"""
        self._create_invoice(products=100.0)
        partner = self.partner.with_context(no_vat_validation=True)
        partner.write({"country_id": self.env.ref("base.uk").id, "vat": "XI123456789"})
        self._check_posting()
        self.assertEqual(self.statement._get_zm_rows(), [("XI123456789", 100, "L")])
        partner.vat = "GB123456789"
        with self.assertRaisesRegex(UserError, "VAT prefix of another EU country"):
            self._check_posting()
        partner.write({"country_id": False, "vat": "XI123456789"})
        self._check_posting()
        # only a customer of GB may have a VAT number of XI
        partner.country_id = self.env.ref("base.fr")
        with self.assertRaisesRegex(UserError, r"Wrong country code \(FR\)"):
            self._check_posting()

    def test_zm_northern_ireland_services(self):
        """Only deliveries of goods to Northern Ireland belong to the ZM"""
        self._create_invoice(products=100.0, services=50.0)
        partner = self.partner.with_context(no_vat_validation=True)
        partner.write({"country_id": self.env.ref("base.uk").id, "vat": "XI123456789"})
        with self.assertRaisesRegex(UserError, "Northern Ireland"):
            self._check_posting()
        # a credit note of the services leaves the goods
        self._create_invoice(services=50.0, move_type="out_refund")
        self._check_posting()
        self.assertEqual(self.statement._get_zm_rows(), [("XI123456789", 100, "L")])

    def test_zm_no_vat(self):
        self._create_invoice(products=100.0)
        self.partner.vat = False
        with self.assertRaisesRegex(UserError, "has no VAT number"):
            self._check_posting()
        # the missing VAT number comes first, not a wrong country
        self.partner.country_id = self.env.ref("base.us")
        with self.assertRaisesRegex(UserError, "has no VAT number"):
            self._check_posting()

    def test_zm_commercial_partner(self):
        contact = self.env["res.partner"].create(
            {"name": "Test contact", "parent_id": self.partner.id, "type": "delivery"}
        )
        self._create_invoice(products=100.0, partner=contact)
        self._create_invoice(products=50.0)
        self.statement.action_update()
        self.assertRecordValues(
            self.statement.zm_line_ids,
            [{"partner_id": self.partner.id, "amount_products": 150.0}],
        )
