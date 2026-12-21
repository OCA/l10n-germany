# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from datetime import date
from unittest import mock

from fints.exceptions import FinTSClientPINError
from freezegun import freeze_time

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from ..models.online_bank_statement_provider import PRODUCT_REGISTRATION_KEY
from .common import IBAN, PROVIDER_MODULE, FakeClient, FintsCase


@tagged("post_install", "-at_install")
class TestFintsConnect(FintsCase):
    """'Connect' on the provider, without a confirmation asked by the bank,
    and the settings of the connection"""

    def test_max_command_versions(self):
        """The highest versions of commands to use, for a bank which rejects
        a version it announces, are given to python-fints"""
        self.provider.action_fints_connect()
        self.assertEqual(self.bank.max_command_versions, {})
        self.provider.fints_max_command_versions = "HKKAZ:6, HKSAL:5"
        self.provider.action_fints_connect()
        self.assertEqual(self.bank.max_command_versions, {"HKKAZ": 6, "HKSAL": 5})
        with self.assertRaisesRegex(ValidationError, "HKKAZ:6"):
            self.provider.fints_max_command_versions = "HKKAZ 6"

    def test_command_version_rejected(self):
        """The bank rejects the highest version of fetching the transactions
        it announces (9010): the next lower one is tried and kept for the
        next fetches"""
        self.bank.mt940_versions_rejected = [7]
        self.provider.action_fints_connect()
        self.assertEqual(self.provider.fints_state, "connected")
        self.assertEqual(self.bank.mt940_versions_used, [7, 6])
        self.assertEqual(self.provider.fints_max_command_versions, "HKKAZ:6")
        self._pull()
        self.assertEqual(self.bank.mt940_versions_used, [7, 6, 6])
        self.assertTrue(self._statement_lines())

    @mute_logger(PROVIDER_MODULE)
    def test_command_version_rejected_all(self):
        """The bank rejects every version, for another reason: its error is
        shown, no limit is kept"""
        self.bank.mt940_versions_rejected = [5, 6, 7]
        with self.assertRaisesRegex(UserError, "9010 Verarbeitung nicht möglich"):
            self.provider.action_fints_connect()
        self.assertEqual(self.bank.mt940_versions_used, [7, 6, 5])
        self.assertFalse(self.provider.fints_max_command_versions)

    @freeze_time("2026-10-01 23:00:00")
    def test_connect(self):
        """Connecting logs in, stores the TAN methods of the bank and checks
        the access to the transactions"""
        admin = self.env.ref("base.user_admin")
        action = self.provider.with_user(admin).action_fints_connect()
        self.assertEqual(action["tag"], "display_notification")
        self.assertEqual(self.provider.fints_state, "connected")
        self.assertEqual(self.provider.fints_tan_mechanisms, "940: SecurePlus")
        # The user gets informed when the bank asks for a confirmation again
        self.assertIn(admin.partner_id, self.provider.message_partner_ids)
        # The access is checked for today of the provider: 23:00 UTC already
        # is the 02.10. in Berlin
        self.assertEqual(
            self.bank.fetched, [(IBAN, date(2026, 10, 2), date(2026, 10, 2))]
        )

    def test_connect_without_bank_account(self):
        """Without a bank account on the journal, connecting fails before the
        login"""
        self.journal.bank_account_id = False
        self.assertFalse(self.provider.account_number)
        with self.assertRaisesRegex(UserError, "Set the bank account of journal"):
            self.provider.action_fints_connect()
        self.assertEqual(self.bank.logins, 0)
        self.assertEqual(self.provider.fints_state, "disconnected")

    def test_connect_unknown_account(self):
        """The login has no access to the bank account of the journal"""
        self.bank.ibans = ["DE02120300000000202051"]
        with self.assertRaisesRegex(UserError, "not available"):
            self.provider.action_fints_connect()

    def test_connect_unknown_tan_mechanism(self):
        """The TAN method set on the provider is not offered by the bank"""
        self.provider.fints_tan_mechanism = "999"
        with self.assertRaisesRegex(UserError, "TAN method 999"):
            self.provider.action_fints_connect()

    def test_connect_one_step_mechanism(self):
        """python-fints keeps the one step method (999) if the bank allows
        it: the two step method of the bank is selected instead"""
        self.bank.auto_mechanism = "999"
        self.provider.action_fints_connect()
        self.assertEqual(self.bank.mechanism, "940")
        self.assertEqual(self.provider.fints_state, "connected")

    @mute_logger(PROVIDER_MODULE)
    def test_connect_error(self):
        """python-fints hides the error of the bank, e.g. for a BIC entered
        as bank code, the usual causes are shown. A rejected PIN is shown as
        such."""
        with mock.patch.object(
            FakeClient,
            "fetch_tan_mechanisms",
            side_effect=ValueError("Could not find system_id"),
        ):
            with self.assertRaisesRegex(UserError, "system_id(.|\n)*not the BIC"):
                self.provider.action_fints_connect()
        self.bank.login_error = FinTSClientPINError("PIN wrong?")
        with self.assertRaisesRegex(UserError, "PIN wrong"):
            self.provider.action_fints_connect()
        self.assertEqual(self.provider.fints_state, "disconnected")

    def test_product_registration(self):
        """One product registration number for all providers, from the
        settings"""
        self.provider.action_fints_connect()
        self.assertEqual(self.bank.product_ids, ["PRODUCT"])
        self.env["ir.config_parameter"].set_param(PRODUCT_REGISTRATION_KEY, False)
        with self.assertRaisesRegex(UserError, "product registration number"):
            self.provider.action_fints_connect()

    def test_blz_from_iban(self):
        """The bank code is taken from the IBAN of a new provider, then it is
        only changed by the user"""
        journal = self.env["account.journal"].create(
            {
                "name": "FinTS Bank 2",
                "type": "bank",
                "code": "FINT2",
                "bank_statements_source": "online",
                "bank_acc_number": "DE02 1203 0000 0000 2020 51",
            }
        )
        provider = self.env["online.bank.statement.provider"].create(
            {"service": "fints", "journal_id": journal.id}
        )
        self.assertEqual(provider.fints_blz, "12030000")
        # Kept editable, e.g. after a merger of the bank
        provider.fints_blz = "37040044"
        self.assertEqual(provider.fints_blz, "37040044")
        # Not overwritten when the bank account changes, which would bypass
        # write() and its check of the connection
        journal.bank_account_id = self.env["res.partner.bank"].create(
            {
                "acc_number": "DE91 1000 0000 0123 4567 89",
                "partner_id": journal.company_id.partner_id.id,
            }
        )
        self.assertEqual(provider.account_number, "DE91100000000123456789")
        self.assertEqual(provider.fints_blz, "37040044")
        with self.assertRaisesRegex(ValidationError, "8 digits"):
            provider.fints_blz = "BYLADEM1001"

    def test_journal_generate_unique_import_id(self):
        """FinTS journals always generate the missing import ids"""
        self.assertTrue(self.journal.generate_unique_import_id)
        with self.assertRaisesRegex(ValidationError, "must stay enabled"):
            self.journal.generate_unique_import_id = False

    def test_tan_segment_types_kept(self):
        """The commands the bank only accepts with a TAN segment are kept
        between the pulls, until the provider gets disconnected"""
        self.provider.action_fints_connect()
        self.assertFalse(self.provider.fints_tan_segment_types)
        client = self.provider._fints_get_client()
        self.assertFalse(client.tan_segment_types)
        client.tan_segment_types = frozenset({"HKKAZ", "HKCAZ"})
        self.provider._fints_store_client(client)
        self.assertEqual(self.provider.fints_tan_segment_types, "HKCAZ,HKKAZ")
        client = self.provider._fints_get_client()
        self.assertEqual(client.tan_segment_types, {"HKKAZ", "HKCAZ"})
        self.provider.action_fints_disconnect()
        self.assertFalse(self.provider.fints_tan_segment_types)
