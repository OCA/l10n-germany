# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from base64 import b64decode, b64encode
from hashlib import sha256

from fints.client import NeedRetryResponse

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import consteq, hmac


class OnlineBankStatementFintsTanMixin(models.AbstractModel):
    """A paused FinTS dialog, waiting for the confirmation of the user"""

    _name = "online.bank.statement.fints.tan.mixin"
    _description = "Confirmation of a FinTS dialog"

    # State of the paused FinTS dialog and of the TAN request
    dialog_data = fields.Binary(attachment=False)
    tan_data = fields.Binary(attachment=False)
    # The paused dialog is restored with pickle: only data signed by the
    # server may be restored, a user can write the wizard
    signature = fields.Char(readonly=True)
    decoupled = fields.Boolean(readonly=True)
    challenge = fields.Html(readonly=True, sanitize=True)
    challenge_image = fields.Image(readonly=True, attachment=False)
    challenge_hhduc = fields.Char(string="Flicker Code", readonly=True)
    tan = fields.Char(string="TAN")
    pending = fields.Boolean(
        readonly=True,
        help="The confirmation in the banking app is still pending.",
    )
    # The PIN of a provider without a stored PIN, entered for this dialog.
    # Never stored: the buttons pass it in their context, from which it is
    # shown again when the dialog is reopened, e.g. to enter a TAN.
    fints_pin = fields.Char(string="PIN", compute="_compute_fints_pin", readonly=False)
    # The login of a provider without a stored login, passed on the same way
    fints_login = fields.Char(
        string="Login", compute="_compute_fints_login", readonly=False
    )

    @api.depends_context("fints_pin")
    def _compute_fints_pin(self):
        self.fints_pin = self.env.context.get("fints_pin")

    @api.depends_context("fints_login")
    def _compute_fints_login(self):
        self.fints_login = self.env.context.get("fints_login")

    @api.model
    def _fints_login_context(self):
        """Return the context passing on the PIN and the login entered by the
        user"""
        return {
            key: self.env.context[key]
            for key in ("fints_pin", "fints_login")
            if self.env.context.get(key)
        }

    @api.model
    def _fints_without_login_data(self, action):
        """Return the action, without the PIN and login entered by the user. The web
        client passes the context of a button on to the action it returns,
        and keeps the context of a main action in the storage of the
        browser: the action is opened by a notification instead."""
        if not self._fints_login_context() or action.get("type") not in (
            "ir.actions.act_window",
            "ir.actions.act_url",
        ):
            return action
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": self.env._("Done."),
                "next": action,
            },
        }

    @api.model
    def _get_signature(self, provider, dialog_data, tan_data):
        """Return the signature of the paused dialog and of the TAN request
        of a provider, given as bytes"""
        message = ":".join(
            [
                str(provider.id),
                sha256(dialog_data).hexdigest(),
                sha256(tan_data).hexdigest(),
            ]
        )
        return hmac(
            self.env(su=True), "account_statement_import_online_fints.tan", message
        )

    @api.model
    def _fints_tan_request_values(self, provider, response, dialog_data):
        """Return the values of the paused dialog and of the TAN request"""
        tan_data = response.get_data()
        return {
            "dialog_data": b64encode(dialog_data),
            "tan_data": b64encode(tan_data),
            "signature": self._get_signature(provider, dialog_data, tan_data),
            # The decoupled flag gets lost by NeedTANResponse.get_data()
            "decoupled": response.decoupled,
            "challenge": response.challenge_html,
            "challenge_image": b64encode(response.challenge_matrix[1])
            if response.challenge_matrix
            else False,
            "challenge_hhduc": response.challenge_hhduc,
            "tan": False,
            "pending": False,
        }

    def _fints_tan_request(self, provider):
        """Return the paused dialog and the TAN request, after checking that
        the server signed them"""
        self.ensure_one()
        dialog_data = b64decode(self.dialog_data or b"")
        tan_data = b64decode(self.tan_data or b"")
        if not consteq(
            self.signature or "", self._get_signature(provider, dialog_data, tan_data)
        ):
            raise UserError(
                self.env._(
                    "The confirmation data of provider %s is invalid, click on "
                    "'Connect' again.",
                    provider.name,
                )
            )
        challenge = NeedRetryResponse.from_data(tan_data)
        challenge.decoupled = self.decoupled
        return dialog_data, challenge
