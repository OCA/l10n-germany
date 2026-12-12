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

    # State of the paused FinTS dialog and of the TAN request. The dialog
    # includes the PIN: it is stored encrypted, like the PIN of the provider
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
    # shown again when the dialog is reopened, e.g. to enter a TAN. The inverse
    # keeps the value of a new dialog, which the client saves before the
    # button: without one, the value given to create() is dropped.
    fints_pin = fields.Char(
        string="PIN",
        compute="_compute_fints_pin",
        inverse="_inverse_fints_pin",
        readonly=False,
    )
    # The login of a provider without a stored login, passed on the same way
    fints_login = fields.Char(
        string="Login",
        compute="_compute_fints_login",
        inverse="_inverse_fints_pin",
        readonly=False,
    )

    @api.depends_context("fints_pin")
    def _compute_fints_pin(self):
        self.fints_pin = self.env.context.get("fints_pin")

    @api.depends_context("fints_login")
    def _compute_fints_login(self):
        self.fints_login = self.env.context.get("fints_login")

    def _inverse_fints_pin(self):
        """Never stored"""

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
    def _fints_signed_fields(self):
        """Return the fields which steer the resumed dialog: the user can
        write every field of the wizard, the signature makes sure that the
        server set them. Extend it with the fields of a dialog of your own."""
        return ["dialog_data", "tan_data", "decoupled"]

    @api.model
    def _get_signature(self, provider, values):
        """Return the signature of the values of the signed fields of a
        paused dialog of the provider, as given to create() or as read"""
        parts = [str(provider.id)]
        for name in self._fints_signed_fields():
            value = values.get(name)
            if isinstance(value, models.BaseModel):
                value = value.id
            if isinstance(value, bytes):
                value = value.decode()
            parts.append(sha256(str(value or "").encode()).hexdigest())
        return hmac(
            self.env(su=True),
            "account_statement_import_online_fints.tan",
            ":".join(parts),
        )

    def _fints_signature_valid(self, provider):
        """Return whether the server signed the dialog of the wizard"""
        self.ensure_one()
        values = {name: self[name] for name in self._fints_signed_fields()}
        return consteq(self.signature or "", self._get_signature(provider, values))

    @api.model
    def _fints_tan_request_values(self, provider, response, dialog_data):
        """Return the values of the paused dialog and of the TAN request"""
        values = {
            "dialog_data": b64encode(provider._fints_encrypt(dialog_data).encode()),
            "tan_data": b64encode(response.get_data()),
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
        values["signature"] = self._get_signature(provider, values)
        return values

    def _fints_forget_dialog(self):
        """Remove the paused dialog, which includes the PIN, as soon as it
        is not needed anymore, instead of leaving it to the vacuum of the
        transient records"""
        self.write(
            {"dialog_data": False, "tan_data": False, "signature": False, "tan": False}
        )

    def _fints_tan_request(self, provider):
        """Return the paused dialog and the TAN request, after checking that
        the server signed them"""
        self.ensure_one()
        dialog_data = None
        if self._fints_signature_valid(provider):
            dialog_data = provider._fints_decrypt(
                b64decode(self.dialog_data or b"").decode()
            )
        if dialog_data is None:
            # Not signed by the server, or encrypted with another key
            raise UserError(
                self.env._(
                    "The confirmation data of provider %s is invalid, click on "
                    "'Connect' again.",
                    provider.name,
                )
            )
        challenge = NeedRetryResponse.from_data(b64decode(self.tan_data or b""))
        challenge.decoupled = self.decoupled
        return dialog_data, challenge
