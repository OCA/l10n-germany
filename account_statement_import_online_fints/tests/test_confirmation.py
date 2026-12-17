# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from datetime import datetime
from unittest import mock

from fints.exceptions import FinTSConnectionError, FinTSDialogAbortedError
from freezegun import freeze_time

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import BASE_PROVIDER_MODULE, PROVIDER_MODULE, FintsCase


@tagged("post_install", "-at_install")
class TestFintsConfirmation(FintsCase):
    """The bank asks to confirm the access, with a TAN typed by the user or
    in its app: when connecting, in a manual pull and in a scheduled pull"""

    # Connecting

    def test_connect_tan_for_transactions(self):
        """Some banks only ask for the TAN when the transactions are fetched:
        connecting asks the user for it, sends it and checks the access to
        the transactions again"""
        self.bank.decoupled = False
        for mt940 in (True, False):
            with self.subTest(mt940=mt940):
                self.bank.mt940 = mt940
                self.bank.transactions_tan = True
                self.bank.fetched.clear()
                self.bank.tans.clear()
                wizard = self._open(self.provider.action_fints_connect())
                self.assertEqual(self.provider.fints_state, "tan_required")
                self.assertFalse(wizard.decoupled)
                wizard.tan = "123456"
                action = wizard.action_confirm()
                self.assertEqual(action["tag"], "display_notification")
                self.assertEqual(self.bank.tans, ["123456"])
                self.assertEqual(self.provider.fints_state, "connected")
                self.assertEqual(len(self.bank.fetched), 2)

    def test_connect_app_confirmation_pending(self):
        """The bank asks to confirm the login in its app. 'Confirm' before
        that is done shows the request again, as pending."""
        self.bank.confirmations = 2
        wizard = self._open(self.provider.action_fints_connect())
        self.assertEqual(self.provider.fints_state, "tan_required")
        self.assertTrue(wizard.decoupled)
        self.assertFalse(wizard.pending)
        wizard = self._open(wizard.action_confirm())
        self.assertTrue(wizard.pending)
        action = wizard.action_confirm()
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(self.provider.fints_state, "connected")

    def test_connect_tan_dialog_aborted(self):
        """The bank ends the dialog for a wrong TAN: its error is shown, the
        access stays to be confirmed"""
        self.bank.transactions_tan = True
        wizard = self._open(self.provider.action_fints_connect())
        self.bank.tan_error = FinTSDialogAbortedError("9941 TAN ungültig")
        with self.assertRaisesRegex(UserError, "connect again: 9941 TAN ungültig"):
            wizard.action_confirm()
        self.assertEqual(self.provider.fints_state, "tan_required")

    def test_connect_tan_rejected(self):
        """The bank rejects a wrong TAN for the transactions without ending
        the dialog: its error is shown, the access stays to be confirmed"""
        self.bank.transactions_tan = True
        wizard = self._open(self.provider.action_fints_connect())
        self.bank.transactions_tan_rejected = True
        with self.assertRaisesRegex(UserError, "9941 TAN falsch."):
            wizard.action_confirm()
        self.assertEqual(self.provider.fints_state, "tan_required")

    # The scheduled pull

    @freeze_time("2026-10-02 10:00:00")
    @mute_logger(BASE_PROVIDER_MODULE)
    def test_pull_confirmation_required(self):
        """The bank asks for a confirmation in a scheduled pull, with a TAN
        request or by rejecting the command (9075): nothing is imported, the
        followers are informed once and the provider waits for 'Connect'"""
        for cause in ("transactions_tan", "sca_required"):
            with self.subTest(cause=cause):
                self.provider.action_fints_connect()
                setattr(self.bank, cause, True)
                old_messages = self.provider.message_ids
                self._pull(scheduled=True)
                self.assertEqual(self.provider.fints_state, "tan_required")
                self.assertFalse(self._statement_lines())
                messages = self.provider.message_ids - old_messages
                self.assertEqual(
                    len(messages.filtered(lambda m: "access again" in m.body)),
                    1,
                )
                with self.assertRaisesRegex(UserError, "not connected"):
                    self._pull()
                setattr(self.bank, cause, False)

    @freeze_time("2026-10-02 10:00:00")
    def test_pull_wait_confirmation(self):
        """With a waiting time set on the provider, the pull waits for the
        confirmation in the app, asking the bank as often as it allows"""
        self.provider.action_fints_connect()
        self.provider.fints_confirmation_timeout = 5
        # The bank asks for a confirmation in the app on every login
        self.bank.confirmations = 2
        self.provider._pull(datetime(2026, 10, 1, 8), datetime(2026, 10, 1, 9))
        self.assertEqual(self.bank.polls, 2)
        # The waiting times of the TAN method of the bank
        self.assertEqual(self.sleep.call_args_list, [mock.call(5), mock.call(2)])
        self.assertEqual(len(self._statement_lines()), 3)

    @freeze_time("2026-10-02 10:00:00")
    def test_pull_wait_transactions_confirmation(self):
        """The pull also waits for a confirmation in the app the bank asks
        for to fetch the transactions"""
        self.provider.action_fints_connect()
        self.provider.fints_confirmation_timeout = 5
        self.bank.transactions_tan = True
        self.provider._pull(datetime(2026, 10, 1, 8), datetime(2026, 10, 1, 9))
        self.assertEqual(self.bank.polls, 1)
        self.assertEqual(len(self._statement_lines()), 3)
        self.assertEqual(self.provider.fints_state, "connected")

    @freeze_time("2026-10-02 10:00:00")
    @mute_logger(BASE_PROVIDER_MODULE)
    def test_pull_wait_confirmation_max_polls(self):
        """The pull stops waiting when the bank allows no further question.
        The provider stays connected: the next pull asks again."""
        self.provider.action_fints_connect()
        self.provider.fints_confirmation_timeout = 5
        self.bank.confirmations = 10
        self._pull(scheduled=True)
        self.assertEqual(self.bank.polls, self.bank.max_polls)
        self.assertFalse(self._statement_lines())
        self.assertEqual(self.provider.fints_state, "connected")

    @freeze_time("2026-10-02 10:00:00")
    @mute_logger(BASE_PROVIDER_MODULE)
    def test_pull_wait_confirmation_deadline(self):
        """The pull stops waiting before the waiting time of one minute is
        over"""
        self.provider.action_fints_connect()
        self.provider.fints_confirmation_timeout = 1
        self.bank.confirmations = 100
        self.bank.max_polls = None
        clock = [0]

        def sleep(seconds):
            clock[0] += seconds

        self.sleep.side_effect = sleep
        with mock.patch(PROVIDER_MODULE + ".monotonic", lambda: clock[0]):
            self._pull(scheduled=True)
        # Asks after 5 seconds, then every 2 seconds, the last time after 59
        self.assertEqual(clock[0], 59)
        self.assertEqual(self.bank.polls, 28)
        self.assertFalse(self._statement_lines())
        self.assertEqual(self.provider.fints_state, "connected")

    # The manual pull

    @freeze_time("2026-10-02 10:00:00")
    def test_pull_wizard_confirmation_required(self):
        """The bank rejects the command of a manual pull to ask for a
        confirmation. This is shown instead of raised, which would roll back
        the state of the provider and the message to its followers."""
        for action_name in ("action_pull", "action_debug"):
            with self.subTest(action=action_name):
                self.bank.sca_required = False
                self.provider.action_fints_connect()
                self.bank.sca_required = True
                old_messages = self.provider.message_ids
                action = getattr(self._pull_wizard(), action_name)()
                self.assertEqual(action["tag"], "display_notification")
                self.assertEqual(action["params"]["type"], "warning")
                self.assertIn("confirm the access", action["params"]["message"])
                self.assertEqual(self.provider.fints_state, "tan_required")
                messages = self.provider.message_ids - old_messages
                self.assertEqual(
                    len(messages.filtered(lambda m: "access again" in m.body)),
                    1,
                )
        # Other errors are still raised
        self.provider.action_fints_disconnect()
        with self.assertRaisesRegex(UserError, "not connected"):
            self._pull_wizard().action_pull()

    @freeze_time("2026-10-02 10:00:00")
    @mute_logger(BASE_PROVIDER_MODULE)
    def test_pull_wizard_tan_twice(self):
        """The bank asks for a TAN for the login and for another one for the
        transactions. The pull dialog asks for both, then imports the
        transactions without fetching them again."""
        self.provider.action_fints_connect()
        self.bank.confirmations = 1
        self.bank.transactions_tan = True
        self.bank.decoupled = False
        self._pull(scheduled=True)
        self.assertEqual(self.provider.fints_state, "tan_required")
        self.bank.fetched.clear()

        first = self._pull_wizard()
        action = first.action_pull()
        self.assertEqual(action["context"]["active_id"], self.provider.id)
        self.assertEqual(self._open(action), first)
        self.assertEqual(first.fints_stage, "init")
        self.assertFalse(first.decoupled)
        first.tan = "111111"

        # The second request is shown by a new dialog: the web client would
        # show the cached image of the first one
        second = self._open(self._open(action).action_fints_confirm())
        self.assertNotEqual(second, first)
        self.assertEqual(second.fints_stage, "transactions")
        self.assertFalse(second.tan)
        self.assertFalse(self._statement_lines())
        second.tan = "222222"

        action = second.action_fints_confirm()
        self.assertEqual(action["xml_id"], "account.action_bank_statement_tree")
        self.assertEqual(self.bank.tans, ["111111", "222222"])
        self.assertEqual(len(self._statement_lines()), 3)
        self.assertEqual(self.provider.fints_state, "connected")
        # The fake bank fetches again to answer the TAN, the import does not
        self.assertEqual(len(self.bank.fetched), 2)
        # The paused dialogs are removed with their use, not only by the
        # vacuum of the transient records
        for wizard in first + second:
            self.assertFalse(wizard.dialog_data)
            self.assertFalse(wizard.tan_data)
            self.assertFalse(wizard.tan)

    @freeze_time("2026-10-02 10:00:00")
    @mute_logger(BASE_PROVIDER_MODULE)
    def test_pull_wizard_app_confirmation_pending(self):
        """The bank asks to confirm the login in its app. 'Confirm' before
        that is done keeps the pull dialog open, as pending."""
        self.provider.action_fints_connect()
        self.bank.confirmations = 2
        self._pull(scheduled=True)
        self.assertEqual(self.provider.fints_state, "tan_required")
        wizard = self._pull_wizard()
        wizard = self._open(wizard.action_pull())
        self.assertEqual(wizard.fints_stage, "init")
        self.assertTrue(wizard.decoupled)
        self.assertEqual(self._open(wizard.action_fints_confirm()), wizard)
        self.assertTrue(wizard.pending)
        self.assertFalse(self._statement_lines())
        wizard.action_fints_confirm()
        self.assertEqual(len(self._statement_lines()), 3)
        self.assertEqual(self.provider.fints_state, "connected")

    @freeze_time("2026-10-02 10:00:00")
    def test_pull_wizard_tan_debug(self):
        """The debug pull confirmed with a TAN shows the fetched transactions
        and imports nothing"""
        self.provider.action_fints_connect()
        self.bank.transactions_tan = True
        self.bank.decoupled = False
        wizard = self._open(self._pull_wizard().action_debug())
        wizard.tan = "123456"
        action = wizard.action_fints_confirm()
        self.assertEqual(self.bank.tans, ["123456"])
        self.assertEqual(action["res_model"], "online.bank.statement.pull.debug")
        self.assertEqual(self._open(action).data.count("'payment_ref'"), 3)
        self.assertFalse(self._statement_lines())

    @freeze_time("2026-10-02 10:00:00")
    def test_pull_wizard_tan_dialog_aborted(self):
        """The bank ends the dialog of a pull for a wrong TAN: its error is
        shown, nothing is imported"""
        self.provider.action_fints_connect()
        self.bank.transactions_tan = True
        wizard = self._open(self._pull_wizard().action_pull())
        self.bank.tan_error = FinTSDialogAbortedError("9941 TAN ungültig")
        action = wizard.action_fints_confirm()
        self.assertEqual(action["tag"], "display_notification")
        self.assertIn("pull again: 9941 TAN ungültig", action["params"]["message"])
        self.assertFalse(self._statement_lines())

    @freeze_time("2026-10-02 10:00:00")
    def test_library_error_shown(self):
        """Any other error of python-fints, e.g. an unreachable server, is
        shown to the user: in a manual pull, in its confirmation and in the
        confirmation of 'Connect'"""
        error = FinTSConnectionError("Could not connect to FinTS endpoint")
        expected = "failed to access the bank: Could not connect"
        self.provider.action_fints_connect()

        self.bank.login_error = error
        with self.assertRaisesRegex(UserError, expected):
            self._pull_wizard().action_pull()
        self.bank.login_error = None

        self.bank.transactions_tan = True
        wizard = self._open(self._pull_wizard().action_pull())
        self.bank.tan_error = error
        with self.assertRaisesRegex(UserError, expected):
            wizard.action_fints_confirm()
        self.bank.tan_error = None

        wizard = self._open(self.provider.action_fints_connect())
        self.bank.tan_error = error
        with self.assertRaisesRegex(UserError, expected):
            wizard.action_confirm()
