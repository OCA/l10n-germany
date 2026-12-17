# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from datetime import date, datetime

from fints.exceptions import FinTSClientPINError, FinTSClientTemporaryAuthError
from freezegun import freeze_time

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import BASE_PROVIDER_MODULE, IBAN, SECOND_DAY, FintsCase


@tagged("post_install", "-at_install")
class TestFintsPull(FintsCase):
    """Pulling the statements of a connected provider, without a confirmation
    asked by the bank: the transactions, the days fetched, the statements"""

    def test_pull_not_connected(self):
        """A provider has to be connected before its first pull"""
        with self.assertRaisesRegex(UserError, "not connected"):
            self._pull()

    @freeze_time("2026-10-02 10:00:00")
    def test_pull_mt940(self):
        """The MT940 transactions of a day become one statement with its
        balances, pulling them again does not duplicate them"""
        self.provider.action_fints_connect()
        self._pull()
        lines = self._statement_lines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(sorted(lines.mapped("amount")), [-4.9, -4.9, 100.0])
        self.assertEqual(len(set(lines.mapped("unique_import_id"))), 3)
        self._assert_balances(lines.statement_id, 1000.0, 1090.2)
        customer_line = lines.filtered(lambda line: line.amount == 100)
        self.assertEqual(customer_line.payment_ref, "Invoice INV/2026/0001")
        self.assertEqual(customer_line.ref, "E2E123")
        self.assertEqual(customer_line.partner_name, "Some Customer")
        self.assertEqual(customer_line.account_number, "DE02120300000000202051")
        self.assertIn("Posting Text: SEPA-GUTSCHRIFT", customer_line.narration)
        fee_line = lines.filtered(lambda line: line.amount < 0)[0]
        self.assertEqual(fee_line.payment_ref, "Kontofuehrung")
        self.assertFalse(fee_line.ref)
        self._pull()
        self.assertEqual(self._statement_lines(), lines)

    @freeze_time("2026-10-02 10:00:00")
    def test_pull_mt940_padded_fields(self):
        """Some banks pad the MT940 fields with spaces and send placeholders
        as references, a counterparty may come without IBAN"""
        self.bank.mt940_more_days = (
            "\n:20:STARTUMS\n:25:37040044/0532013000\n:28C:0\n"
            ":60F:C261002EUR1090,20\n"
            ":61:2610021002CR1190,00NTRFNONREF\n"
            ":86:166?00EURO-Ueberweisung?20EREF+NOTPROVIDED          "
            "?21SVWZ+Invoice INV/2026/0002 ?32Other Customer\n"
            ":61:2610021002DR10,00NMSC2700142         \n"
            ":86:805?00ENTGELTABSCHLUSS?20Kontofuehrung\n"
            ":62F:C261002EUR2270,20\n-"
        )
        self.provider.action_fints_connect()
        # The 02.10. in Berlin
        self.provider._pull(datetime(2026, 10, 1, 22), datetime(2026, 10, 2, 22))
        lines = self._statement_lines()
        self.assertEqual(len(lines), 2)
        self._assert_balances(lines.statement_id, 1090.2, 2270.2)
        customer_line = lines.filtered(lambda line: line.amount > 0)
        self.assertEqual(customer_line.payment_ref, "Invoice INV/2026/0002")
        self.assertFalse(customer_line.ref)
        self.assertNotIn("NOTPROVIDED", customer_line.narration)
        self.assertEqual(customer_line.partner_name, "Other Customer")
        self.assertFalse(customer_line.account_number)
        self.assertEqual(lines.filtered(lambda line: line.amount < 0).ref, "2700142")

    @freeze_time("2026-10-02 10:00:00")
    def test_pull_camt(self):
        """A bank without MT940 is asked for CAMT, with the same result"""
        self.bank.mt940 = False
        self.provider.action_fints_connect()
        self.bank.fetched.clear()
        self._pull()
        self.assertEqual(
            self.bank.fetched, [(IBAN, date(2026, 10, 1), date(2026, 10, 2))]
        )
        lines = self._statement_lines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(sorted(lines.mapped("amount")), [-4.9, -4.9, 100.0])
        self.assertEqual(len(set(lines.mapped("unique_import_id"))), 3)
        self._assert_balances(lines.statement_id, 1000.0, 1090.2)
        customer_line = lines.filtered(lambda line: line.amount == 100)
        self.assertEqual(customer_line.partner_name, "Some Customer")
        self.assertEqual(customer_line.account_number, "DE02120300000000202051")
        self.assertEqual(customer_line.payment_ref, "Invoice INV/2026/0001")
        self._pull()
        self.assertEqual(self._statement_lines(), lines)

    @freeze_time("2026-10-02 10:00:00")
    def test_pull_camt_placeholders(self):
        """A credit transfer without remittance information is labeled with
        the additional entry information instead of placeholders"""
        self.bank.mt940 = False
        self.bank.edit_sample = lambda camt: camt.replace(
            b"<RmtInf><Ustrd>Invoice INV/2026/0001</Ustrd></RmtInf>",
            b"<Refs><EndToEndId>NOTPROVIDED</EndToEndId></Refs>",
        ).replace(
            b"</NtryDtls>",
            b"</NtryDtls><AddtlNtryInf>Gutschr. SEPA</AddtlNtryInf>",
        )
        self.provider.action_fints_connect()
        self._pull()
        lines = self._statement_lines()
        customer_line = lines.filtered(lambda line: line.amount == 100)
        self.assertEqual(customer_line.payment_ref, "Gutschr. SEPA")
        self.assertEqual(customer_line.partner_name, "Some Customer")
        self.assertFalse(any(lines.mapped("ref")))

    @freeze_time("2026-10-02 10:00:00")
    def test_pull_balance_not_reported(self):
        """Without the closing balance from the bank, the statement gets no
        balances of the import, not the 0 of a parsed CAMT report"""
        self.provider.action_fints_connect()
        without_closing_balance = {
            True: lambda mt940: mt940.replace(":62F:C261001EUR1090,20\n", ""),
            False: lambda camt: camt.replace(b"<Cd>CLBD</Cd>", b"<Cd>XXXX</Cd>"),
        }
        for mt940, edit_sample in without_closing_balance.items():
            with self.subTest(mt940=mt940):
                self.bank.mt940 = mt940
                self.bank.edit_sample = edit_sample
                self._remove_statements()
                self._pull()
                statement = self._statement_lines().statement_id
                self.assertEqual(len(statement.line_ids), 3)
                # Computed by Odoo from the lines
                self.assertAlmostEqual(statement.balance_start, 0)
                self.assertAlmostEqual(statement.balance_end_real, 90.2)

    def test_pull_until_today_of_provider(self):
        """A pull until tomorrow only asks the bank until today. Today is the
        day in the timezone of the provider, whatever the one of the user."""
        self.env.user.tz = "UTC"
        for now, today in (
            ("2026-10-01 10:00:00", date(2026, 10, 1)),
            # Already the 02.10. in Berlin
            ("2026-10-01 23:00:00", date(2026, 10, 2)),
        ):
            with self.subTest(now=now), freeze_time(now):
                self.provider.action_fints_connect()
                self.bank.fetched.clear()
                self._pull()
                self.assertEqual(self.bank.fetched, [(IBAN, date(2026, 10, 1), today)])

    @freeze_time("2026-10-15 10:00:00")
    def test_pull_days_of_provider(self):
        """A pull of the 01.10. from midnight to midnight in the timezone of
        the provider, as entered in the pull dialog, only fetches the 01.10.
        and dates its lines on that day, east and west of UTC"""
        midnights = {
            "Europe/Berlin": (datetime(2026, 9, 30, 22), datetime(2026, 10, 1, 22)),
            "America/New_York": (datetime(2026, 10, 1, 4), datetime(2026, 10, 2, 4)),
        }
        for tz, (date_since, date_until) in midnights.items():
            self.provider.tz = tz
            self.provider.action_fints_connect()
            for mt940 in (True, False):
                with self.subTest(tz=tz, mt940=mt940):
                    self.bank.mt940 = mt940
                    self.bank.fetched.clear()
                    self._remove_statements()
                    self.provider._pull(date_since, date_until)
                    self.assertEqual(
                        self.bank.fetched,
                        [(IBAN, date(2026, 10, 1), date(2026, 10, 1))],
                    )
                    lines = self._statement_lines()
                    self.assertEqual(len(lines), 3)
                    self.assertEqual(set(lines.mapped("date")), {date(2026, 10, 1)})
                    self._assert_balances(lines.statement_id, 1000.0, 1090.2)

    @freeze_time("2026-10-03 10:00:00")
    def test_pull_several_days(self):
        """The statement periods of a pull are fetched at once, with one login,
        each statement gets the lines and balances of its day"""
        self.provider.action_fints_connect()
        self.bank.fetched.clear()
        self.bank.logins = 0
        self.bank.mt940_more_days = SECOND_DAY
        self.provider._pull(datetime(2026, 9, 30, 22), datetime(2026, 10, 2, 22))
        self.assertEqual(
            self.bank.fetched, [(IBAN, date(2026, 10, 1), date(2026, 10, 2))]
        )
        self.assertEqual(self.bank.logins, 1)
        statements = self._statement_lines().statement_id.sorted("name")
        self.assertEqual(
            statements.mapped("name"), ["FINTS/2026-10-01", "FINTS/2026-10-02"]
        )
        self._assert_balances(statements[0], 1000.0, 1090.2)
        self._assert_balances(statements[1], 1090.2, 1100.2)
        self.assertEqual(statements[1].line_ids.payment_ref, "Rent")
        # The next pull fetches again
        self.provider._pull(datetime(2026, 10, 1, 22), datetime(2026, 10, 2, 22))
        self.assertEqual(len(self.bank.fetched), 2)
        self.assertEqual(len(self._statement_lines()), 4)

    @freeze_time("2026-10-03 10:00:00")
    def test_pull_several_days_debug(self):
        """The debug pull shows the fetched transactions once"""
        self.provider.action_fints_connect()
        data = self.provider.with_context(
            account_statement_online_import_debug=True
        )._pull(datetime(2026, 9, 30, 22), datetime(2026, 10, 2, 22))
        # The lines and the statement values of each of the two days: all
        # lines are shown with the first day, none with the second one
        self.assertEqual(len(data), 4)
        self.assertEqual(len(data[0]), 3)
        self.assertEqual(data[2:], [[], {}])

    @freeze_time("2026-10-02 10:00:00")
    def test_pull_several_days_monthly(self):
        """A monthly statement takes the opening balance of the first day and
        the closing balance of the last one"""
        self.provider.statement_creation_mode = "monthly"
        self.provider.action_fints_connect()
        self.bank.mt940_more_days = SECOND_DAY
        self.provider._pull(datetime(2026, 9, 30, 22), datetime(2026, 10, 2, 22))
        lines = self._statement_lines()
        self.assertEqual(len(lines), 4)
        self._assert_balances(lines.statement_id, 1000.0, 1100.2)

    @freeze_time("2026-10-02 10:00:00")
    def test_scheduled_pull(self):
        """With a stored PIN and login, the scheduled pull pulls the
        statements"""
        self.provider.action_fints_connect()
        self.provider.next_run = datetime(2026, 10, 2, 8)
        logins = self.bank.logins
        self.env["online.bank.statement.provider"]._scheduled_pull()
        self.assertEqual(self.bank.logins, logins + 1)
        self.assertTrue(self.provider.last_successful_run)
        self.assertGreater(self.provider.next_run, datetime(2026, 10, 2, 9))

    @freeze_time("2026-10-02 10:00:00")
    def test_scheduled_pull_not_connected(self):
        """A provider which is not connected waits for 'Connect', also with a
        stored PIN and login: the scheduled pull does not post a failure on it
        at every run"""
        self.assertTrue(self.provider.fints_pin_set)
        self.assertEqual(self.provider.fints_state, "disconnected")
        messages = self.provider.message_ids
        self._assert_not_scheduled()
        self.bank.transactions_tan = True
        self.provider.action_fints_connect()
        self.assertEqual(self.provider.fints_state, "tan_required")
        self._assert_not_scheduled()
        self.assertEqual(self.provider.message_ids, messages)

    @freeze_time("2026-10-02 10:00:00")
    @mute_logger(BASE_PROVIDER_MODULE)
    def test_pull_login_rejected(self):
        """After the bank rejected the PIN or locked the access, the provider
        is disconnected and its followers are informed. The bank is not
        contacted again: further tries would lock the online access."""
        for error in (
            FinTSClientPINError("PIN wrong?"),
            FinTSClientTemporaryAuthError("Account is temporarily locked."),
        ):
            with self.subTest(error=error):
                self.bank.login_error = None
                self.provider.action_fints_connect()
                self.bank.login_error = error
                logins = self.bank.logins
                old_messages = self.provider.message_ids
                self._pull(scheduled=True)
                self.assertEqual(self.provider.fints_state, "disconnected")
                messages = self.provider.message_ids - old_messages
                self.assertTrue(
                    messages.filtered(lambda m: "rejected the login" in m.body)
                )
                self._pull(scheduled=True)
                self.assertEqual(self.bank.logins, logins + 1)

    @freeze_time("2026-10-02 10:00:00")
    def test_pull_wizard_login_rejected(self):
        """A manual pull shows that the bank rejected the stored PIN instead
        of raising it, which would roll back the disconnection"""
        self.provider.action_fints_connect()
        self.bank.login_error = FinTSClientPINError("PIN wrong?")
        action = self._pull_wizard().action_pull()
        self.assertIn("rejected the login", action["params"]["message"])
        self.assertEqual(self.provider.fints_state, "disconnected")
