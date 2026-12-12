# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from fints.client import NeedTANResponse
from fints.exceptions import FinTSDialogAbortedError, FinTSError

from odoo import fields, models
from odoo.exceptions import UserError


class OnlineBankStatementFintsTan(models.TransientModel):
    _name = "online.bank.statement.fints.tan"
    _inherit = "online.bank.statement.fints.tan.mixin"
    _description = "Confirm the bank access of a FinTS provider"

    provider_id = fields.Many2one(
        comodel_name="online.bank.statement.provider",
        required=True,
        ondelete="cascade",
    )
    dialog_data = fields.Binary(required=True)
    tan_data = fields.Binary(required=True)

    def _fints_forget_dialog(self):
        # The dialog is required: the wizard is of no use without it
        self.unlink()

    def action_confirm(self):
        self.ensure_one()
        provider = self.provider_id
        dialog_data, challenge = self._fints_tan_request(provider)
        client = provider._fints_get_client()
        try:
            with client.resume_dialog(dialog_data):
                response = client.send_tan(challenge, self.tan or "")
                if not isinstance(response, NeedTANResponse):
                    response = provider._fints_continue_connect(client, response)
                if response:
                    dialog_data = client.pause_dialog()
        except FinTSDialogAbortedError as error:
            # E.g. a wrong TAN: the bank ended the dialog
            raise UserError(
                self.env._(
                    "The bank rejected the TAN for provider %(name)s, connect "
                    "again: %(error)s",
                    name=provider.name,
                    error=error,
                )
            ) from error
        except FinTSError as error:
            raise provider._fints_user_error(error) from error
        # Still the same decoupled confirmation, which is not done yet
        pending = self.decoupled and response and response.decoupled
        self._fints_forget_dialog()
        if response:
            action = provider._fints_request_tan(client, response, dialog_data)
            if pending:
                self.env[action["res_model"]].browse(action["res_id"]).pending = True
            return action
        return provider._fints_connected(client)
