# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestSend(AccountTestInvoicingCommon):
    """An invoice with the suggested format has to pass its check."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.company.write(
            {
                "country_id": cls.env.ref("base.de").id,
                "vat": "DE214435570",
                "phone": "+49 8085 18990",
                "email": "info@example.com",
                "street": "Muehlberg 4",
                "zip": "84427",
                "city": "St. Wolfgang",
            }
        )
        cls.bank = cls.env["res.partner.bank"].create(
            {
                "acc_number": "DE53701696050003736377",
                "partner_id": cls.company.partner_id.id,
                "allow_out_payment": True,
            }
        )

    def _send(self, **partner_values):
        partner = self.env["res.partner"].create(
            {
                "name": "Customer",
                "street": "Ring 1",
                "zip": "1010",
                "city": "Wien",
                **partner_values,
            }
        )
        invoice = self.init_invoice(
            "out_invoice", partner=partner, amounts=[100], taxes=self.tax_sale_a
        )
        invoice.partner_bank_id = self.bank
        invoice.action_post()
        # raises what the check of the format finds
        self.env["account.move.send"]._generate_and_send_invoices(
            invoice, sending_methods=["manual"]
        )
        return invoice

    def test_customer_abroad_without_vat_is_sent(self):
        """Austria has a Peppol format, which needs the VAT of the customer."""
        invoice = self._send(country_id=self.env.ref("base.at").id)
        self.assertEqual(invoice.commercial_partner_id.invoice_edi_format, "zugferd")
        self.assertTrue(invoice.invoice_pdf_report_id)
        self.assertTrue(invoice.ubl_cii_xml_id)

    def test_customer_abroad_with_vat_is_sent(self):
        invoice = self._send(country_id=self.env.ref("base.at").id, vat="ATU12345675")
        self.assertEqual(invoice.commercial_partner_id.invoice_edi_format, "ubl_bis3")
        self.assertTrue(invoice.invoice_pdf_report_id)
        self.assertTrue(invoice.ubl_cii_xml_id)

    def test_german_customer_is_sent(self):
        invoice = self._send(country_id=self.env.ref("base.de").id)
        self.assertEqual(invoice.commercial_partner_id.invoice_edi_format, "zugferd")
        self.assertTrue(invoice.invoice_pdf_report_id)
        self.assertTrue(invoice.ubl_cii_xml_id)
