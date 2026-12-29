# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class L10nDeEricSend(models.TransientModel):
    _inherit = "l10n.de.eric.send"

    declaration = fields.Selection(
        selection_add=[("zm", "Zusammenfassende Meldung")],
        ondelete={"zm": "cascade"},
    )

    def _send(self, record):
        if self.declaration == "zm":
            return record.action_zm_eric_send()
        return super()._send(record)
