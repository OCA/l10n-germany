# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    @api.depends(
        "vat",
        "peppol_eas",
        "peppol_endpoint",
        "commercial_partner_id.vat",
        "commercial_partner_id.peppol_eas",
        "commercial_partner_id.peppol_endpoint",
    )
    def _compute_invoice_edi_format(self):
        # the suggestion below reads the VAT and the Peppol address as well
        return super()._compute_invoice_edi_format()

    def _get_suggested_invoice_edi_format(self):
        suggested = super()._get_suggested_invoice_edi_format()
        if suggested or self.env.company.country_code != "DE":
            return suggested
        # What Odoo itself suggests for the XML export and for Peppol:
        # XRechnung with a Leitweg-ID, ZUGFeRD for other German customers,
        # the format of the country abroad.
        suggested = self._get_suggested_ubl_cii_edi_format()
        if suggested in self._get_peppol_formats() and not self.peppol_endpoint:
            # A Peppol format cannot be built without the electronic address
            # of the customer: the invoice would not be sent at all.
            suggested = False
        # ZUGFeRD is plain EN 16931 and fits every other customer.
        return suggested or "zugferd"

    def _get_peppol_edi_format(self):
        peppol_format = super()._get_peppol_edi_format()
        if (
            peppol_format == "zugferd"
            and not self.commercial_partner_id.invoice_edi_format_store
        ):
            # ZUGFeRD is only suggested here and cannot be sent on Peppol:
            # the customer is reached there as without a format.
            return self._get_suggested_peppol_edi_format()
        return peppol_format
