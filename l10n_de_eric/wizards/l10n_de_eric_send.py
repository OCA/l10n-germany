# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.res_company import PRIVACY_NOTICE

# given in the dialog, never stored on it
SECRET_FIELDS = ("certificate", "certificate_name", "pin")


class L10nDeEricSend(models.TransientModel):
    _name = "l10n.de.eric.send"
    _description = "Send to ELSTER"

    res_model = fields.Char("Model", required=True, readonly=True)
    res_id = fields.Many2oneReference(
        "Record ID", model_field="res_model", required=True, readonly=True
    )
    record_name = fields.Char("Record", compute="_compute_record")
    # extended by the modules which send declarations, see _send()
    declaration = fields.Selection([], required=True, readonly=True)
    is_test = fields.Boolean("Test Transmission", compute="_compute_record")
    # not stored: the dialog sends when it is saved, see create(), only the
    # company keeps the certificate and its PIN if it stores them
    certificate = fields.Binary("ELSTER Certificate", store=False)
    certificate_name = fields.Char(store=False)
    pin = fields.Char("PIN", store=False)
    is_stored = fields.Boolean(compute="_compute_record")
    privacy_notice = fields.Text(default=PRIVACY_NOTICE, readonly=True)
    # the license of ERiC requires its privacy information once per user and
    # license, before the user sends
    privacy_notice_confirmed = fields.Boolean(
        default=lambda self: self.env.user._l10n_de_eric_is_privacy_notice_confirmed(),
        readonly=True,
    )
    privacy_notice_read = fields.Boolean("I have read the privacy information")

    @api.depends("res_model", "res_id")
    def _compute_record(self):
        """The record sent and its company: if it stores the certificate and
        its PIN, the dialog only asks for the privacy notice"""
        for wizard in self:
            record = wizard._get_record()
            company = record._get_eric_company() if record else record
            wizard.record_name = record.display_name if record else False
            wizard.is_test = bool(record) and record._is_eric_test()
            wizard.is_stored = bool(
                company and company._l10n_de_eric_get_stored_credentials()
            )

    def _get_record(self):
        self.ensure_one()
        if not (self.res_model and self.res_id):
            return None
        return self.env[self.res_model].browse(self.res_id)

    @api.model_create_multi
    def create(self, vals_list):
        """Send the declaration when the dialog is saved, which its button
        Send does: the certificate and its PIN come with the values, the
        dialog doesn't store them. A failure rolls the dialog back, the user
        corrects it and sends again."""
        secrets = [
            {name: vals.pop(name, False) for name in SECRET_FIELDS}
            for vals in vals_list
        ]
        wizards = super().create(vals_list)
        if self.env.context.get("l10n_de_eric_send"):
            for wizard, values in zip(wizards, secrets, strict=True):
                wizard.with_context(l10n_de_eric_send=False)._action_send(**values)
        return wizards

    def _send(self, record):
        """Send the declaration of ``record``, which has the certificate and
        its PIN in its context, extended by the modules which add
        declarations"""
        raise UserError(self.env._("Unknown declaration %s", self.declaration))

    def _action_send(self, certificate=False, certificate_name=False, pin=False):
        """Send with the certificate and the PIN of the dialog, or else the
        stored ones. A company which stores them keeps the ones of the dialog:
        with the transmission, a failed one doesn't store them."""
        self.ensure_one()
        if not (self.privacy_notice_confirmed or self.privacy_notice_read):
            raise UserError(self.env._("Please read the privacy information first."))
        record = self._get_record()
        record._check_eric_access()
        if certificate or not self.is_stored:
            if not certificate:
                raise UserError(
                    self.env._("Upload the certificate file of Mein ELSTER.")
                )
            if not pin:
                raise UserError(self.env._("Enter the PIN of the certificate."))
            company = record._get_eric_company().sudo()
            if company.l10n_de_eric_store_certificate:
                company.write(
                    {
                        "l10n_de_eric_certificate": certificate,
                        "l10n_de_eric_certificate_name": certificate_name,
                        "l10n_de_eric_pin": pin,
                    }
                )
            record = record.with_context(
                l10n_de_eric_certificate=base64.b64decode(certificate),
                l10n_de_eric_pin=pin,
            )
        self.env.user._l10n_de_eric_confirm_privacy_notice()
        self._send(record)
