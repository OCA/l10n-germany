# Copyright 2026 Humanilog (https://humanilog.org)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, models


class AccountMove(models.Model):
    _inherit = "account.move"

    @api.depends_context("lang")
    def _compute_taxes_legal_notes(self):
        return super()._compute_taxes_legal_notes()
