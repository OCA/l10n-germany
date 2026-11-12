# Copyright 2020 sewisoft (<https://sewisoft.de>)
# Copyright 2018 Onestein (<http://www.onestein.eu>)
# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

from odoo import api, fields, models
from odoo.exceptions import UserError


class L10nDeTaxStatementZmLine(models.Model):
    _name = "l10n.de.tax.statement.zm.line"
    _description = "Intra-Community transactions (ZM) line"
    _order = "partner_id, country_code"

    statement_id = fields.Many2one(
        "l10n.de.tax.statement", "Statement", required=True, ondelete="cascade"
    )
    partner_id = fields.Many2one("res.partner", readonly=True, required=True)
    vat = fields.Char(readonly=True)
    country_code = fields.Char(readonly=True)
    currency_id = fields.Many2one(related="statement_id.currency_id")
    amount_products = fields.Monetary(readonly=True)
    amount_services = fields.Monetary(readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines.statement_id._check_draft()
        return lines

    def write(self, vals):
        self.statement_id._check_draft()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_if_draft(self):
        self.statement_id._check_draft()

    @api.model
    def _prepare_vals(self, partner, amounts):
        """Return the values of the ZM line of a partner with its amounts of
        products and services"""
        return {
            "partner_id": partner.id,
            "country_code": partner.country_id.code,
            "vat": partner.vat,
            "amount_products": amounts.get("amount_products", 0.0),
            "amount_services": amounts.get("amount_services", 0.0),
        }

    def _get_vat_number(self):
        """Return the VAT number as it is declared, without spaces and dashes"""
        self.ensure_one()
        return (self.vat or "").replace(" ", "").replace("-", "")

    def _get_vat_prefix(self):
        """Return the prefix of the VAT number, its first two characters"""
        self.ensure_one()
        return self._get_vat_number()[:2]

    def _check_country_code(self):
        """Only customers of other EU countries belong to the ZM, by the
        country of the partner and by the prefix of the VAT number, checked
        when it is posted: a draft statement shows the wrong lines. The VAT
        number must start with the VAT prefix of another EU country, in
        capital letters: a number without a prefix is rejected, Greece has
        the prefix EL and not its country code GR. A customer in Northern
        Ireland has a VAT number of XI, its country is GB."""
        codes = set(self.env.ref("base.europe").country_ids.mapped("code")) - {"DE"}
        prefixes = codes - {"GR"} | {"EL", "XI"}
        for line in self:
            prefix = line._get_vat_prefix()
            if prefix not in prefixes:
                raise UserError(
                    self.env._(
                        'The VAT number "%(vat)s" of partner "%(partner)s" must '
                        "start with the VAT prefix of another EU country for "
                        "the ZM report, e.g. FR, EL for Greece or XI for "
                        "Northern Ireland. Please check your configuration.",
                        vat=line.vat,
                        partner=line.partner_id.name,
                    )
                )
            country_codes = {"GB"} if prefix == "XI" else codes
            if line.country_code and line.country_code not in country_codes:
                raise UserError(
                    self.env._(
                        "Wrong country code (%(code)s) for ZM report at "
                        'partner "%(partner)s" with VAT number "%(vat)s". '
                        "Please check your configuration.",
                        code=line.country_code,
                        partner=line.partner_id.name,
                        vat=line.vat,
                    )
                )

    def _check_northern_ireland(self):
        """Northern Ireland only belongs to the EU for goods: a service to a
        customer with a VAT number of XI is a service to the UK, not taxable
        in Germany (Kennzahl 45) and not part of the ZM"""
        for line in self:
            if line._get_vat_prefix() == "XI" and not line.currency_id.is_zero(
                line.amount_services
            ):
                raise UserError(
                    self.env._(
                        'Partner "%(partner)s" has a VAT number of Northern '
                        "Ireland (%(vat)s), only deliveries of goods to Northern "
                        "Ireland belong to the ZM, not services. Please check "
                        "the taxes of the services.",
                        partner=line.partner_id.name,
                        vat=line.vat,
                    )
                )
