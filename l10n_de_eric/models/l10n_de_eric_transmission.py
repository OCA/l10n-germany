# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL, format_datetime

# a transmission in these states may have reached ELSTER, Odoo doesn't know
PENDING_STATES = ("started", "received")


class L10nDeEricTransmission(models.Model):
    """A transmission of a declaration of a record to ELSTER. It is
    recorded in a cursor of its own, which commits at once: ELSTER keeps the
    declaration even if the transaction which sent it fails afterwards, the
    record keeps it from being sent twice."""

    _name = "l10n.de.eric.transmission"
    _description = "ELSTER Transmission"
    _order = "id desc"

    res_model = fields.Char(
        "Model", required=True, readonly=True, index=True, help="The model sent"
    )
    res_id = fields.Many2oneReference(
        "Record",
        model_field="res_model",
        required=True,
        readonly=True,
        index=True,
        help="The record whose declaration was sent",
    )
    name = fields.Char(
        "Declaration",
        required=True,
        readonly=True,
        help="The declaration sent, e.g. UStVA_2026_01",
    )
    state = fields.Selection(
        [
            ("started", "Started"),
            ("received", "Received"),
            ("done", "Done"),
            ("failed", "Not Received"),
        ],
        required=True,
        readonly=True,
        default="started",
        help="Started: ERiC sends the declaration, or the transmission was "
        "interrupted. Received: ELSTER received it, but Odoo couldn't record "
        "it. Done: ELSTER received it and Odoo recorded it. Not Received: "
        "Mein ELSTER shows it wasn't received.",
    )
    transfer_ticket = fields.Char("ELSTER Transfer Ticket", readonly=True)
    is_pending = fields.Boolean(compute="_compute_is_pending")

    def init(self):
        # one pending transmission per declaration of a record
        self.env.cr.execute(
            SQL(
                "CREATE UNIQUE INDEX IF NOT EXISTS %s "
                "ON %s (res_model, res_id, name) WHERE state IN %s",
                SQL.identifier(f"{self._table}_pending_uniq"),
                SQL.identifier(self._table),
                PENDING_STATES,
            )
        )

    @api.depends("state")
    def _compute_is_pending(self):
        for transmission in self:
            transmission.is_pending = transmission.state in PENDING_STATES

    def _get_record(self):
        self.ensure_one()
        return self.env[self.res_model].browse(self.res_id)

    def _get_pending_message(self):
        self.ensure_one()
        return self.env._(
            "ELSTER may have received %(name)s already: its transmission "
            "started by %(user)s on %(date)s didn't finish. Check it in Mein "
            "ELSTER and mark it on the tab ELSTER of %(record)s.",
            name=self.name,
            record=self._get_record().display_name,
            user=self.create_uid.name,
            date=format_datetime(self.env, self.create_date),
        )

    def _check_pending(self):
        for transmission in self:
            if not transmission.is_pending:
                raise UserError(
                    self.env._(
                        "The transmission %(name)s isn't pending.",
                        name=transmission.name,
                    )
                )

    def action_received(self):
        """Mein ELSTER shows the declaration: record it as if the transmission
        had finished"""
        for transmission in self:
            transmission._get_record()._check_eric_access()
        self._check_pending()
        for transmission in self:
            transmission._get_record()._eric_transmission_received(transmission)
        self.state = "done"
        return True

    def action_not_received(self):
        """Mein ELSTER doesn't show the declaration: it can be sent again"""
        for transmission in self:
            transmission._get_record()._check_eric_access()
        self._check_pending()
        self.state = "failed"
        for transmission in self:
            transmission._get_record().message_post(
                body=self.env._(
                    "ELSTER didn't receive %(name)s, it can be sent again.",
                    name=transmission.name,
                )
            )
        return True
