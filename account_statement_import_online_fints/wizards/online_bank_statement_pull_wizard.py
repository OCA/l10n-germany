# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models

from ..exceptions import FinTSAccessError, FinTSTanRequest
from ..models.online_bank_statement_provider import PREFETCHED_CACHE_KEY


class OnlineBankStatementPullWizard(models.TransientModel):
    _name = "online.bank.statement.pull.wizard"
    _inherit = [
        "online.bank.statement.pull.wizard",
        "online.bank.statement.fints.tan.mixin",
    ]

    fints_ask_pin = fields.Boolean(compute="_compute_fints_ask_pin")
    fints_ask_login = fields.Boolean(compute="_compute_fints_ask_pin")
    # The fetch paused for a TAN
    fints_action = fields.Char(readonly=True)
    fints_stage = fields.Char(readonly=True)
    fints_start_date = fields.Date(readonly=True)
    fints_end_date = fields.Date(readonly=True)

    @api.depends_context("active_model", "active_id")
    def _compute_fints_ask_pin(self):
        for wizard in self:
            provider = self.env["online.bank.statement.provider"]
            if self.env.context.get("active_model"):
                provider = wizard._get_provider()
            fints = provider.service == "fints"
            wizard.fints_ask_pin = fints and not provider.fints_pin_set
            wizard.fints_ask_login = fints and not provider.username

    def action_pull(self):
        return self._fints_pull("action_pull")

    def action_debug(self):
        return self._fints_pull("action_debug")

    def _fints_pull(self, action):
        """Pull, asking for a TAN if the bank asks for one"""
        self.ensure_one()
        try:
            return self._fints_without_login_data(
                getattr(
                    super(
                        OnlineBankStatementPullWizard,
                        self.with_context(fints_interactive=True),
                    ),
                    action,
                )()
            )
        except FinTSTanRequest as request:
            return self._fints_show_tan_request(action, request)
        except FinTSAccessError as error:
            return self._fints_access_notification(error)

    def _fints_show_tan_request(self, action, request, pending=False):
        """Show the TAN request in the wizard"""
        provider = self._get_provider()
        self.write(
            {
                **self._fints_tan_request_values(
                    provider, request.response, request.dialog_data
                ),
                "pending": pending,
                "fints_action": action,
                "fints_stage": request.stage,
                "fints_start_date": request.start_date,
                "fints_end_date": request.end_date,
            }
        )
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Confirm Bank Access"),
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
            "context": {
                "active_model": self.env.context.get("active_model"),
                "active_id": self.env.context.get("active_id"),
                **self._fints_login_context(),
            },
        }

    def action_fints_confirm(self):
        """Resume the fetch with the TAN, then import the transactions without
        contacting the bank again"""
        self.ensure_one()
        provider = self._get_provider().with_context(fints_interactive=True)
        paused = self._fints_tan_request(provider)
        try:
            data = provider._fints_run_fetch(
                provider._fints_get_client(),
                self.fints_start_date,
                self.fints_end_date,
                paused=paused,
                stage=self.fints_stage,
                tan=self.tan,
            )
        except FinTSTanRequest as request:
            # Still the same decoupled confirmation, which is not done yet
            pending = self.decoupled and request.response.decoupled
            return self._fints_show_tan_request(self.fints_action, request, pending)
        except FinTSAccessError as error:
            return self._fints_access_notification(error)
        self.env.cr.cache[PREFETCHED_CACHE_KEY] = {provider.id: data}
        return getattr(self, self.fints_action)()

    def _fints_access_notification(self, error):
        """Show the error instead of raising it, which would roll back the
        state of the provider: its client data, its connection state and the
        message to its followers"""
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "warning",
                "title": self.env._("No Access to the Bank"),
                "message": error.args[0],
                "sticky": True,
                "next": {"type": "ir.actions.act_window_close"},
            },
        }
