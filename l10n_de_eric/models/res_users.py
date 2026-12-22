# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class ResUsers(models.Model):
    _inherit = "res.users"

    l10n_de_eric_privacy_notice_date = fields.Datetime(
        "ELSTER Privacy Notice Confirmed",
        copy=False,
        readonly=True,
        help="When the user confirmed having read the privacy information of "
        "the tax administration: the license of ERiC requires it before the "
        "user sends with it",
    )
    l10n_de_eric_privacy_notice_hash = fields.Char(
        "ELSTER Privacy Notice License",
        copy=False,
        readonly=True,
        help="The sha256 of the license of ERiC whose privacy information the "
        "user confirmed: another license asks again",
    )

    def _l10n_de_eric_can_read_license(self):
        """Whether the user may read the license of ERiC: the users who send
        and the administrators who confirm in the settings"""
        self.ensure_one()
        return self.has_group("account.group_account_manager") or self.has_group(
            "base.group_system"
        )

    def _l10n_de_eric_is_privacy_notice_confirmed(self):
        """Whether the user confirmed the privacy information of the license
        of the installed ERiC"""
        self.ensure_one()
        license_hash = self.env["l10n.de.eric.mixin"]._get_eric_license_hash()
        return bool(license_hash) and (
            self.sudo().l10n_de_eric_privacy_notice_hash == license_hash
        )

    def _l10n_de_eric_confirm_privacy_notice(self):
        """Record the confirmation of the privacy information of the license
        of the installed ERiC, once per user and license: as superuser, the
        users can't write their own record"""
        eric = self.env["l10n.de.eric.mixin"]
        eric._check_eric_license()
        license_hash = eric._get_eric_license_hash()
        self.sudo().filtered(
            lambda user: user.l10n_de_eric_privacy_notice_hash != license_hash
        ).write(
            {
                "l10n_de_eric_privacy_notice_date": fields.Datetime.now(),
                "l10n_de_eric_privacy_notice_hash": license_hash,
            }
        )
