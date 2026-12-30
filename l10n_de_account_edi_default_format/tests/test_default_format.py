# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.tests import TransactionCase


class TestDefaultFormat(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.germany = cls.env.ref("base.de")
        cls.env.company.country_id = cls.germany
        cls.partner = cls._partner(country_id=cls.germany.id)

    @classmethod
    def _partner(cls, **values):
        return cls.env["res.partner"].create({"name": "Kunde GmbH", **values})

    def test_german_customer_gets_zugferd(self):
        self.assertEqual(self.partner.invoice_edi_format, "zugferd")

    def test_german_customer_with_leitweg_id_gets_xrechnung(self):
        self.partner.write({"peppol_eas": "0204", "peppol_endpoint": "991-12345-67"})
        self.assertEqual(self.partner.invoice_edi_format, "xrechnung")

    def test_country_is_read_from_the_vat(self):
        partner = self._partner(vat="DE214435570")
        self.assertEqual(partner.invoice_edi_format, "zugferd")

    def test_customer_abroad_with_peppol_address_gets_the_peppol_format(self):
        partner = self._partner(
            country_id=self.env.ref("base.at").id, vat="ATU12345675"
        )
        self.assertTrue(partner.peppol_endpoint)
        self.assertEqual(partner.invoice_edi_format, "ubl_bis3")

    def test_customer_abroad_without_peppol_address_gets_zugferd(self):
        for country in ("base.at", "base.ch", "base.nl"):
            partner = self._partner(country_id=self.env.ref(country).id)
            self.assertFalse(partner.peppol_endpoint)
            self.assertEqual(partner.invoice_edi_format, "zugferd", country)

    def test_format_follows_the_peppol_address(self):
        partner = self._partner(country_id=self.env.ref("base.at").id)
        self.assertEqual(partner.invoice_edi_format, "zugferd")
        partner.vat = "ATU12345675"
        self.assertEqual(partner.invoice_edi_format, "ubl_bis3")

    def test_country_without_a_format_gets_zugferd(self):
        partner = self._partner(country_id=self.env.ref("base.us").id)
        self.assertEqual(partner.invoice_edi_format, "zugferd")

    def test_customer_without_a_country_gets_zugferd(self):
        self.assertEqual(self._partner().invoice_edi_format, "zugferd")

    def test_contact_follows_its_company(self):
        contact = self._partner(name="Hans Amann", parent_id=self.partner.id)
        self.assertEqual(contact.invoice_edi_format, "zugferd")

    def test_another_format_can_be_chosen(self):
        self.partner.invoice_edi_format = "xrechnung"
        self.partner.invalidate_recordset()
        self.assertEqual(self.partner.invoice_edi_format, "xrechnung")

    def test_no_format_can_be_chosen(self):
        self.partner.invoice_edi_format = False
        self.partner.invalidate_recordset()
        self.assertFalse(self.partner.invoice_edi_format)

    def test_suggested_zugferd_is_not_used_on_peppol(self):
        partner = self._partner(country_id=self.germany.id, vat="DE214435570")
        self.assertEqual(partner.invoice_edi_format, "zugferd")
        self.assertEqual(partner._get_peppol_edi_format(), "ubl_bis3")
        contact = self._partner(name="Hans Amann", parent_id=partner.id)
        self.assertEqual(contact._get_peppol_edi_format(), "ubl_bis3")

    def test_suggested_peppol_format_is_used_on_peppol(self):
        self.partner.write({"peppol_eas": "0204", "peppol_endpoint": "991-12345-67"})
        self.assertEqual(self.partner._get_peppol_edi_format(), "xrechnung")

    def test_chosen_format_is_used_on_peppol(self):
        for chosen in ("facturx", "nlcius"):
            self.partner.invoice_edi_format = chosen
            self.partner.invalidate_recordset()
            self.assertEqual(self.partner._get_peppol_edi_format(), chosen)

    def test_company_abroad_is_left_alone(self):
        self.env.company.country_id = self.env.ref("base.us")
        self.partner.invalidate_recordset()
        self.assertFalse(self.partner.invoice_edi_format)
