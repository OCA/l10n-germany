# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
from unittest.mock import patch

from lxml import etree
from psycopg2 import errors

from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged
from odoo.tools import config, mute_logger

from odoo.addons.l10n_de_eric.models.l10n_de_eric_mixin import (
    HERSTELLER_ID_PARAM,
    LICENSE_OPTION,
)
from odoo.addons.l10n_de_eric.tests.common import HINT_RESPONSE, EricFakeCase
from odoo.addons.l10n_de_eric.tools.eric import (
    ERIC_GLOBAL_DATENARTVERSION_UNBEKANNT,
    ERIC_SENDE,
)

ELSTER = "{http://www.elster.de/elsterxml/schema/v11}"
USTVA = "{http://finkonsens.de/elster/elsteranmeldung/ustva/v2025}"
NO_TICKET_RESPONSE = """<?xml version="1.0" encoding="UTF-8"?>
<Elster xmlns="http://www.elster.de/elsterxml/schema/v11">
  <TransferHeader version="11"/>
</Elster>"""


@tagged("-at_install", "post_install")
class TestEric(EricFakeCase):
    declaration = "ustva"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env["res.company"].create(
            {
                "name": "Test company",
                "country_id": cls.env.ref("base.de").id,
                "state_id": cls.env.ref("base.state_de_bw").id,
                "currency_id": cls.env.ref("base.EUR").id,
                "street": "Testgasse 13",
                "zip": "08151",
                "city": "Musterstadt",
            }
        )
        cls.company.l10n_de_stnr = "93815/08152"
        cls.env.company = cls.company
        cls.env.user.company_ids |= cls.company
        cls.env.user.company_id = cls.company
        cls.env["ir.config_parameter"].sudo().set_param(HERSTELLER_ID_PARAM, "12345")
        cls.statement = cls.env["l10n.de.tax.statement"].create(
            {"year": 2025, "period": "41"}
        )
        cls.statement.action_update()
        cls.record = cls.statement

    def _get_dialog_context(self):
        """The context of the dialog of the statement, saving it doesn't
        send"""
        context = self.statement._get_eric_send_action("ustva")["context"]
        return dict(context, l10n_de_eric_send=False)

    def test_eric_xml(self):
        root = etree.fromstring(self.statement._get_eric_xml())
        self.assertEqual(root.tag, f"{ELSTER}Elster")
        header = root.find(f"{ELSTER}TransferHeader")
        self.assertEqual(header.findtext(f"{ELSTER}Verfahren"), "ElsterAnmeldung")
        self.assertEqual(header.findtext(f"{ELSTER}DatenArt"), "UStVA")
        self.assertEqual(header.findtext(f"{ELSTER}HerstellerID"), "12345")
        self.assertIsNone(header.find(f"{ELSTER}Testmerker"))
        self.assertEqual(
            header.findtext(f"{ELSTER}DatenLieferant"),
            "Test company;Testgasse 13;;;;08151;Musterstadt;Germany;;",
        )
        block = root.find(f"{ELSTER}DatenTeil/{ELSTER}Nutzdatenblock")
        # the Bundesfinanzamtsnummer of the tax number 2893081508152
        self.assertEqual(
            block.findtext(f"{ELSTER}NutzdatenHeader/{ELSTER}Empfaenger"), "2893"
        )
        anmeldung = block.find(f"{ELSTER}Nutzdaten/{USTVA}Anmeldungssteuern")
        self.assertEqual(anmeldung.get("version"), "2025")
        # ERiC requires the HerstellerID in Kz09, after the tax number
        values = [
            (etree.QName(child).localname, child.text)
            for child in anmeldung.find(
                f"{USTVA}Steuerfall/{USTVA}Umsatzsteuervoranmeldung"
            )
        ]
        self.assertEqual(
            values[2:4], [("Steuernummer", "2893081508152"), ("Kz09", "12345")]
        )
        # a ";" of a value doesn't shift the fields of the DatenLieferant
        self.company.name = "Test; company"
        root = etree.fromstring(self.statement._get_eric_xml())
        self.assertEqual(
            root.findtext(f"{ELSTER}TransferHeader/{ELSTER}DatenLieferant"),
            "Test, company;Testgasse 13;;;;08151;Musterstadt;Germany;;",
        )
        self.company.l10n_de_eric_test = True
        root = etree.fromstring(self.statement._get_eric_xml())
        self.assertEqual(
            root.findtext(f"{ELSTER}TransferHeader/{ELSTER}Testmerker"), "700000004"
        )

    def test_eric_xml_country(self):
        """The DatenLieferant has the German name of the country, also for a
        user of another language"""
        self.env["res.lang"]._activate_lang("de_DE")
        self.env.ref("base.de").with_context(lang="de_DE").name = "Deutschland"
        self.env.user.lang = "en_US"
        root = etree.fromstring(self.statement._get_eric_xml())
        self.assertEqual(
            root.findtext(f"{ELSTER}TransferHeader/{ELSTER}DatenLieferant"),
            "Test company;Testgasse 13;;;;08151;Musterstadt;Deutschland;;",
        )

    def test_eric_post(self):
        """Posting opens the dialog which sends the statement"""
        with self._fake_eric():
            action = self.statement.action_post()
        self.assertEqual(action["res_model"], "l10n.de.eric.send")
        self.assertEqual(action["context"]["default_declaration"], "ustva")
        self.assertEqual(self.statement.state, "draft")

    def test_eric_post_not_configured(self):
        """Without ERiC the statement is posted for the upload"""
        with (
            patch.dict(config.options, {"l10n_de_eric_library": ""}),
            patch.dict("os.environ", {"L10N_DE_ERIC_LIBRARY": ""}),
        ):
            self.statement.action_post()
        self.assertEqual(self.statement.state, "posted")

    def test_eric_check_failed(self):
        """An invalid statement stops the posting before the dialog"""
        with (
            self._fake_eric(fail=True),
            self.assertRaisesRegex(UserError, "Die Steuernummer ist ungültig"),
        ):
            self.statement.action_post()
        self.assertTrue(self.calls)
        self.assertFalse(self._get_sent())
        self.assertEqual(self.statement.state, "draft")

    def test_eric_hersteller_id(self):
        """ERiC needs the HerstellerID, the posting asks for it before ERiC
        runs"""
        self.env["ir.config_parameter"].sudo().set_param(HERSTELLER_ID_PARAM, "")
        with (
            self._fake_eric(),
            self.assertRaisesRegex(UserError, "HerstellerID"),
        ):
            self.statement.action_post()
        self.assertFalse(self.calls)
        self.assertEqual(self.statement.state, "draft")

    def test_eric_unknown_datenart_version(self):
        """An ERiC too old for the year of the statement asks for an update"""
        with (
            self._fake_eric(code=ERIC_GLOBAL_DATENARTVERSION_UNBEKANNT),
            self.assertRaisesRegex(UserError, "can't process UStVA_2025: update ERiC"),
        ):
            self.statement.action_post()
        self.assertEqual(self.statement.state, "draft")

    def test_eric_send(self):
        with self._fake_eric():
            self._send()
        _xml, _version, flags, kwargs = self.calls[-1]
        self.assertTrue(flags & ERIC_SENDE)
        self.assertEqual(kwargs["certificate"], b"pfx")
        self.assertEqual(kwargs["pin"], "1234")
        self.assertEqual(self.statement.state, "posted")
        self.assertEqual(self.statement.eric_transfer_ticket, "ab1234")
        # one message for the posting with the ticket and the protocol
        message = self.statement.message_ids.filtered("attachment_ids")
        self.assertEqual(len(message), 1)
        self.assertIn("posted and sent to ELSTER", message.body)
        self.assertIn("ab1234", message.body)
        self.assertEqual(message.attachment_ids.name, "UStVA_2025_41_Protokoll.pdf")
        with self.assertRaises(UserError):
            self.statement.action_post()

    def _interrupt_after_sending(self):
        """Fail the transaction after ELSTER received the statement, like a
        killed worker"""
        statement_model = type(self.statement)
        write = statement_model.write

        def failing_write(records, vals):
            if "eric_transfer_ticket" in vals:
                raise RuntimeError("worker killed")
            return write(records, vals)

        return patch.object(statement_model, "write", failing_write)

    def _commit(self):
        """Run what Odoo runs after the transaction committed"""
        self.env.cr.postcommit.run()
        self.env.invalidate_all()

    def test_eric_transmission_done(self):
        """A finished transmission is recorded with its ticket, it is done once
        the posting is committed"""
        with self._fake_eric():
            self._send()
        transmission = self.statement.eric_transmission_ids
        self.assertEqual(transmission.state, "received")
        self._commit()
        self.assertEqual(transmission.name, "UStVA_2025_41")
        self.assertEqual(transmission.state, "done")
        self.assertEqual(transmission.transfer_ticket, "ab1234")
        self.assertFalse(self.statement.is_eric_transmission_pending)

    def test_eric_transmission_failed(self):
        """ELSTER rejected the statement: nothing is declared, nothing kept"""
        with self._fake_eric(fail=lambda version, sending: sending):
            with self.assertRaises(UserError):
                self._send()
        self.assertEqual(self._get_sent(), ["UStVA_2025"])
        self.assertFalse(self.statement.eric_transmission_ids)

    @mute_logger("odoo.addons.l10n_de_eric.models.l10n_de_eric_mixin")
    def test_eric_transmission_discard_failed(self):
        """ELSTER rejected the statement and its transmission can't be
        removed: the user gets the error of ELSTER, the transmission stays
        pending"""
        statement_model = type(self.statement)
        with (
            self._fake_eric(fail=lambda version, sending: sending),
            patch.object(
                statement_model,
                "_eric_update_transmission",
                side_effect=RuntimeError("lock timeout"),
            ),
            self.assertRaisesRegex(UserError, "Die Steuernummer ist ungültig"),
        ):
            self._send()
        self.assertEqual(self.statement.eric_transmission_ids.state, "started")

    def test_eric_transmission_test(self):
        """A test transmission declares nothing, it isn't recorded"""
        self.company.l10n_de_eric_test = True
        with self._fake_eric():
            self._send()
        self.assertFalse(self.statement.eric_transmission_ids)

    def test_eric_transmission_interrupted(self):
        """ELSTER received the statement, then the transaction failed: it
        isn't sent again until Mein ELSTER is checked"""
        with (
            self._fake_eric(),
            self._interrupt_after_sending(),
            self.assertRaisesRegex(RuntimeError, "worker killed"),
        ):
            self._send()
        # the transaction failed, its callbacks don't run
        self.env.cr.postcommit.clear()
        self.assertEqual(self.statement.state, "draft")
        transmission = self.statement.eric_transmission_ids
        self.assertEqual(transmission.state, "received")
        self.assertEqual(transmission.transfer_ticket, "ab1234")
        self.assertTrue(self.statement.is_eric_transmission_pending)
        with (
            self._fake_eric(),
            self.assertRaisesRegex(UserError, "may have received UStVA_2025_41"),
        ):
            self.statement.action_post()
        self.assertFalse(self.calls)
        with self.assertRaisesRegex(UserError, "may have received"):
            self.statement.unlink()
        with self._fake_eric():
            transmission.action_received()
        self.assertFalse(self.calls)
        self.assertEqual(transmission.state, "done")
        self.assertEqual(self.statement.state, "posted")
        self.assertEqual(self.statement.eric_transfer_ticket, "ab1234")
        self.assertIn("ab1234", self.statement.message_ids[0].body)

    def test_eric_transmission_started(self):
        """The worker died while ERiC sent: ELSTER may have the statement"""
        transmission = self.env["l10n.de.eric.transmission"].create(
            {
                "res_model": self.statement._name,
                "res_id": self.statement.id,
                "name": "UStVA_2025_41",
            }
        )
        with (
            self._fake_eric(),
            self.assertRaisesRegex(UserError, "may have received"),
        ):
            self._send()
        self.assertFalse(self._get_sent())
        transmission.action_not_received()
        self.assertEqual(transmission.state, "failed")
        with self._fake_eric():
            self._send()
        self._commit()
        self.assertEqual(self.statement.state, "posted")
        self.assertEqual(
            self.statement.eric_transmission_ids.mapped("state"), ["done", "failed"]
        )

    def test_eric_transmission_done_failed(self):
        """The posting committed, the transmission wasn't marked as done:
        marking it received completes it"""
        with self._fake_eric():
            self._send()
        self.env.cr.postcommit.clear()
        transmission = self.statement.eric_transmission_ids
        self.assertEqual(self.statement.state, "posted")
        self.assertEqual(transmission.state, "received")
        messages = self.statement.message_ids
        transmission.action_received()
        self.assertEqual(transmission.state, "done")
        self.assertEqual(self.statement.message_ids, messages)

    def test_eric_transmission_access(self):
        """Only accounting administrators mark a pending transmission"""
        transmission = self.env["l10n.de.eric.transmission"].create(
            {
                "res_model": self.statement._name,
                "res_id": self.statement.id,
                "name": "UStVA_2025_41",
            }
        )
        bookkeeper = new_test_user(
            self.env,
            "eric_transmission_bookkeeper",
            groups="account.group_account_user",
            company_id=self.company.id,
        )
        for action in ("action_received", "action_not_received"):
            with self.assertRaises(AccessError):
                getattr(transmission.with_user(bookkeeper), action)()
        self.assertEqual(transmission.state, "started")
        transmission.action_not_received()
        with self.assertRaisesRegex(UserError, "isn't pending"):
            transmission.action_received()

    def test_eric_send_notes(self):
        """The posting reports the notes, not the confirmation of ELSTER"""
        with self._fake_eric(response=HINT_RESPONSE):
            self._send()
        self.assertEqual(self.statement.eric_notes, "Bitte die Kennzahl 83 prüfen.")
        message = self.statement.message_ids.filtered("attachment_ids")
        self.assertIn("Bitte die Kennzahl 83 prüfen.", message.body)
        self.assertNotIn("erfolgreich angenommen", message.body)

    def test_eric_send_without_ticket(self):
        """ERiC sent the statement, ELSTER's answer has no ticket"""
        with self._fake_eric(server_response=NO_TICKET_RESPONSE):
            self._send()
        self.assertEqual(self.statement.state, "posted")
        self.assertFalse(self.statement.eric_transfer_ticket)
        message = self.statement.message_ids.filtered("attachment_ids")
        self.assertNotIn("Transfer ticket", message.body)

    @mute_logger("odoo.addons.l10n_de_eric.models.l10n_de_eric_mixin")
    def test_eric_send_unreadable_answer(self):
        """ELSTER has the statement once it is sent: a failure afterwards
        posts it anyway and reports the error"""
        with self._fake_eric(server_response="<broken"):
            self._send()
        self.assertEqual(self.statement.state, "posted")
        self.assertFalse(self.statement.eric_transfer_ticket)
        self.assertIn("couldn't be read", self.statement.eric_notes)
        self.assertIn("couldn't be read", self.statement.message_ids[0].body)

    @mute_logger("odoo.addons.l10n_de_tax_statement_eric.models.l10n_de_tax_statement")
    def test_eric_send_message_failed(self):
        """A failed message doesn't undo the posting of the sent statement"""
        with (
            self._fake_eric(),
            patch.object(
                type(self.statement),
                "_get_posting_message",
                side_effect=ValueError("message failed"),
            ),
        ):
            self._send()
        self.assertEqual(self.statement.state, "posted")
        self.assertEqual(self.statement.eric_transfer_ticket, "ab1234")
        self.assertTrue(self.statement.eric_protocol_id)

    def test_eric_credentials(self):
        """The certificate of the dialog wins over the stored one"""
        self.assertIsNone(self.statement._get_eric_credentials())
        self._store_credentials()
        self.assertEqual(self.statement._get_eric_credentials(), (b"stored", "4321"))
        statement = self.statement.with_context(
            l10n_de_eric_certificate=b"pfx", l10n_de_eric_pin="1234"
        )
        self.assertEqual(statement._get_eric_credentials(), (b"pfx", "1234"))

    def test_post_access(self):
        """Only accounting administrators post, also without the button"""
        bookkeeper = new_test_user(
            self.env,
            "eric_bookkeeper",
            groups="account.group_account_user",
            company_id=self.company.id,
        )
        self._store_credentials()
        with self._fake_eric(), self.assertRaises(AccessError):
            self.statement.with_user(bookkeeper).action_post()
        self.assertFalse(self.calls)
        self.assertEqual(self.statement.state, "draft")

    def test_eric_send_test(self):
        self.company.l10n_de_eric_test = True
        with self._fake_eric():
            self._send()
        self.assertEqual(self.statement.state, "draft")
        self.assertFalse(self.statement.eric_transfer_ticket)
        self.assertIn("ab1234", self.statement.message_ids[0].body)

    def test_eric_send_error(self):
        with (
            self._fake_eric(fail=True),
            self.assertRaisesRegex(UserError, "Die Steuernummer ist ungültig"),
        ):
            self._send()
        self.assertEqual(self.statement.state, "draft")

    def test_eric_send_locked(self):
        """Another transaction holding the statement stops the sending"""
        execute = self.env.cr.execute

        def locked_execute(query, *args, **kwargs):
            if "NOWAIT" in str(query):
                raise errors.LockNotAvailable("could not obtain lock")
            return execute(query, *args, **kwargs)

        with (
            self._fake_eric(),
            patch.object(self.env.cr, "execute", side_effect=locked_execute),
            self.assertRaisesRegex(UserError, "Another user is changing"),
        ):
            self._send()
        self.assertFalse(self._get_sent())
        self.assertEqual(self.statement.state, "draft")

    def test_eric_send_checks(self):
        with self._fake_eric():
            with self.assertRaisesRegex(UserError, "read the privacy"):
                self._send(privacy_notice_read=False)
            with self.assertRaisesRegex(UserError, "Upload the certificate"):
                self._send(certificate=False)
            with self.assertRaisesRegex(UserError, "Enter the PIN"):
                self._send(pin=False)
        self.assertFalse(self.calls)

    def test_eric_send_not_stored(self):
        """The dialog sends when it is saved: it doesn't keep the
        certificate and its PIN, a dialog saved elsewhere doesn't send"""
        with self._fake_eric():
            wizard = self._send()
        self.assertEqual(self.statement.state, "posted")
        self.env.invalidate_all()
        self.assertFalse(wizard.certificate)
        self.assertFalse(wizard.pin)
        self.env.cr.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = %s AND column_name IN ('certificate', 'pin')",
            [wizard._table],
        )
        self.assertFalse(self.env.cr.fetchall())
        self.assertFalse(self.company.sudo().l10n_de_eric_certificate)
        with self._fake_eric():
            self.env["l10n.de.eric.send"].with_context(
                **self._get_dialog_context()
            ).create({"certificate": base64.b64encode(b"pfx"), "pin": "1234"})
            self.assertFalse(self.calls)

    def test_eric_send_store(self):
        """A company which stores the certificate keeps the one of the
        dialog, once it was sent with it"""
        self.company.l10n_de_eric_store_certificate = True
        # a request which fails is rolled back
        with (
            self._fake_eric(fail=True),
            self.assertRaisesRegex(UserError, "Die Steuernummer ist ungültig"),
            self.env.cr.savepoint(),
        ):
            self._send(certificate_name="cert.pfx")
        self.env.invalidate_all()
        self.assertFalse(self.company.sudo().l10n_de_eric_certificate)
        with self._fake_eric():
            self._send(certificate_name="cert.pfx")
        self.assertEqual(self.statement.state, "posted")
        company = self.company.sudo()
        self.assertEqual(base64.b64decode(company.l10n_de_eric_certificate), b"pfx")
        self.assertEqual(company.l10n_de_eric_certificate_name, "cert.pfx")
        self.assertEqual(company.l10n_de_eric_pin, "1234")

    def test_stored_certificate(self):
        """With the certificate and its PIN stored the posting sends the
        statement right away, only administrators can read them"""
        self._store_credentials()
        accountant = new_test_user(
            self.env,
            "eric_accountant",
            groups="account.group_account_manager,account.group_account_user",
            company_id=self.company.id,
        )
        for field in ("l10n_de_eric_certificate", "l10n_de_eric_pin"):
            with self.assertRaises(AccessError), mute_logger("odoo.models"):
                _ = self.company.with_user(accountant)[field]
        statement = self.statement.with_user(accountant)
        with self._fake_eric():
            # the accountant didn't confirm the privacy notice yet: the
            # dialog only asks for it
            action = statement.action_post()
            self.assertEqual(action["res_model"], "l10n.de.eric.send")
            wizard_model = (
                self.env["l10n.de.eric.send"]
                .with_user(accountant)
                .with_context(**action["context"])
            )
            wizard = wizard_model.with_context(l10n_de_eric_send=False).new({})
            self.assertTrue(wizard.is_stored)
            self.assertFalse(wizard.privacy_notice_confirmed)
            with self.assertRaisesRegex(UserError, "read the privacy"):
                wizard_model.create({})
            self.assertFalse(self._get_sent())
            wizard_model.create({"privacy_notice_read": True})
        self.assertTrue(accountant.l10n_de_eric_privacy_notice_date)
        _xml, _version, flags, kwargs = self.calls[-1]
        self.assertTrue(flags & ERIC_SENDE)
        self.assertEqual((kwargs["certificate"], kwargs["pin"]), (b"stored", "4321"))
        self.assertEqual(self.statement.state, "posted")
        self.company.l10n_de_eric_store_certificate = False
        self.assertFalse(self.company.l10n_de_eric_certificate)
        self.assertFalse(self.company.l10n_de_eric_pin)

    def test_privacy_notice_once(self):
        """The privacy notice is confirmed once per user: the next dialog
        doesn't ask for it again"""
        with self._fake_eric():
            self._send()
        date = self.env.user.l10n_de_eric_privacy_notice_date
        self.assertTrue(date)
        wizard = (
            self.env["l10n.de.eric.send"]
            .with_context(**self._get_dialog_context())
            .create({})
        )
        self.assertTrue(wizard.privacy_notice_confirmed)
        # a second confirmation keeps the date of the first one
        self.env.user._l10n_de_eric_confirm_privacy_notice()
        self.assertEqual(self.env.user.l10n_de_eric_privacy_notice_date, date)

    def test_privacy_notice_license_changed(self):
        """Another license of ERiC, e.g. after its update, asks every user to
        confirm its privacy information again"""
        self._store_credentials()
        self.assertTrue(self.statement._get_eric_credentials())
        self._change_license(b"%PDF-1.4 Lizenz 2")
        self.assertFalse(self.env.user._l10n_de_eric_is_privacy_notice_confirmed())
        self.assertIsNone(self.statement._get_eric_credentials())
        wizard = (
            self.env["l10n.de.eric.send"]
            .with_context(**self._get_dialog_context())
            .create({})
        )
        self.assertFalse(wizard.privacy_notice_confirmed)
        settings = self.env["res.config.settings"]
        spec = {"l10n_de_eric_privacy_notice_date": {}}
        values = settings.onchange({}, [], spec)["value"]
        self.assertFalse(values["l10n_de_eric_privacy_notice_date"])
        self.env.user._l10n_de_eric_confirm_privacy_notice()
        self.assertTrue(self.statement._get_eric_credentials())

    def test_eric_license_missing(self):
        """Without the license of ERiC nobody can read its privacy
        information: nothing is sent"""
        self._store_credentials()
        with (
            patch.dict(config.options, {LICENSE_OPTION: "/nonexistent/lizenz.pdf"}),
            self._fake_eric(),
        ):
            self.assertIsNone(self.statement._get_eric_credentials())
            with self.assertRaisesRegex(UserError, "/nonexistent/lizenz.pdf"):
                self.statement.action_post()
            with self.assertRaisesRegex(UserError, "license of ERiC"):
                self.env.user._l10n_de_eric_confirm_privacy_notice()
        self.assertFalse(self.calls)
        self.assertEqual(self.statement.state, "draft")
