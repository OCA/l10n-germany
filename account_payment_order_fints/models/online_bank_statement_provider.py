# Copyright 2026 Agent ERP GmbH
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import models

from .fints_payment_client import FinTSPaymentClient


class OnlineBankStatementProvider(models.Model):
    _inherit = "online.bank.statement.provider"

    def _fints_get_client_class(self):
        """The payment client extends the client of the statements, so the
        same client state serves both"""
        client_class = super()._fints_get_client_class()
        if issubclass(client_class, FinTSPaymentClient):
            return client_class
        return type("FinTSPaymentClient", (FinTSPaymentClient, client_class), {})
