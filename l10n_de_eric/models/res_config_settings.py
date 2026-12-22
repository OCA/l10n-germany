# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .l10n_de_eric_mixin import HERSTELLER_ID_PARAM
from .res_company import PRIVACY_NOTICE


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    l10n_de_eric_hersteller_id = fields.Char(
        "ELSTER HerstellerID",
        config_parameter=HERSTELLER_ID_PARAM,
        help="The five digit ID ELSTER assigns to the manufacturer of the "
        "software which delivers the data.",
    )

    l10n_de_eric_test = fields.Boolean(
        related="company_id.l10n_de_eric_test", readonly=False
    )
    l10n_de_eric_store_certificate = fields.Boolean(
        related="company_id.l10n_de_eric_store_certificate", readonly=False
    )
    l10n_de_eric_certificate = fields.Binary(
        related="company_id.l10n_de_eric_certificate", readonly=False
    )
    l10n_de_eric_certificate_name = fields.Char(
        related="company_id.l10n_de_eric_certificate_name", readonly=False
    )
    l10n_de_eric_pin = fields.Char(
        related="company_id.l10n_de_eric_pin", readonly=False
    )
    l10n_de_eric_privacy_notice = fields.Text(
        "ERiC Privacy Notice", default=PRIVACY_NOTICE, readonly=True
    )
    # defaults, not computes: the settings form reloads with an onchange,
    # which leaves the computed fields without dependencies empty
    l10n_de_eric_privacy_notice_date = fields.Datetime(
        "ELSTER Privacy Notice Confirmed",
        default=lambda self: self._default_l10n_de_eric_privacy_notice_date(),
        readonly=True,
    )
    l10n_de_eric_use = fields.Boolean(
        "Use ERiC",
        default=lambda self: self.env["l10n.de.eric.mixin"]._use_eric(),
        readonly=True,
    )
    l10n_de_eric_license_found = fields.Boolean(
        "ERiC License Found",
        default=lambda self: bool(
            self.env["l10n.de.eric.mixin"]._get_eric_license_path()
        ),
        readonly=True,
    )

    @api.constrains("l10n_de_eric_hersteller_id")
    def _check_l10n_de_eric_hersteller_id(self):
        for settings in self:
            hersteller_id = settings.l10n_de_eric_hersteller_id
            if hersteller_id and not re.fullmatch(r"\d{5}", hersteller_id):
                raise ValidationError(
                    self.env._("The ELSTER HerstellerID has five digits.")
                )

    def _default_l10n_de_eric_privacy_notice_date(self):
        """The confirmation of the user, if it is for the license of the
        installed ERiC"""
        user = self.env.user
        if not user._l10n_de_eric_is_privacy_notice_confirmed():
            return False
        return user.l10n_de_eric_privacy_notice_date

    def action_l10n_de_eric_confirm_privacy_notice(self):
        self.env.user._l10n_de_eric_confirm_privacy_notice()
