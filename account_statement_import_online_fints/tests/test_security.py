# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import os
from base64 import b64decode, b64encode
from datetime import datetime
from unittest import mock

from cryptography.fernet import Fernet
from fints.exceptions import FinTSClientPINError
from freezegun import freeze_time

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import SQL, config, mute_logger

from .common import BASE_PROVIDER_MODULE, PROVIDER_MODULE, FakeClient, FintsCase


@tagged("post_install", "-at_install")
class TestFintsSecurity(FintsCase):
    """The secrets: what is stored and how, who can read or change it, what a
    user can not forge, and the pull with a PIN or login which is not stored"""

    def _assert_pin_not_stored(self, pin, paused_dialogs=0):
        """The PIN is in no column of the provider and of the dialogs, and
        not readable in the dialogs python-fints paused for a TAN, which
        include it"""
        self.env.flush_all()
        for table in (
            "online_bank_statement_provider",
            "online_bank_statement_pull_wizard",
            "online_bank_statement_fints_tan",
            "online_bank_statement_fints_pin",
        ):
            self.env.cr.execute(
                SQL("SELECT row_to_json(t)::text FROM %s t", SQL.identifier(table))
            )
            for (row,) in self.env.cr.fetchall():
                self.assertNotIn(pin, row)
        dialogs = 0
        for table in (
            "online_bank_statement_pull_wizard",
            "online_bank_statement_fints_tan",
        ):
            self.env.cr.execute(
                SQL(
                    "SELECT dialog_data FROM %s WHERE dialog_data IS NOT NULL",
                    SQL.identifier(table),
                )
            )
            for (dialog_data,) in self.env.cr.fetchall():
                dialogs += 1
                self.assertNotIn(pin.encode(), b64decode(bytes(dialog_data)))
        self.assertEqual(dialogs, paused_dialogs)

    # The encryption

    @freeze_time("2026-10-02 10:00:00")
    def test_secrets_encrypted(self):
        """The PIN and the client data are stored encrypted. The PIN can not
        be read again, only replaced or removed."""
        self.provider.action_fints_connect()
        self.assertEqual(self.bank.pins, ["secret pin"])
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT fints_pin_encrypted, fints_client_data "
            "FROM online_bank_statement_provider WHERE id = %s",
            [self.provider.id],
        )
        pin_token, client_token = self.env.cr.fetchone()
        self.assertNotIn("secret pin", pin_token)
        self.assertNotIn("client data", client_token)
        fernet = Fernet(self.key)
        self.assertEqual(fernet.decrypt(pin_token.encode()), b"secret pin")
        self.assertEqual(fernet.decrypt(client_token.encode()), b"client data")
        self.assertFalse(self.provider.fints_pin)
        self.assertTrue(self.provider.fints_pin_set)
        self.assertEqual(self.provider._fints_get_client().from_data, b"client data")
        # A new PIN replaces it, an empty one keeps it
        self.provider.fints_pin = "new pin"
        self.provider.fints_pin = False
        self.assertEqual(self.provider._fints_get_pin(), "new pin")
        self.provider.action_fints_remove_pin()
        self.assertFalse(self.provider.fints_pin_set)
        with self.assertRaisesRegex(UserError, "Enter the PIN"):
            self.provider._fints_get_client()

    def test_encryption_key_required(self):
        """Without a valid key, neither a PIN is stored nor a provider is
        connected"""
        with (
            mock.patch.dict(config.options, {"fints_encryption_key": ""}),
            mock.patch.dict(os.environ, {"FINTS_ENCRYPTION_KEY": ""}),
        ):
            with self.assertRaisesRegex(UserError, "fints_encryption_key"):
                self.provider.fints_pin = "other pin"
            with self.assertRaisesRegex(UserError, "fints_encryption_key"):
                self.provider.action_fints_connect()
        with mock.patch.dict(config.options, {"fints_encryption_key": "invalid"}):
            with self.assertRaisesRegex(UserError, "is invalid"):
                self.provider.action_fints_connect()

    def test_encryption_key_environment(self):
        """Without the option, the key is taken from the environment"""
        with (
            mock.patch.dict(config.options, {"fints_encryption_key": ""}),
            mock.patch.dict(os.environ, {"FINTS_ENCRYPTION_KEY": self.key}),
        ):
            self.assertEqual(self.provider._fints_get_pin(), "secret pin")
        other_key = Fernet.generate_key().decode()
        with mock.patch.dict(os.environ, {"FINTS_ENCRYPTION_KEY": other_key}):
            # The option comes first
            self.assertEqual(self.provider._fints_get_pin(), "secret pin")

    @freeze_time("2026-10-02 10:00:00")
    @mute_logger(PROVIDER_MODULE)
    def test_encryption_key_replaced(self):
        """The old keys still decrypt, a lost key needs the PIN set again"""
        self.provider.action_fints_connect()
        new_key = Fernet.generate_key().decode()
        with mock.patch.dict(
            config.options, {"fints_encryption_key": f"{new_key},{self.key}"}
        ):
            self.assertEqual(
                self.provider._fints_get_client().from_data, b"client data"
            )
            self.provider.fints_pin = "new pin"
        with mock.patch.dict(config.options, {"fints_encryption_key": new_key}):
            # The client data starts over, the bank asks for a confirmation
            self.assertIsNone(self.provider._fints_get_client().from_data)
            self.assertEqual(self.bank.pins[-1], "new pin")
        lost_key = Fernet.generate_key().decode()
        with mock.patch.dict(config.options, {"fints_encryption_key": lost_key}):
            with self.assertRaisesRegex(UserError, "can not be decrypted"):
                self.provider._fints_get_client()
        self.assertEqual(self.provider.fints_state, "disconnected")
        self.assertIn("set it again", self.provider.message_ids[0].body)

    # The access rights

    @freeze_time("2026-10-02 10:00:00")
    def test_client_data_admin_only(self):
        """An accountant connects and pulls, but can neither read the PIN nor
        the client data with the account numbers and names"""
        provider = self.provider.with_user(self.accountant)
        provider.action_fints_connect()
        provider.with_context(scheduled=False)._pull(
            datetime(2026, 10, 1, 8), datetime(2026, 10, 2, 8)
        )
        self.assertEqual(len(self._statement_lines()), 3)
        provider.invalidate_recordset()
        for field in ("fints_pin", "fints_pin_encrypted", "fints_client_data"):
            with self.assertRaises(AccessError):
                provider.read([field])
        self.assertTrue(provider.fints_pin_set)
        with self.assertRaises(AccessError):
            provider.action_fints_remove_pin()
        # The password of the other services stays accessible
        provider.read(["password"])
        self.assertTrue(self.provider.fints_client_data)
        provider.action_fints_disconnect()
        self.assertFalse(self.provider.fints_client_data)

    @freeze_time("2026-10-02 10:00:00")
    def test_connection_changed_forgets_pin(self):
        """Others than administrators can not send the stored PIN to another
        server: changing the connection removes it"""
        self.provider.action_fints_connect()
        provider = self.provider.with_user(self.accountant)
        # Unchanged values keep the PIN
        provider.write(
            {"api_base": "https://fints.example.com/", "fints_customer_id": False}
        )
        self.assertTrue(self.provider.fints_pin_set)
        self.assertEqual(self.provider.fints_state, "connected")
        provider.api_base = "https://attacker.example.com/"
        self.assertFalse(self.provider.fints_pin_set)
        self.assertFalse(self.provider.fints_client_data)
        self.assertEqual(self.provider.fints_state, "disconnected")
        self.assertIn("set the PIN again", self.provider.message_ids[0].body)
        # Administrators keep it
        self.provider.fints_pin = "secret pin"
        self.provider.username = "other"
        self.assertTrue(self.provider.fints_pin_set)

    @freeze_time("2026-10-02 10:00:00")
    def test_connection_changed_without_pin(self):
        """Nor the PIN the next user enters for a pull: without a stored PIN,
        the provider is disconnected as well and its followers see who
        changed the connection"""
        self.provider.action_fints_connect()
        self.provider.action_fints_remove_pin()
        self.assertEqual(self.provider.fints_state, "connected")
        self.provider.with_user(
            self.accountant
        ).api_base = "https://attacker.example.com/"
        self.assertFalse(self.provider.fints_client_data)
        self.assertEqual(self.provider.fints_state, "disconnected")
        message = self.provider.message_ids[0]
        self.assertIn("has to be connected again", message.body)
        self.assertEqual(message.author_id, self.accountant.partner_id)

    # Forged confirmations

    def test_connect_forged_dialog_data(self):
        """The paused dialog is restored with pickle: data written by a user
        is refused before it is restored"""
        self.bank.confirmations = 2
        action = self.provider.action_fints_connect()
        wizard = self._open(action)
        resume_dialog = mock.Mock()
        with mock.patch.object(FakeClient, "resume_dialog", resume_dialog):
            for vals in (
                {"dialog_data": b64encode(b"forged")},
                {"tan_data": b64encode(b"forged")},
                # Steers whether the TAN or a poll of the app is sent
                {"decoupled": not wizard.decoupled},
                {"signature": "forged"},
            ):
                forged = wizard.copy(vals)
                with self.assertRaisesRegex(UserError, "invalid"):
                    forged.action_confirm()
            # A dialog created by the user, without a signature
            forged = self.env[action["res_model"]].create(
                {
                    "provider_id": self.provider.id,
                    "dialog_data": b64encode(b"forged"),
                    "tan_data": b64encode(b"init:resume"),
                }
            )
            with self.assertRaisesRegex(UserError, "invalid"):
                forged.action_confirm()
        resume_dialog.assert_not_called()
        # The data signed by the server is still accepted
        wizard.action_confirm()
        self.assertEqual(self.bank.polls, 1)

    @freeze_time("2026-10-02 10:00:00")
    def test_pull_wizard_forged(self):
        """The data of a paused pull is only readonly in the view: a pull
        with a changed TAN request, with another action than a pull or with
        another step than one of the fetch is not continued"""
        self.provider.action_fints_connect()
        self.bank.transactions_tan = True
        wizard = self._open(self._pull_wizard().action_pull())
        genuine = {
            "tan_data": wizard.tan_data,
            "fints_action": wizard.fints_action,
            "fints_stage": wizard.fints_stage,
        }
        for forged in (
            {"tan_data": b64encode(b"forged")},
            {"fints_action": "_fints_access_notification"},
            {"fints_stage": "other"},
        ):
            wizard.write(forged)
            with self.assertRaisesRegex(UserError, "invalid"):
                wizard.action_fints_confirm()
            wizard.write(genuine)
        # The genuine values continue the pull
        action = wizard.action_fints_confirm()
        self.assertEqual(action["res_model"], "account.bank.statement")
        self.assertEqual(len(self._statement_lines()), 3)

    # The manual mode: a PIN or a login which is not stored

    @freeze_time("2026-10-02 10:00:00")
    def test_manual_mode_connect(self):
        """Without a stored PIN, connecting asks for it and passes it on to
        the TAN step. It is never stored."""
        self.provider.action_fints_remove_pin()
        action = self.provider.action_fints_connect()
        self.assertEqual(action["res_model"], "online.bank.statement.fints.pin")
        wizard = self._open(action)
        with self.assertRaisesRegex(UserError, "Enter the PIN"):
            wizard.action_connect()
        self.bank.confirmations = 1
        # The web client passes the PIN in the context of the button
        action = wizard.with_context(fints_pin="typed pin").action_connect()
        self.assertEqual(action["res_model"], "online.bank.statement.fints.tan")
        self.assertEqual(action["context"], {"fints_pin": "typed pin"})
        tan_wizard = self._open(action)
        self.assertEqual(tan_wizard.fints_pin, "typed pin")
        self._assert_pin_not_stored("typed pin", paused_dialogs=1)
        action = tan_wizard.action_confirm()
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(self.provider.fints_state, "connected")
        self.assertEqual(set(self.bank.pins), {"typed pin"})
        self.assertFalse(self.provider.fints_pin_set)
        # The TAN dialog is removed with its paused dialog
        self.assertFalse(tan_wizard.exists())
        self._assert_pin_not_stored("typed pin")

    def test_manual_mode_connect_login(self):
        """Without a stored login, connecting asks for it"""
        self.provider.username = False
        wizard = self._open(self.provider.action_fints_connect())
        self.assertTrue(wizard.fints_ask_login)
        self.assertFalse(wizard.fints_ask_pin)
        with self.assertRaisesRegex(UserError, "Enter the login"):
            wizard.action_connect()
        action = wizard.with_context(fints_login="typed login").action_connect()
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(self.provider.fints_state, "connected")
        self.assertEqual(self.bank.logins_used, ["typed login"])
        self.assertEqual(self.bank.pins, ["secret pin"])

    @freeze_time("2026-10-02 10:00:00")
    @mute_logger(BASE_PROVIDER_MODULE)
    def test_manual_mode_pull(self):
        """Without a stored PIN, the statements are only pulled manually, with
        the PIN entered in the pull dialog, which is never stored"""
        self.provider.action_fints_connect()
        self.provider.action_fints_remove_pin()
        self._assert_not_scheduled()
        self.assertFalse(self._statement_lines())
        wizard = self._pull_wizard()
        self.assertTrue(wizard.fints_ask_pin)
        with self.assertRaisesRegex(UserError, "Enter the PIN"):
            wizard.action_pull()
        # The web client saves the dialog with the PIN, then passes it in the
        # context of the button
        wizard = self._pull_wizard(fints_pin="typed pin")
        action = wizard.with_context(fints_pin="typed pin").action_pull()
        # The list of statements is opened by a notification, without the PIN
        # of the button in its context
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(
            action["params"]["next"]["res_model"], "account.bank.statement"
        )
        self.assertEqual(len(self._statement_lines()), 3)
        self.assertEqual(self.bank.pins[-1], "typed pin")
        self._assert_pin_not_stored("typed pin")

    @freeze_time("2026-10-02 10:00:00")
    def test_manual_mode_pull_form(self):
        """The form of a new pull asks for the PIN. The web client saves the
        form before it calls the button: the PIN is returned by that save,
        so that it is still in the form for the button."""
        self.provider.action_fints_connect()
        self.provider.action_fints_remove_pin()
        new_wizard = self.env["online.bank.statement.pull.wizard"].with_context(
            active_model=self.provider._name, active_id=self.provider.id
        )
        fields_spec = {"fints_ask_pin": {}, "fints_ask_login": {}}
        values = new_wizard.onchange({}, [], fields_spec)
        self.assertEqual(
            values["value"], {"fints_ask_pin": True, "fints_ask_login": False}
        )
        saved = new_wizard.web_save({"fints_pin": "4321"}, {"fints_pin": {}})
        self.assertEqual(saved[0]["fints_pin"], "4321")
        self._assert_pin_not_stored("4321")

    @freeze_time("2026-10-02 10:00:00")
    def test_manual_mode_pull_wrong_pin(self):
        """A wrong PIN entered in the pull dialog is shown as rejected. The
        provider stays connected: the user enters the right one."""
        self.provider.action_fints_connect()
        self.provider.action_fints_remove_pin()
        self.bank.login_error = FinTSClientPINError("PIN wrong?")
        action = self._pull_wizard().with_context(fints_pin="wrong pin").action_pull()
        self.assertIn("rejected the login", action["params"]["message"])
        self.assertEqual(self.provider.fints_state, "connected")

    @freeze_time("2026-10-02 10:00:00")
    def test_manual_mode_pull_tan(self):
        """The PIN entered in the pull dialog is passed on to the TAN step,
        where the paused dialog of python-fints, which includes it, is stored
        encrypted until the confirmation"""
        self.provider.action_fints_connect()
        self.provider.action_fints_remove_pin()
        self.bank.transactions_tan = True
        action = self._pull_wizard().with_context(fints_pin="typed pin").action_pull()
        self.assertEqual(action["context"]["fints_pin"], "typed pin")
        wizard = self._open(action)
        self.assertEqual(wizard.fints_pin, "typed pin")
        self._assert_pin_not_stored("typed pin", paused_dialogs=1)
        action = wizard.action_fints_confirm()
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(len(self._statement_lines()), 3)
        self.assertEqual(self.bank.pins[-2:], ["typed pin", "typed pin"])
        self._assert_pin_not_stored("typed pin")

    @freeze_time("2026-10-02 10:00:00")
    @mute_logger(BASE_PROVIDER_MODULE)
    def test_manual_mode_pull_login(self):
        """Without a stored login, the statements are only pulled manually,
        with the login entered in the pull dialog and passed on to the TAN
        step"""
        self.provider.action_fints_connect()
        self.provider.username = False
        self._assert_not_scheduled()
        wizard = self._pull_wizard()
        self.assertTrue(wizard.fints_ask_login)
        self.assertFalse(wizard.fints_ask_pin)
        with self.assertRaisesRegex(UserError, "Enter the login"):
            wizard.action_pull()
        self.bank.transactions_tan = True
        action = wizard.with_context(fints_login="typed login").action_pull()
        self.assertEqual(action["context"]["fints_login"], "typed login")
        wizard = self._open(action)
        self.assertEqual(wizard.fints_login, "typed login")
        action = wizard.action_fints_confirm()
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(len(self._statement_lines()), 3)
        self.assertEqual(self.bank.logins_used[-2:], ["typed login", "typed login"])
        self.assertFalse(self.provider.username)
