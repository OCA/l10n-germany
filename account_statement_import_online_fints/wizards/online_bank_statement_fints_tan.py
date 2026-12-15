# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from fints.client import NeedTANResponse

from odoo import fields, models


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

    def action_confirm(self):
        self.ensure_one()
        provider = self.provider_id
        dialog_data, challenge = self._fints_tan_request(provider)
        client = provider._fints_get_client()
        with client.resume_dialog(dialog_data):
            response = client.send_tan(challenge, self.tan or "")
            if not isinstance(response, NeedTANResponse):
                response = provider._fints_continue_connect(client, response)
            if response:
                dialog_data = client.pause_dialog()
        if response:
            action = provider._fints_request_tan(client, response, dialog_data)
            # Still the same decoupled confirmation, which is not done yet
            if self.decoupled and response.decoupled:
                self.env[action["res_model"]].browse(action["res_id"]).pending = True
            return action
        return provider._fints_connected(client)
