# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import hashlib
import logging
import os
from functools import lru_cache

from lxml import etree
from markupsafe import Markup
from psycopg2 import errors

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import SQL, config

from ..tools.eric import (
    ERIC_DRUCKE,
    ERIC_GLOBAL_DATENARTVERSION_UNBEKANNT,
    ERIC_SENDE,
    ERIC_VALIDIERE,
    Eric,
    EricError,
)

_logger = logging.getLogger(__name__)

ELSTER_NAMESPACE = "http://www.elster.de/elsterxml/schema/v11"
# Testfall, der sofort nach Eingang in dem ELSTER-Annahmeserver gelöscht wird
TESTMERKER = "700000004"
# The server options and environment variables which point to ERiC
LIBRARY_OPTION = "l10n_de_eric_library"
LOG_PATH_OPTION = "l10n_de_eric_log_path"
# The server option and environment variable which point to the license of
# ERiC, lizenz.pdf, next to the library or one directory above it by default
LICENSE_OPTION = "l10n_de_eric_license"
LICENSE_FILE = "lizenz.pdf"
# The HerstellerID ELSTER assigned to the manufacturer of the software
HERSTELLER_ID_PARAM = "l10n_de_eric.hersteller_id"


@lru_cache(maxsize=8)
def _get_file_hash(path, inode, ctime_ns, mtime_ns, size):
    """Return the sha256 of the file at ``path``, cached while it doesn't
    change: a replaced file has another inode or change time, even if an
    archive keeps its modification time and size"""
    with open(path, "rb") as file:
        return hashlib.sha256(file.read()).hexdigest()


def add_element(parent, tag, text=None, **attrib):
    """Add the element ``tag`` of the ELSTER namespace to ``parent``"""
    element = etree.SubElement(parent, f"{{{ELSTER_NAMESPACE}}}{tag}", attrib)
    if text is not None:
        element.text = text
    return element


class L10nDeEricMixin(models.AbstractModel):
    """Send declarations of the records to ELSTER with ERiC. The models which
    inherit it have a company_id, unless they override _get_eric_company(),
    and the chatter of mail.thread. They implement the sending of their
    declarations with _eric_transmit() and _eric_transmission_received()."""

    _name = "l10n.de.eric.mixin"
    _description = "ELSTER Transmission with ERiC"

    eric_transmission_ids = fields.One2many(
        "l10n.de.eric.transmission",
        "res_id",
        string="ELSTER Transmissions",
        domain=lambda self: [("res_model", "=", self._name)],
        readonly=True,
    )
    is_eric_transmission_pending = fields.Boolean(
        "ELSTER Transmission Pending",
        compute="_compute_is_eric_transmission_pending",
        help="A transmission to ELSTER didn't finish: ELSTER may have received it",
    )
    is_eric_used = fields.Boolean(
        "ERiC Used",
        compute="_compute_is_eric_used",
        help="ERiC is configured on the server and sends the declarations",
    )

    def _compute_is_eric_used(self):
        self.is_eric_used = self._use_eric()

    @api.depends("eric_transmission_ids.state")
    def _compute_is_eric_transmission_pending(self):
        for record in self:
            record.is_eric_transmission_pending = any(
                record.eric_transmission_ids.mapped("is_pending")
            )

    @api.ondelete(at_uninstall=False)
    def _unlink_except_eric_transmission_pending(self):
        """ELSTER may have the declaration of a pending transmission: its
        record stays until it is checked"""
        for record in self:
            if record.is_eric_transmission_pending:
                raise UserError(
                    record.eric_transmission_ids.filtered("is_pending")[
                        :1
                    ]._get_pending_message()
                )

    def unlink(self):
        # a reference has no ondelete: remove the transmissions with them
        transmissions = self.sudo().eric_transmission_ids
        res = super().unlink()
        transmissions.unlink()
        return res

    @api.model
    def _get_eric_library(self):
        """Return the path of ERiC as configured on the server, never in the
        database: it points to a library which runs in the Odoo process"""
        return config.get(LIBRARY_OPTION) or os.environ.get(LIBRARY_OPTION.upper())

    @api.model
    def _get_eric_license_paths(self):
        """Return the paths where the license of ERiC is searched: the
        configured one, or else next to the library (as in a repository of
        the library) and one directory above it (as in the ERiC package)"""
        path = config.get(LICENSE_OPTION) or os.environ.get(LICENSE_OPTION.upper())
        if path:
            return [path]
        library = self._get_eric_library()
        if not library:
            return []
        directory = os.path.dirname(library)
        return [
            os.path.join(directory, LICENSE_FILE),
            os.path.normpath(os.path.join(directory, os.pardir, LICENSE_FILE)),
        ]

    @api.model
    def _get_eric_license_path(self):
        """Return the path of the license of the installed ERiC, None if it
        isn't found. Its Anhang 2 is the information of the tax administration
        on Articles 12 to 14 GDPR, which the users read before they send."""
        return next(
            (path for path in self._get_eric_license_paths() if os.path.isfile(path)),
            None,
        )

    @api.model
    def _get_eric_license_hash(self):
        """Return the sha256 of the license of ERiC, None without it: a user
        confirms having read a license, another one asks again"""
        path = self._get_eric_license_path()
        if not path:
            return None
        stat = os.stat(path)
        return _get_file_hash(
            path, stat.st_ino, stat.st_ctime_ns, stat.st_mtime_ns, stat.st_size
        )

    @api.model
    def _check_eric_license(self):
        """The license of ERiC requires to show its Anhang 2 to the users
        before they send: no sending without it"""
        if not self._get_eric_license_path():
            raise UserError(
                self.env._(
                    "The license of ERiC (%(file)s) isn't found in %(paths)s: "
                    "set %(option)s in the configuration file of the Odoo server "
                    "to its path. Its Anhang 2 is the privacy information users "
                    "read before they send.",
                    file=LICENSE_FILE,
                    paths=", ".join(self._get_eric_license_paths()) or "-",
                    option=LICENSE_OPTION,
                )
            )

    @api.model
    def _use_eric(self):
        """Whether ERiC sends the declarations: it is configured on the
        server"""
        return bool(self._get_eric_library())

    @api.model
    def _check_eric_configured(self):
        if not self._use_eric():
            raise UserError(
                self.env._(
                    "ERiC isn't configured: set %(option)s in the configuration "
                    "file of the Odoo server to the path of libericapi.so.",
                    option=LIBRARY_OPTION,
                )
            )

    @api.model
    def _get_eric_hersteller_id(self):
        """Return the HerstellerID of the settings, False without it"""
        return (
            self.env["ir.config_parameter"].sudo().get_param(HERSTELLER_ID_PARAM)
            or False
        )

    @api.model
    def _check_eric_hersteller_id(self):
        """ELSTER requires the HerstellerID in every transmission"""
        if not self._get_eric_hersteller_id():
            raise UserError(
                self.env._(
                    "Enter the ELSTER HerstellerID in the settings: ELSTER "
                    "requires it to receive a declaration from ERiC."
                )
            )

    @api.model
    def _get_eric(self):
        self._check_eric_configured()
        library = self._get_eric_library()
        log_path = config.get(LOG_PATH_OPTION) or os.environ.get(
            LOG_PATH_OPTION.upper()
        )
        return Eric(library, log_path)

    def _check_eric_access(self):
        """Only accounting administrators declare, the buttons hide it, the
        server makes sure of it"""
        if not self.env.user.has_group("account.group_account_manager"):
            raise AccessError(
                self.env._("Only accounting administrators can send to ELSTER.")
            )

    def _get_eric_company(self):
        """Return the company which declares the record"""
        self.ensure_one()
        return self.company_id

    def _is_eric_test(self):
        """Whether ERiC sends the declaration as a test, which doesn't
        declare it"""
        return self._use_eric() and self._get_eric_company().l10n_de_eric_test

    def _get_eric_country_name(self):
        """Return the country of the company in German, like the examples of
        ELSTER, whatever the language of the user. Without German loaded, it
        is the English name."""
        lang = self.env["res.lang"]._get_code("de_DE") or "en_US"
        country = self._get_eric_company().country_id
        return country.with_context(lang=lang).name or ""

    def _get_eric_datenlieferant(self):
        """Return the DatenLieferant of the TransferHeader: the address of the
        company, ELSTER requires name, street, zip and city. Its fields are
        name;street;house number;its addition;address addition;zip;city;
        country;phone;email, like the examples of the schema: a ";" of a
        value would shift the fields after it."""
        company = self._get_eric_company()
        partner = company.partner_id
        if not (partner.name and partner.street and partner.zip and partner.city):
            raise UserError(
                self.env._(
                    "Set the address of the company %(company)s first, ELSTER "
                    "requires name, street, zip and city.",
                    company=company.name,
                )
            )
        return ";".join(
            (value or "").replace(";", ",")
            for value in [
                partner.name[:45],
                partner.street[:30],
                "",
                "",
                "",
                partner.zip[:12],
                partner.city[:30],
                self._get_eric_country_name(),
                (partner.phone or "")[:20],
                (partner.email or "")[:70],
            ]
        )[:256]

    def _get_eric_product_version(self):
        """Return the version of the software for the Hersteller of the
        NutzdatenHeader"""
        module = (
            self.env["ir.module.module"]
            .sudo()
            .search([("name", "=", "l10n_de_eric")], limit=1)
        )
        return module.latest_version or "1"

    def _get_eric_envelope(self, verfahren, datenart, empfaenger, nutzdaten):
        """Return the ELSTER XML for ERiC: ``nutzdaten`` (an element) in the
        envelope of a transmission to ``empfaenger``, a tuple of the id and
        the content of the Empfaenger of the NutzdatenHeader"""
        self.ensure_one()
        sub = add_element
        elster = etree.Element(
            f"{{{ELSTER_NAMESPACE}}}Elster", nsmap={None: ELSTER_NAMESPACE}
        )
        transfer_header = sub(elster, "TransferHeader", version="11")
        sub(transfer_header, "Verfahren", verfahren)
        sub(transfer_header, "DatenArt", datenart)
        sub(transfer_header, "Vorgang", "send-Auth")
        if self._get_eric_company().l10n_de_eric_test:
            sub(transfer_header, "Testmerker", TESTMERKER)
        sub(transfer_header, "HerstellerID", self._get_eric_hersteller_id())
        sub(transfer_header, "DatenLieferant", self._get_eric_datenlieferant())
        datei = sub(transfer_header, "Datei")
        sub(datei, "Verschluesselung", "CMSEncryptedData")
        sub(datei, "Kompression", "GZIP")

        nutzdatenblock = sub(sub(elster, "DatenTeil"), "Nutzdatenblock")
        nutzdaten_header = sub(nutzdatenblock, "NutzdatenHeader", version="11")
        sub(nutzdaten_header, "NutzdatenTicket", str(self.id))
        empfaenger_id, empfaenger_text = empfaenger
        sub(nutzdaten_header, "Empfaenger", empfaenger_text, id=empfaenger_id)
        hersteller = sub(nutzdaten_header, "Hersteller")
        sub(hersteller, "ProduktName", "Odoo")
        sub(hersteller, "ProduktVersion", self._get_eric_product_version())
        sub(nutzdatenblock, "Nutzdaten")
        # ERiC reads the Nutzdaten on their own: their root element must
        # declare its namespace, even if it is the one of the envelope, which
        # lxml would drop as redundant
        return etree.tostring(elster, xml_declaration=True, encoding="UTF-8").replace(
            b"<Nutzdaten/>",
            b"<Nutzdaten>"
            + etree.tostring(nutzdaten, encoding="UTF-8", xml_declaration=False)
            + b"</Nutzdaten>",
        )

    def _get_eric_messages(self, result):
        """Return the texts of the errors and notes of ERiC and ELSTER, without
        the confirmations of ELSTER: their code is 0"""
        texts = []
        for xml in (result.response, result.server_response):
            if not xml:
                continue
            try:
                root = etree.fromstring(xml.encode())
            except etree.XMLSyntaxError:
                continue
            texts += [
                text.strip()
                for text in root.xpath(
                    "//*[local-name()='Text']"
                    "[not(../*[local-name()='Code'] = '0')]/text()"
                )
                if text.strip()
            ]
        return texts

    def _eric_process(self, xml, datenart_version, flags, certificate=None, pin=None):
        self.ensure_one()
        try:
            with self._get_eric().session() as eric:
                result = eric.process(
                    xml,
                    datenart_version,
                    flags,
                    certificate=certificate,
                    pin=pin,
                )
        except EricError as error:
            raise UserError(
                self.env._("ERiC failed: %(error)s", error=error.message)
            ) from error
        if result.code == ERIC_GLOBAL_DATENARTVERSION_UNBEKANNT:
            # each Datenartversion is a plugin of ERiC, e.g.
            # plugins/libcheckUStVA_2026.so: the installed ERiC is too old for
            # it, or its plugins directory is missing or unreadable
            raise UserError(
                self.env._(
                    "The ERiC of the server can't process %(version)s: update "
                    "ERiC to a version which supports it, and keep its plugins "
                    "directory next to libericapi.so.",
                    version=datenart_version,
                )
            )
        if not result.ok:
            raise UserError(
                "\n".join(
                    [self.env._("ELSTER rejected the declaration: %s", result.message)]
                    + self._get_eric_messages(result)
                )
            )
        return result

    def _eric_attach_pdf(self, result, name):
        """Attach the PDF ERiC printed: one, as the declaration is sent in one
        Nutzdatenblock. Nothing if ERiC printed none."""
        pdf = next(iter(result.pdfs.values()), None)
        if not pdf:
            return self.env["ir.attachment"]
        return self.env["ir.attachment"].create(
            {
                "name": f"{name}.pdf",
                "raw": pdf,
                "mimetype": "application/pdf",
                "res_model": self._name,
                "res_id": self.id,
            }
        )

    def _eric_lock(self):
        """Lock the records before they are sent: no other transaction can
        change them until the sending is committed. Otherwise a serialization
        failure after the sending rolls it back, and Odoo retries it: ELSTER
        receives the declaration twice."""
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute(
                    SQL(
                        "SELECT id FROM %s WHERE id IN %s FOR NO KEY UPDATE NOWAIT",
                        SQL.identifier(self._table),
                        tuple(self.ids),
                    )
                )
        except errors.LockNotAvailable:
            raise UserError(
                self.env._(
                    "Another user is changing the declaration, try again in a "
                    "moment."
                )
            ) from None

    def _eric_commit(self, function):
        """Call ``function`` with the record in a cursor of its own and
        commit it at once, whatever happens to the current transaction"""
        registry = self.env.registry
        with registry.cursor() as cr:
            # don't wait for a lock: an error is better than a stuck sending.
            # Not in test mode: the cursor shares the transaction of the test.
            if not registry.in_test_mode():
                cr.execute("SET LOCAL lock_timeout = '10s'")
            record = self.with_env(self.env(cr=cr)).sudo()
            result = function(record)
            record.env.flush_all()
        self.env["l10n.de.eric.transmission"].invalidate_model()
        self.invalidate_recordset(["eric_transmission_ids"])
        return result

    def _get_eric_pending_transmission(self, name):
        self.ensure_one()
        return self.eric_transmission_ids.filtered(
            lambda transmission: transmission.is_pending and transmission.name == name
        )[:1]

    def _check_eric_not_pending(self, name):
        """Refuse to send ``name`` while ELSTER may have received it"""
        pending = self._get_eric_pending_transmission(name)
        if pending:
            raise UserError(pending._get_pending_message())

    def _eric_start_transmission(self, name):
        """Record the transmission of ``name`` before ERiC sends it: if the
        transaction which sends it fails, the record shows that ELSTER may
        have received it"""

        def start(record):
            record._check_eric_not_pending(name)
            return (
                record.env["l10n.de.eric.transmission"]
                .create({"res_model": record._name, "res_id": record.id, "name": name})
                .id
            )

        return self.env["l10n.de.eric.transmission"].browse(self._eric_commit(start))

    def _eric_update_transmission(self, transmission, vals):
        """Update or, without ``vals``, delete the ``transmission`` at once"""

        def update(record):
            transmission_record = transmission.with_env(record.env)
            if vals:
                transmission_record.write(vals)
            else:
                transmission_record.unlink()

        self._eric_commit(update)

    def _eric_transmit(self, xml, datenart_version, certificate, pin, name):
        """Send ``xml`` to ELSTER and return the transfer ticket, the attached
        transmission protocol and the notes of ERiC and ELSTER. ELSTER has
        the declaration once ERiC sent it, which can't be undone: a failure
        afterwards becomes a note, the caller goes on as sent. A transmission
        which isn't a test is recorded at once, see l10n.de.eric.transmission."""
        self._eric_lock()
        transmission = (
            self.env["l10n.de.eric.transmission"]
            if self._is_eric_test()
            else self._eric_start_transmission(name)
        )
        try:
            result = self._eric_process(
                xml,
                datenart_version,
                ERIC_VALIDIERE | ERIC_SENDE | ERIC_DRUCKE,
                certificate=certificate,
                pin=pin,
            )
        except Exception:
            # ERiC failed or ELSTER rejected it: nothing is declared
            if transmission:
                self._eric_discard_transmission(transmission)
            raise
        try:
            with self.env.cr.savepoint():
                ticket, protocol, notes = self._eric_read_transmission(result, name)
        except Exception as error:
            _logger.exception("ELSTER received %s, its answer failed", name)
            ticket, protocol, notes = (
                False,
                self.env["ir.attachment"],
                [
                    self.env._(
                        "ELSTER received %(name)s, but its answer couldn't be "
                        "read: %(error)s Check the transmission in Mein ELSTER.",
                        name=name,
                        error=error.args[0] if error.args else repr(error),
                    )
                ],
            )
        if transmission:
            self._eric_update_transmission(
                transmission, {"state": "received", "transfer_ticket": ticket}
            )
            # the current transaction doesn't see the transmission, which
            # was committed after it began: it's done once it commits
            self.env.cr.postcommit.add(
                lambda: self._eric_done_transmission(transmission)
            )
        return ticket, protocol, notes

    def _eric_discard_transmission(self, transmission):
        """ERiC didn't send ``transmission``: remove it. If this fails, the
        error of ERiC is kept for the user and the transmission stays
        pending: marking it not received lets the declaration be sent
        again."""
        try:
            self._eric_update_transmission(transmission, None)
        except Exception:
            _logger.exception("%s couldn't be discarded", transmission.name)

    def _eric_done_transmission(self, transmission):
        """The transaction which sent ``transmission`` committed: Odoo
        recorded it. If this fails, the transmission stays pending: marking it
        received completes it."""
        try:
            self._eric_update_transmission(transmission, {"state": "done"})
        except Exception:
            _logger.exception("%s couldn't be marked as done", transmission.name)

    def _eric_read_transmission(self, result, name):
        """Return the transfer ticket, the attached transmission protocol and
        the notes of the ``result`` of a transmission"""
        # ERiC 44 returns the ticket only in the answer of the server
        tickets = (
            etree.fromstring(result.server_response.encode()).xpath(
                "//*[local-name()='TransferTicket']/text()"
            )
            if result.server_response
            else []
        )
        return (
            tickets[0] if tickets else False,
            self._eric_attach_pdf(result, f"{name}_Protokoll"),
            self._get_eric_messages(result),
        )

    def _eric_transmission_received(self, transmission):
        """Mein ELSTER shows the declaration of the pending ``transmission``:
        record it as if the transmission had finished, without sending it.
        Implemented by the models which send declarations."""
        raise UserError(
            self.env._("%(name)s can't be marked as received.", name=transmission.name)
        )

    def _get_eric_transmission_body(self, title, ticket, notes):
        lines = [title]
        if ticket:
            lines.append(self.env._("Transfer ticket: %s", ticket))
        return Markup("<br/>").join(lines + notes)

    def _eric_post_test_transmission(self, name, ticket, protocol, notes):
        """Post a test transmission: it doesn't declare anything"""
        self.message_post(
            body=self._get_eric_transmission_body(
                self.env._("ELSTER received %s as a test, it isn't declared.", name),
                ticket,
                notes,
            ),
            attachment_ids=protocol.ids,
        )

    def _get_eric_credentials(self):
        """Return the certificate and its PIN: given in the dialog, or else
        stored on the company. None if there are neither, or if the user
        didn't confirm the privacy information of the license of the installed
        ERiC yet: the dialog asks for it."""
        if not self.env.user._l10n_de_eric_is_privacy_notice_confirmed():
            return None
        context = self.env.context
        if context.get("l10n_de_eric_certificate") and context.get("l10n_de_eric_pin"):
            return context["l10n_de_eric_certificate"], context["l10n_de_eric_pin"]
        return self._get_eric_company()._l10n_de_eric_get_stored_credentials()

    def _get_eric_send_action(self, declaration):
        """Return the dialog which asks for the certificate and its PIN, and
        sends ``declaration`` of the record when it is saved"""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "l10n.de.eric.send",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_res_model": self._name,
                "default_res_id": self.id,
                "default_declaration": declaration,
                # saving the dialog sends
                "l10n_de_eric_send": True,
            },
        }
