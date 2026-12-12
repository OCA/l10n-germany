# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import json
from contextlib import contextmanager
from datetime import date, datetime
from types import SimpleNamespace
from unittest import mock

from cryptography.fernet import Fernet
from fints.exceptions import FinTSClientError, FinTSSCARequiredError
from fints.message import FinTSInstituteMessage
from fints.utils import mt940_to_array

from odoo.tests import common, new_test_user
from odoo.tools import config, file_open

from ..models.fints_client import FinTS3PinTanClient

MODULE = "odoo.addons.account_statement_import_online_fints"
PROVIDER_MODULE = MODULE + ".models.online_bank_statement_provider"
TAN_WIZARD_MODULE = MODULE + ".wizards.online_bank_statement_fints_tan"
TAN_MIXIN_MODULE = MODULE + ".wizards.online_bank_statement_fints_tan_mixin"
# The base module logs the failure of a scheduled pull
BASE_PROVIDER_MODULE = (
    "odoo.addons.account_statement_import_online.models.online_bank_statement_provider"
)

IBAN = "DE89370400440532013000"


SECOND_DAY = (
    "\n:20:STARTUMS\n:25:37040044/0532013000\n:28C:0\n"
    ":60F:C261002EUR1090,20\n"
    ":61:2610021002CR10,00NTRFNONREF\n:86:166?00SEPA-GUTSCHRIFT?20Rent\n"
    ":62F:C261002EUR1100,20\n-"
)


class FakeBank:
    """The bank behind FakeClient: how it behaves, set by the tests, and
    what it was sent, checked by them"""

    def __init__(self):
        # The accounts of the login
        self.ibans = [IBAN]
        # Provides the transactions as MT940, else as CAMT only
        self.mt940 = True
        # The number of confirmations it asks for on a login
        self.confirmations = 0
        # Asks for a confirmation to provide the transactions
        self.transactions_tan = False
        # Rejects fetching the transactions to ask for the confirmation
        self.sca_required = False
        # Confirmations are done in the banking app, else with a typed TAN
        self.decoupled = True
        # How often it lets the client ask whether the app confirmed
        self.max_polls = 3
        # The TAN method python-fints selects by itself
        self.auto_mechanism = "940"
        # Raised on a login, and on a TAN or a poll of the app
        self.login_error = None
        self.tan_error = None
        # Rejects the TAN for the transactions, without ending the dialog
        self.transactions_tan_rejected = False
        # The versions of fetching the MT940 transactions it announces, and
        # the ones of them it rejects
        self.mt940_versions = [5, 6, 7]
        self.mt940_versions_rejected = []
        # Changes to the transactions of the samples
        self.mt940_more_days = ""
        self.edit_sample = lambda sample: sample

        # What the clients sent
        self.logins = 0
        self.logins_used = []
        self.max_command_versions = None
        self.mt940_versions_used = []
        self.pins = []
        self.product_ids = []
        self.mechanism = None
        self.fetched = []
        self.tans = []
        self.polls = 0


class FakeTANResponse:
    """Replaces fints.client.NeedTANResponse, which needs real bank segments"""

    def __init__(self, decoupled=False, name="init"):
        self.decoupled = decoupled
        self.name = name
        # As set by python-fints for the commands of the fake bank
        self.resume_method = (
            "_continue_fetch_with_touchdowns" if name == "transactions" else "resume"
        )
        self.challenge_html = "Confirm the access"
        self.challenge_matrix = None
        self.challenge_hhduc = None

    def get_data(self):
        return f"{self.name}:{self.resume_method}".encode()

    @classmethod
    def from_data(cls, blob):
        name, resume_method = blob.decode().split(":")
        response = cls(name=name)
        response.resume_method = resume_method
        return response


class FakeClient:
    """Replaces fints.client.FinTS3PinTanClient, simulating a bank which
    needs `confirmations` confirmations on the dialog init. Like python-fints,
    it keeps the PIN and a fetch waiting for a TAN in the paused dialog, and
    continues after a TAN with the method named by the TAN request."""

    bank = None
    tan_segment_types = frozenset()

    def __init__(self, *args, **kwargs):
        self.pin = args[2]
        self.last_fetch = None
        self.bank.pins.append(self.pin)
        self.bank.product_ids.append(kwargs.get("product_id"))
        self.bank.logins_used.append(args[1])
        self.max_command_versions = dict(kwargs.get("max_command_versions") or {})
        self.bank.max_command_versions = dict(self.max_command_versions)
        self.from_data = kwargs.get("from_data")
        self.selected_tan_medium = None
        # The selected TAN method is restored from the stored client data
        self.selected_security_function = "940" if self.from_data else None
        self.init_tan_response = None
        self.bpd = SimpleNamespace(
            find_segment_first=lambda name: name == "HIKAZS" and self.bank.mt940,
            find_segments=lambda name: [
                SimpleNamespace(header=SimpleNamespace(version=version))
                for version in self.bank.mt940_versions
                if name == "HIKAZS" and self.bank.mt940
            ],
        )

    def fetch_tan_mechanisms(self):
        self.selected_security_function = self.bank.auto_mechanism
        return self.selected_security_function

    def get_tan_mechanisms(self):
        return {
            "940": SimpleNamespace(
                name="SecurePlus",
                wait_before_first_poll=5,
                wait_before_next_poll=2,
                decoupled_max_poll_number=self.bank.max_polls,
            )
        }

    def get_current_tan_mechanism(self):
        return self.selected_security_function

    def set_tan_mechanism(self, code):
        self.selected_security_function = code

    def is_tan_media_required(self):
        return False

    def __enter__(self):
        self.bank.mechanism = self.selected_security_function
        self.bank.logins += 1
        if self.bank.login_error:
            raise self.bank.login_error
        if self.bank.confirmations:
            self.init_tan_response = FakeTANResponse(decoupled=self.bank.decoupled)

    def __exit__(self, *args):
        pass

    def get_sepa_accounts(self):
        return [SimpleNamespace(iban=iban) for iban in self.bank.ibans]

    def get_transactions(self, account, start_date, end_date):
        assert self.bank.mt940
        self.last_fetch = ("get_transactions", account.iban, start_date, end_date)
        self.bank.fetched.append((account.iban, start_date, end_date))
        version = max(
            version
            for version in self.bank.mt940_versions
            if version <= self.max_command_versions.get("HKKAZ", 99)
        )
        self.bank.mt940_versions_used.append(version)
        if version in self.bank.mt940_versions_rejected:
            raise FinTSClientError("9010 Verarbeitung nicht möglich.")
        if self.bank.sca_required:
            raise FinTSSCARequiredError("Starke Authentifizierung erforderlich.")
        if self.bank.transactions_tan:
            return FakeTANResponse(decoupled=self.bank.decoupled, name="transactions")
        with file_open(
            "account_statement_import_online_fints/tests/samples/mt940.sta"
        ) as f:
            return mt940_to_array(
                self.bank.edit_sample(f.read()) + self.bank.mt940_more_days
            )

    def get_transactions_xml(self, account, start_date, end_date):
        assert not self.bank.mt940
        self.last_fetch = ("get_transactions_xml", account.iban, start_date, end_date)
        self.bank.fetched.append((account.iban, start_date, end_date))
        if self.bank.transactions_tan:
            return FakeTANResponse(decoupled=self.bank.decoupled, name="transactions")
        with file_open(
            "account_statement_import_online_fints/tests/samples/camt052.xml", "rb"
        ) as f:
            return [self.bank.edit_sample(f.read())], []

    def pause_dialog(self):
        fetch = self.last_fetch
        if fetch:
            fetch = [*fetch[:2], *(day.isoformat() for day in fetch[2:])]
        return json.dumps({"pin": self.pin, "fetch": fetch}).encode()

    @contextmanager
    def resume_dialog(self, dialog_data):
        dialog = json.loads(dialog_data)
        assert dialog["pin"] == self.pin
        fetch = dialog["fetch"]
        if fetch:
            fetch = (*fetch[:2], *(date.fromisoformat(day) for day in fetch[2:]))
        self.last_fetch = fetch
        yield self

    def send_tan(self, challenge, tan):
        if self.bank.tan_error:
            raise self.bank.tan_error
        assert challenge.decoupled == self.bank.decoupled
        self.bank.tans.append(tan)
        self.bank.polls += 1
        if challenge.name == "transactions":
            answer = b"HIRMG:2:2+0010::Nachricht entgegengenommen.'"
            if self.bank.transactions_tan_rejected:
                answer = (
                    b"HIRMG:2:2+9050::Nachricht teilweise fehlerhaft.'"
                    b"HIRMS:3:2:3+9941::TAN falsch.'"
                )
            else:
                self.bank.transactions_tan = False
            response = FinTSInstituteMessage(
                segments=b"HNHBK:1:3+000000000000+300+dialog+2'"
                + answer
                + b"HNHBS:4:1+2'"
            )
            return getattr(self, challenge.resume_method)(None, response)
        self.bank.confirmations -= 1
        if self.bank.confirmations:
            return FakeTANResponse(decoupled=self.bank.decoupled)
        return SimpleNamespace(name="init response")

    # The continuation of the module, run as python-fints runs it
    _continue_check_transactions_access = (
        FinTS3PinTanClient._continue_check_transactions_access
    )
    _raise_if_order_rejected = staticmethod(FinTS3PinTanClient._raise_if_order_rejected)

    def _continue_fetch_with_touchdowns(self, command_seg, response):
        method, iban, start_date, end_date = self.last_fetch
        return getattr(self, method)(SimpleNamespace(iban=iban), start_date, end_date)

    def deconstruct(self, including_private=False):
        return b"client data"


class FintsCase(common.TransactionCase):
    """A FinTS provider with a stored PIN, not connected yet, and a fake bank"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.key = Fernet.generate_key().decode()
        # Not enterClassContext, which needs Python 3.11, nor a started
        # patch.dict, which the patcher checks of Odoo do not support
        previous = config.options.get("fints_encryption_key")
        config.options["fints_encryption_key"] = cls.key
        cls.addClassCleanup(
            config.options.__setitem__, "fints_encryption_key", previous
        )
        cls.journal = cls.env["account.journal"].create(
            {
                "name": "FinTS Bank",
                "type": "bank",
                "code": "FINTS",
                "bank_statements_source": "online",
                "bank_acc_number": IBAN,
            }
        )
        cls.provider = cls.env["online.bank.statement.provider"].create(
            {
                "service": "fints",
                "journal_id": cls.journal.id,
                "statement_creation_mode": "daily",
                "tz": "Europe/Berlin",
                "fints_blz": "37040044",
                "api_base": "https://fints.example.com/",
                "username": "user",
                "fints_pin": "secret pin",
            }
        )
        cls.env["res.config.settings"].create(
            {"fints_product_registration": "PRODUCT"}
        ).execute()
        cls.accountant = new_test_user(
            cls.env, login="fints_accountant", groups="account.group_account_user"
        )

    def setUp(self):
        super().setUp()
        self.bank = FakeBank()
        FakeClient.bank = self.bank
        self.sleep = mock.Mock()
        for patcher in (
            mock.patch(PROVIDER_MODULE + ".sleep", self.sleep),
            # On the model, not the module: modules extending the client class,
            # e.g. for payments, must not bring the real client back
            mock.patch.object(
                type(self.provider), "_fints_get_client_class", lambda p: FakeClient
            ),
            mock.patch(PROVIDER_MODULE + ".NeedTANResponse", FakeTANResponse),
            mock.patch(TAN_WIZARD_MODULE + ".NeedTANResponse", FakeTANResponse),
            mock.patch(TAN_MIXIN_MODULE + ".NeedRetryResponse", FakeTANResponse),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _pull(self, scheduled=False):
        self.provider.with_context(scheduled=scheduled)._pull(
            datetime(2026, 10, 1, 8), datetime(2026, 10, 2, 8)
        )

    def _pull_wizard(self, **values):
        """Return the dialog 'Pull Online Bank Statement' of the provider"""
        return (
            self.env["online.bank.statement.pull.wizard"]
            .with_context(active_model=self.provider._name, active_id=self.provider.id)
            .create(
                {
                    "date_since": datetime(2026, 10, 1, 8),
                    "date_until": datetime(2026, 10, 2, 8),
                    **values,
                }
            )
        )

    def _open(self, action):
        """Return the dialog the action opens, as the web client opens it"""
        wizard = self.env[action["res_model"]].browse(action["res_id"])
        context = action.get("context")
        # An action of a view carries its context as an expression
        return wizard.with_context(**context) if isinstance(context, dict) else wizard

    def _statement_lines(self):
        return self.env["account.bank.statement.line"].search(
            [("journal_id", "=", self.journal.id)]
        )

    def _remove_statements(self):
        self._statement_lines().unlink()
        self.env["account.bank.statement"].search(
            [("journal_id", "=", self.journal.id)]
        ).unlink()

    def _assert_balances(self, statement, balance_start, balance_end_real):
        self.assertEqual(len(statement), 1)
        self.assertAlmostEqual(statement.balance_start, balance_start)
        self.assertAlmostEqual(statement.balance_end_real, balance_end_real)
        self.assertTrue(statement.is_complete)

    def _assert_not_scheduled(self):
        """The scheduled pull does not find the provider: it does not contact
        the bank and leaves the schedule alone"""
        self.provider.next_run = datetime(2026, 10, 2, 8)
        logins = self.bank.logins
        self.env["online.bank.statement.provider"]._scheduled_pull()
        self.assertEqual(self.bank.logins, logins)
        self.assertEqual(self.provider.next_run, datetime(2026, 10, 2, 8))
        self.assertFalse(self.provider.last_successful_run)
