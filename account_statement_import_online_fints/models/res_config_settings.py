# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models

from .online_bank_statement_provider import PRODUCT_REGISTRATION_KEY


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    fints_product_registration = fields.Char(
        string="FinTS Product Registration Number",
        config_parameter=PRODUCT_REGISTRATION_KEY,
        help="Registration number of the FinTS product, assigned for free by "
        "Die Deutsche Kreditwirtschaft (https://www.fints.org). One number "
        "for all FinTS providers.",
    )
