# Copyright 2026 Humanilog (https://humanilog.org)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from ..hooks import post_init_hook


@tagged("-at_install", "post_install")
class TestTaxLegalNote(AccountTestInvoicingCommon):
    @classmethod
    @AccountTestInvoicingCommon.setup_chart_template("de_skr04")
    def setUpClass(cls):
        super().setUpClass()

    def test_tax_legal_note(self):
        self.env["res.lang"]._activate_lang("de_DE")
        template = self.env["account.chart.template"]
        eu_service = template.ref("tax_free_eu_skr04")
        invoice = self.init_invoice(
            "out_invoice", amounts=[100], taxes=eu_service, post=True
        )
        self.assertIn("Article 196", invoice.taxes_legal_notes)
        export = template.ref("tax_export_skr04")
        export.invoice_legal_notes = "<p>Own note</p>"
        eu_service.invoice_legal_notes = False
        post_init_hook(self.env(su=True))
        self.assertIn("Article 196", invoice.taxes_legal_notes)
        self.assertIn(
            "Steuerschuldnerschaft des Leistungsempfängers",
            invoice.with_context(lang="de_DE").taxes_legal_notes,
        )
        template._load_translations()
        self.assertEqual(
            export.with_context(lang="de_DE").invoice_legal_notes, "<p>Own note</p>"
        )
