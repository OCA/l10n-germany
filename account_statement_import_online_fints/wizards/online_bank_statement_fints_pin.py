# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models
from odoo.exceptions import UserError


class OnlineBankStatementFintsPin(models.TransientModel):
    _name = "online.bank.statement.fints.pin"
    _inherit = "online.bank.statement.fints.tan.mixin"
    _description = "Enter the login data of a FinTS provider to connect it"

    provider_id = fields.Many2one(
        comodel_name="online.bank.statement.provider",
        required=True,
        ondelete="cascade",
    )
    fints_ask_pin = fields.Boolean(compute="_compute_fints_ask_pin")
    fints_ask_login = fields.Boolean(compute="_compute_fints_ask_pin")

    @api.depends("provider_id")
    def _compute_fints_ask_pin(self):
        for wizard in self:
            wizard.fints_ask_pin = not wizard.provider_id.fints_pin_set
            wizard.fints_ask_login = not wizard.provider_id.username

    def action_connect(self):
        self.ensure_one()
        if self.fints_ask_pin and not self.env.context.get("fints_pin"):
            raise UserError(self.env._("Enter the PIN."))
        if self.fints_ask_login and not self.env.context.get("fints_login"):
            raise UserError(self.env._("Enter the login."))
        return self.provider_id.action_fints_connect()
