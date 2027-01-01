# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class L10nDeEricSend(models.TransientModel):
    _inherit = "l10n.de.eric.send"

    declaration = fields.Selection(
        selection_add=[("ustva", "Umsatzsteuer-Voranmeldung")],
        ondelete={"ustva": "cascade"},
    )

    def _send(self, record):
        if self.declaration == "ustva":
            return record.action_post()
        return super()._send(record)
