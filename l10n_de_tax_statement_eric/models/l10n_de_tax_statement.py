# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging

from lxml import etree

from odoo import fields, models
from odoo.exceptions import UserError

from odoo.addons.l10n_de_eric.tools.eric import ERIC_VALIDIERE

_logger = logging.getLogger(__name__)


class L10nDeTaxStatement(models.Model):
    _name = "l10n.de.tax.statement"
    _inherit = ["l10n.de.tax.statement", "l10n.de.eric.mixin"]

    eric_transfer_ticket = fields.Char(
        "ELSTER Transfer Ticket",
        copy=False,
        readonly=True,
        help="The ticket ELSTER returned for the transmission of the statement",
    )
    eric_protocol_id = fields.Many2one(
        "ir.attachment",
        string="ELSTER Transmission Protocol",
        copy=False,
        readonly=True,
        help="The protocol ERiC printed for the transmission of the statement",
    )
    eric_notes = fields.Text(
        "ELSTER Notes",
        copy=False,
        readonly=True,
        help="The notes of ERiC and ELSTER on the transmission of the statement",
    )

    def _check_eric_access(self):
        self._check_post_access()

    def _get_eric_datenart_version(self):
        return f"UStVA_{self.year}"

    def _get_eric_nutzdaten(self):
        """Return the Anmeldungssteuern of the XML export with the HerstellerID
        in Kz09: the upload in Mein ELSTER doesn't need it, ERiC requires it"""
        anmeldungssteuern = etree.fromstring(self._get_elster_xml())
        namespace = etree.QName(anmeldungssteuern).namespace
        anmeldung = anmeldungssteuern.find(
            f"{{{namespace}}}Steuerfall/{{{namespace}}}Umsatzsteuervoranmeldung"
        )
        # the schema puts Kz09 after the tax number and the W-IdNr.
        previous = anmeldung.find(f"{{{namespace}}}WIdNr")
        if previous is None:
            previous = anmeldung.find(f"{{{namespace}}}Steuernummer")
        kz09 = etree.Element(f"{{{namespace}}}Kz09")
        kz09.text = self._get_eric_hersteller_id()
        previous.addnext(kz09)
        return anmeldungssteuern

    def _get_eric_xml(self):
        """Return the statement as ELSTER XML for ERiC: the Anmeldungssteuern of
        the XML export in the envelope of a transmission"""
        self.ensure_one()
        steuernummer = self._get_elster_steuernummer()
        return self._get_eric_envelope(
            "ElsterAnmeldung",
            "UStVA",
            # the Bundesfinanzamtsnummer are the first four digits of the tax
            # number
            ("F", steuernummer[:4]),
            self._get_eric_nutzdaten(),
        )

    def _get_eric_name(self):
        return f"UStVA_{self.year}_{self.period}"

    def _check_eric(self):
        """Let ERiC validate the statement before it is sent: the posting
        reports its errors before it asks for the certificate"""
        self._check_eric_hersteller_id()
        self._check_eric_license()
        self._check_eric_not_pending(self._get_eric_name())
        self._eric_process(
            self._get_eric_xml(), self._get_eric_datenart_version(), ERIC_VALIDIERE
        )

    def _check_post(self):
        res = super()._check_post()
        if self._use_eric():
            self._check_eric()
        return res

    def action_post(self):
        """Without the certificate the posting asks for it first: the dialog
        posts the statement again with it"""
        self.ensure_one()
        if self._use_eric() and not self._get_eric_credentials():
            self._check_post()
            return self._get_eric_send_action("ustva")
        return super().action_post()

    def _action_post(self):
        """Send the statement to ELSTER before it is posted, the posting
        gets the transmission protocol. A test transmission doesn't post
        it."""
        if not self._use_eric():
            return super()._action_post()
        credentials = self._get_eric_credentials()
        if not credentials:
            raise UserError(self.env._("Upload the certificate file of Mein ELSTER."))
        ticket, protocol, notes = self._eric_transmit(
            self._get_eric_xml(),
            self._get_eric_datenart_version(),
            *credentials,
            self._get_eric_name(),
        )
        if self._is_eric_test():
            self._eric_post_test_transmission(
                self._get_eric_name(), ticket, protocol, notes
            )
            return
        self.write(
            {
                "eric_transfer_ticket": ticket,
                "eric_protocol_id": protocol.id,
                "eric_notes": "\n".join(notes),
            }
        )
        return super()._action_post()

    def _eric_transmission_received(self, transmission):
        """Mein ELSTER shows the statement of the pending ``transmission``:
        post it without sending it, extended by the modules which send other
        declarations"""
        self.ensure_one()
        if transmission.name != self._get_eric_name():
            return super()._eric_transmission_received(transmission)
        if self.state == "posted":
            # posted, only the transmission wasn't marked as done
            return
        self._check_draft()
        self.write(
            {
                "eric_transfer_ticket": transmission.transfer_ticket,
                "eric_notes": self.env._(
                    "Its transmission didn't finish, Mein ELSTER shows that "
                    "ELSTER received it."
                ),
            }
        )
        # super(): the posting of l10n_de_tax_statement, the overrides which
        # send don't run
        super()._action_post()
        self._post_posting_message()

    def _post_posting_message(self):
        """A test transmission doesn't post the statement: its message is
        posted already. A sent statement stays posted if the message fails,
        the ticket, protocol and notes are kept on it."""
        if self._is_eric_test():
            return
        if not self._use_eric():
            return super()._post_posting_message()
        try:
            with self.env.cr.savepoint():
                return super()._post_posting_message()
        except Exception:
            _logger.exception("The message of the posted %s failed", self)

    def _get_posting_message(self):
        if not self._use_eric():
            return super()._get_posting_message()
        return self._get_eric_transmission_body(
            self.env._("The statement is posted and sent to ELSTER."),
            self.eric_transfer_ticket,
            (self.eric_notes or "").splitlines(),
        )

    def _get_posting_attachments(self):
        """The transmission protocol: ERiC sent the statement, there is
        nothing to upload"""
        if not self._use_eric():
            return super()._get_posting_attachments()
        return self.eric_protocol_id
