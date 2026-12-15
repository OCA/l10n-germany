# Copyright 2026 Agent ERP GmbH
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import time
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import mock

from cryptography.fernet import Fernet
from fints.client import NeedTANResponse
from fints.exceptions import FinTSClientError, FinTSClientPINError
from fints.types import SegmentSequence

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import config, file_open

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.base.tests.common import DISABLED_MAIL_CONTEXT

from ..models.fints_payment_client import (
    FinTSPaymentClient,
    VopResult,
    parse_payment_status_report,
)
from ..models.fints_vop import HIVPP1, HKVPA1, HKVPP1

IBAN = "DE51201900030000463809"
HITAN = b"HITAN:5:6:4+4++ref123+Bitte in der App freigeben'"


def _sample(name):
    with file_open("account_payment_order_fints/tests/samples/" + name, "rb") as sample:
        return sample.read()


def _need_tan(command_seg):
    return NeedTANResponse(
        command_seg,
        SegmentSequence(HITAN).segments[0],
        "_continue_sepa_transfer",
        False,
        True,
    )


class FakePaymentClient:
    """Bank of the order tests, configured by the test"""

    def __init__(self, bank):
        self.bank = bank
        self.tan_segment_types = frozenset()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @contextmanager
    def resume_dialog(self, dialog_data):
        self.bank.resumed.append(dialog_data)
        yield self

    def pause_dialog(self):
        return b"dialog"

    def deconstruct(self, including_private=False):
        return b"client"

    def get_sepa_accounts(self):
        return [SimpleNamespace(iban=IBAN)]

    def transfer_segment(self, account, pain, multiple, control_sum, descriptor):
        self.bank.transfers.append((pain, multiple, control_sum, descriptor))
        # Any segment stands for the order
        return HKVPA1(vop_id=b"order")

    def check_transfer(self, command_seg):
        if isinstance(self.bank.error, Exception):
            raise self.bank.error
        if self.bank.error:
            raise FinTSClientError(self.bank.error)
        return self.bank.vop

    def execute_transfer(self, command_seg, vop_id):
        self.bank.executed.append(vop_id)
        return _need_tan(command_seg)

    def send_tan(self, challenge, tan):
        self.bank.polls += 1
        if self.bank.polls < self.bank.confirm_after:
            return _need_tan(challenge.command_seg)
        return SimpleNamespace(
            responses=[
                SimpleNamespace(code="0020", text="SEPA-Sammelüberweisung erfolgreich"),
                SimpleNamespace(code="0900", text="Freigabe erfolgreich"),
            ]
        )


@tagged("post_install", "-at_install")
class TestAccountPaymentOrderFints(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, **DISABLED_MAIL_CONTEXT))
        # The client state is stored encrypted
        previous = config.options.get("fints_encryption_key")
        config.options["fints_encryption_key"] = Fernet.generate_key().decode()
        cls.addClassCleanup(
            config.options.__setitem__, "fints_encryption_key", previous
        )
        cls.env.user.groups_id += cls.env.ref(
            "account_payment_order.group_account_payment"
        )
        # The company of the test is in USD, the transfers in EUR
        cls.eur = cls.setup_other_currency("EUR")
        cls.company = cls.env.company
        # pain.001.001.09 requires the city and country of the debtor
        cls.company.partner_id.write(
            {
                "country_id": cls.env.ref("base.de").id,
                "city": "Hamburg",
                "zip": "22767",
                "street": "Große Freiheit 1",
            }
        )
        cls.expense = cls.company_data["default_account_expense"]
        payable = cls.company_data["default_account_payable"]
        bank = cls.env["res.bank"].create(
            {"name": "Hamburger Volksbank", "bic": "GENODEF1HH2"}
        )
        company_bank = cls.env["res.partner.bank"].create(
            {
                "acc_number": IBAN,
                "bank_id": bank.id,
                "partner_id": cls.company.partner_id.id,
                "company_id": cls.company.id,
            }
        )
        method = cls.env.ref(
            "account_banking_sepa_credit_transfer.sepa_credit_transfer"
        )
        method.pain_version = "pain.001.001.09"
        cls.journal = cls.company_data["default_journal_bank"]
        cls.journal.write(
            {
                "bank_account_id": company_bank.id,
                "bank_statements_source": "online",
                "outbound_payment_method_line_ids": [
                    Command.create(
                        {
                            "payment_method_id": method.id,
                            "payment_account_id": cls.env["account.chart.template"]
                            .ref("account_journal_payment_credit_account_id")
                            .id,
                        }
                    )
                ],
            }
        )
        cls.payment_mode = cls.env["account.payment.mode"].create(
            {
                "name": "SEPA via FinTS",
                "company_id": cls.company.id,
                "payment_method_id": method.id,
                "bank_account_link": "fixed",
                "fixed_journal_id": cls.journal.id,
            }
        )
        cls.provider = cls.env["online.bank.statement.provider"].create(
            {
                "service": "fints",
                "journal_id": cls.journal.id,
                "company_id": cls.company.id,
                "api_base": "https://fints.example.com/",
                "username": "user",
            }
        )
        # Stands for the encrypted PIN, the client is mocked
        cls.provider.sudo().fints_pin_encrypted = "encrypted-pin"
        cls.provider.fints_state = "connected"
        cls.partners = cls.env["res.partner"]
        for name, iban in (
            ("Lieferant Eins", "DE02120300000000202051"),
            ("Lieferant Zwei", "DE02500105170137075030"),
        ):
            partner = cls.env["res.partner"].create(
                {"name": name, "company_id": cls.company.id}
            )
            partner.with_company(cls.company).property_account_payable_id = payable
            cls.env["res.partner.bank"].create(
                {
                    "acc_number": iban,
                    "partner_id": partner.id,
                    "bank_id": bank.id,
                    "allow_out_payment": True,
                }
            )
            cls.partners |= partner

    def setUp(self):
        super().setUp()
        self.bank = SimpleNamespace(
            vop=None,
            error=None,
            transfers=[],
            executed=[],
            resumed=[],
            polls=0,
            confirm_after=1,
        )
        patcher = mock.patch.object(
            type(self.provider),
            "_fints_get_client",
            lambda provider: FakePaymentClient(self.bank),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.sleep = mock.Mock()
        patcher = mock.patch(
            "odoo.addons.account_payment_order_fints.models."
            "account_payment_order.time.sleep",
            self.sleep,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _order(self, amounts=(42.0, 12.5)):
        """A generated payment order with one invoice per partner"""
        action = None
        for partner, amount in zip(self.partners, amounts, strict=True):
            invoice = self.env["account.move"].create(
                {
                    "move_type": "in_invoice",
                    "partner_id": partner.id,
                    "ref": f"R-{partner.id}",
                    "invoice_date": time.strftime("%Y-%m-%d"),
                    "currency_id": self.eur.id,
                    "payment_mode_id": self.payment_mode.id,
                    "partner_bank_id": partner.bank_ids.id,
                    "company_id": self.company.id,
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "name": "Service",
                                "account_id": self.expense.id,
                                "price_unit": amount,
                                "quantity": 1,
                                "tax_ids": [Command.clear()],
                            }
                        )
                    ],
                }
            )
            invoice.action_post()
            action = invoice.create_account_payment_line()
        order = self.env["account.payment.order"].browse(action["res_id"])
        order.draft2open()
        order.open2generated()
        return order

    def _vop(self, status, tx_statuses=None):
        tx_statuses = tx_statuses or [status]
        return VopResult(
            vop_id=b"vop-id",
            status=status,
            transactions=[
                {
                    "end_to_end_id": f"E2E{i}",
                    "status": tx_status,
                    "name": f"Lieferant {i}",
                    "iban": "DE02120300000000202051",
                    "info": None,
                }
                for i, tx_status in enumerate(tx_statuses)
            ],
            explanations={"RVMC": "Der Name stimmt nahezu überein."},
        )

    def _wizard(self, action):
        self.assertEqual(action["res_model"], "account.payment.order.fints.wizard")
        return self.env[action["res_model"]].browse(action["res_id"])

    # Order

    def test_send_match_confirm(self):
        """All payees match: the order is executed right away, the request
        waits for the confirmation in the app and sets the order to
        uploaded"""
        order = self._order()
        self.assertEqual(order.fints_provider_id, self.provider)
        self.bank.vop = self._vop("RCVC")
        self.bank.confirm_after = 2
        action = order.action_fints_send()
        self.assertEqual(action["params"]["type"], "success")
        pain, multiple, control_sum, descriptor = self.bank.transfers[0]
        self.assertIn(b"pain.001.001.09", pain)
        self.assertTrue(multiple)
        self.assertEqual(str(control_sum), "54.50")
        self.assertEqual(descriptor, "urn:iso:std:iso:20022:tech:xsd:pain.001.001.09")
        self.assertEqual(self.bank.executed, [b"vop-id"])
        self.assertEqual(self.bank.polls, 2)
        self.assertEqual(self.sleep.call_count, 2)
        self.assertEqual(order.fints_state, "done")
        self.assertEqual(order.state, "uploaded")
        self.assertIn("0020", order.fints_message)

    def test_send_confirm_later(self):
        """Not confirmed while the request waits: the user confirms later,
        the confirmation is polled again in the resumed dialog"""
        order = self._order()
        self.bank.vop = self._vop("RCVC")
        self.bank.confirm_after = 30
        wizard = self._wizard(order.action_fints_send())
        self.assertEqual(wizard.step, "tan")
        self.assertTrue(wizard.decoupled)
        self.assertEqual(order.fints_state, "confirmation")
        self.assertEqual(self.bank.polls, 25)
        wizard.action_confirm()
        self.assertEqual(order.state, "uploaded")
        self.assertEqual(self.bank.resumed, [b"dialog"])

    def test_send_asap_date(self):
        """Transfers are sent "as soon as possible" (1999-01-01), banks
        reject a requested execution date for HKCCS/HKCCM"""
        order = self._order()
        self.bank.vop = self._vop("RCVC")
        order.action_fints_send()
        pain = self.bank.transfers[0][0]
        self.assertIn(b"<Dt>1999-01-01</Dt>", pain)
        self.assertNotIn(time.strftime("%Y-%m-%d").encode(), pain.split(b"<PmtInf>")[1])

    def test_send_mismatch_execute(self):
        """A payee name almost matches: the result is shown, the order is only
        executed on request"""
        order = self._order()
        self.bank.vop = self._vop("RVMC", ["RCVC", "RVMC"])
        wizard = self._wizard(order.action_fints_send())
        self.assertEqual(wizard.step, "vop")
        self.assertFalse(self.bank.executed)
        self.assertIn("Lieferant 1", wizard.vop_result)
        self.assertIn("Der Name stimmt nahezu", wizard.vop_result)
        self.assertEqual(order.fints_state, "none")
        wizard.action_execute()
        self.assertEqual(self.bank.executed, [b"vop-id"])
        self.assertEqual(order.state, "uploaded")

    def test_send_mismatch_cancel(self):
        order = self._order()
        self.bank.vop = self._vop("RVNM")
        wizard = self._wizard(order.action_fints_send())
        wizard.action_cancel()
        self.assertFalse(self.bank.executed)
        self.assertEqual(order.fints_state, "none")
        self.assertEqual(order.state, "generated")

    def test_send_error(self):
        """An error of the bank is kept on the order, nothing is booked"""
        order = self._order()
        self.bank.error = "9010 Auftrag abgelehnt"
        action = order.action_fints_send()
        self.assertEqual(action["params"]["type"], "danger")
        self.assertEqual(order.fints_state, "failed")
        self.assertIn("9010", order.fints_message)
        self.assertEqual(order.state, "generated")
        order.action_fints_reset()
        self.assertEqual(order.fints_state, "none")

    def test_send_once(self):
        order = self._order()
        self.bank.vop = self._vop("RCVC")
        order.action_fints_send()
        with self.assertRaises(UserError):
            order.action_fints_send()

    def test_send_not_connected(self):
        order = self._order()
        self.provider.fints_state = "disconnected"
        with self.assertRaises(UserError):
            order.action_fints_send()

    def test_send_pin_not_stored(self):
        """Without the stored PIN (entered on each pull), payments are not
        sent"""
        order = self._order()
        self.provider.sudo().fints_pin_encrypted = False
        with self.assertRaisesRegex(UserError, "PIN"):
            order.action_fints_send()
        self.assertFalse(self.bank.transfers)

    def test_send_pin_rejected(self):
        """A rejected PIN disconnects the provider, so that the scheduled pull
        of the statements does not try it again and lock the access"""
        order = self._order()
        self.bank.error = FinTSClientPINError("9910 PIN falsch")
        action = order.action_fints_send()
        self.assertEqual(action["params"]["type"], "danger")
        self.assertEqual(order.fints_state, "failed")
        self.assertEqual(self.provider.fints_state, "disconnected")
        self.assertEqual(order.state, "generated")

    def test_send_instant_transfer(self):
        """Instant transfers are not sent in a credit transfer order, the
        banks reject them"""
        order = self._order()
        order.payment_line_ids[0].local_instrument = "INST"
        with self.assertRaisesRegex(UserError, "Instant transfers"):
            order.action_fints_send()
        self.assertFalse(self.bank.transfers)

    def test_forged_wizard(self):
        order = self._order()
        self.bank.vop = self._vop("RVMC")
        wizard = self._wizard(order.action_fints_send())
        wizard.vop_id = b"Zm9yZ2Vk"
        with self.assertRaises(UserError):
            wizard.action_execute()
        self.assertFalse(self.bank.executed)

    def test_accountant_cannot_send(self):
        order = self._order()
        accountant = self.env["res.users"].create(
            {
                "name": "Accountant",
                "login": "fints_payment_accountant",
                "company_id": self.company.id,
                "company_ids": [Command.set(self.company.ids)],
                "groups_id": [
                    Command.set(
                        (
                            self.env.ref("account.group_account_user")
                            + self.env.ref(
                                "account_payment_order.group_account_payment"
                            )
                        ).ids
                    )
                ],
            }
        )
        with self.assertRaises(AccessError):
            order.with_user(accountant).action_fints_send()

    # Client

    def test_parse_payment_status_report(self):
        """Payment status report of the Volksbank (Atruvia) for one payee"""
        status, transactions, explanations = parse_payment_status_report(
            _sample("pain002_rcvc.xml")
        )
        self.assertEqual(status, "RCVC")
        self.assertEqual(len(transactions), 1)
        self.assertEqual(transactions[0]["status"], "RCVC")
        self.assertEqual(transactions[0]["name"], "Max Mustermann")
        self.assertEqual(transactions[0]["iban"], "DE02120300000000202051")
        self.assertEqual(set(explanations), {"RCVC", "RVMC", "RVNM", "RVNA"})
        self.assertTrue(explanations["RVMC"].startswith("Der von Ihnen"))

    def _client(self, bpd=b""):
        client = FinTSPaymentClient(
            "20190003", "user", "pin", "https://fints.example.com/", product_id="P"
        )
        client.bpd = SegmentSequence(
            b"HIVPPS:30:1:4+1+1+0+999:N:V:J:N"
            b":urn?:iso?:std?:iso?:20022?:tech?:xsd?:pain.002.001.10:HKCCS:HKCCM'" + bpd
        )
        client._sleep = mock.Mock()
        return client

    @staticmethod
    def _transfer_seg():
        """Stands for an order segment (HKCCS), the dialog is mocked"""
        return SimpleNamespace(header=SimpleNamespace(type="HKCCS"))

    def test_client_vop_format(self):
        client = self._client()
        self.assertEqual(
            client.get_vop_format("HKCCM"),
            "urn:iso:std:iso:20022:tech:xsd:pain.002.001.10",
        )
        self.assertIsNone(client.get_vop_format("HKIPZ"))
        client.bpd = SegmentSequence(b"")
        self.assertIsNone(client.get_vop_format("HKCCM"))

    def _run(self, client, responses, function):
        """Run function with a dialog answering responses in turn, return its
        result and the sent segments"""
        sent = []
        answers = iter(responses)

        def send(*segments):
            sent.append(segments)
            return SegmentSequence(next(answers))

        dialog = mock.MagicMock()
        dialog.send.side_effect = send
        # send_tan() opens the dialog with "with"
        dialog.__enter__.return_value = dialog
        with (
            mock.patch.object(client, "_get_dialog", return_value=dialog),
            mock.patch.object(client, "_get_tan_segment", return_value="HKTAN"),
            mock.patch.object(client, "is_challenge_structured", return_value=False),
        ):
            return function(), sent

    def test_client_check_polls(self):
        """The verification is polled with the polling id and the touchdown
        point of the 3040, until the bank sends the report"""
        client = self._client()
        report = _sample("pain002_rcvc.xml")
        first = (
            b"HIRMG:2:2+3060::Teilweise liegen Warnungen/Hinweise vor.'"
            b"HIRMS:3:2:3+3040::Es liegen weitere Informationen vor.:staticscrollref"
            b"+3945::Freigabe ohne VOP-Bestaetigung nicht moeglich.'"
            b"HIVPP:4:1:3+++@4@poll+++++2'"
        )
        second = (
            b"HIRMG:2:2+0010::Nachricht entgegengenommen.'"
            b"HIVPP:3:1:3+@6@vop-id+20261119:090345++"
            b"urn?:iso?:std?:iso?:20022?:tech?:xsd?:pain.002.001.10+@"
            + str(len(report)).encode()
            + b"@"
            + report
            + b"'"
        )
        command_seg = self._transfer_seg()
        result, sent = self._run(
            client, [first, second], lambda: client.check_transfer(command_seg)
        )
        self.assertEqual(len(sent), 2)
        self.assertIsInstance(sent[0][0], HKVPP1)
        self.assertIs(sent[0][1], command_seg)
        self.assertEqual(sent[1][0].polling_id, b"poll")
        self.assertEqual(sent[1][0].aufsetzpunkt, "staticscrollref")
        client._sleep.assert_called_once_with(2)
        self.assertTrue(result.is_match)
        self.assertEqual(result.vop_id, b"vop-id")

    def test_client_execute_decoupled(self):
        """The order is sent again with HKVPA, the bank asks for the
        confirmation in the app (3955)"""
        client = self._client()
        command_seg = self._transfer_seg()
        answer = (
            b"HIRMG:2:2+3060::Teilweise liegen Warnungen/Hinweise vor.'"
            b"HIRMS:3:2:5+3955::Sicherheitsfreigabe erfolgt ueber anderen Kanal.'"
            + HITAN
        )
        result, sent = self._run(
            client,
            [answer],
            lambda: client.execute_transfer(command_seg, b"vop-id"),
        )
        self.assertIsInstance(sent[0][0], HKVPA1)
        self.assertEqual(sent[0][0].vop_id, b"vop-id")
        self.assertEqual(sent[0][1:], (command_seg, "HKTAN"))
        self.assertIsInstance(result, NeedTANResponse)
        self.assertTrue(result.decoupled)

    def test_client_error(self):
        client = self._client()
        with self.assertRaises(FinTSClientError):
            self._run(
                client,
                [
                    b"HIRMG:2:2+9050::Teilweise fehlerhaft.'"
                    b"HIRMS:3:2:3+9010::Abgelehnt.'"
                ],
                lambda: client.check_transfer(self._transfer_seg()),
            )

    def test_hivpp_segment(self):
        hivpp = SegmentSequence(b"HIVPP:5:1:3+@3@vid+20261119:090345+++@4@<x/>'")
        segment = hivpp.find_segment_first(HIVPP1)
        self.assertEqual(segment.vop_id, b"vid")
        self.assertEqual(segment.payment_status_report, b"<x/>")

    def _poll(self, answer):
        """Poll a decoupled confirmation of a transfer, the bank answers"""
        client = self._client()
        command_seg = self._transfer_seg()
        challenge = _need_tan(command_seg)
        with mock.patch.object(
            client,
            "_continue_sepa_transfer",
            side_effect=lambda seg, response: ("done", response),
            create=True,
        ):
            result, sent = self._run(
                client, [answer], lambda: client.send_tan(challenge, "")
            )
        self.assertEqual(sent, [("HKTAN",)])
        return result

    def test_client_poll_pending_without_hitan(self):
        """Atruvia answers the poll of a pending confirmation with 3956 and
        without HITAN, python-fints 4 raises "No TAN status received" then"""
        result = self._poll(
            b"HIRMG:2:2+3060::Teilweise liegen Warnungen/Hinweise vor.'"
            b"HIRMS:3:2:4+3956::Starke Kundenauthentifizierung noch ausstehend.'"
        )
        self.assertIsInstance(result, NeedTANResponse)
        self.assertTrue(result.decoupled)

    def test_client_poll_confirmed_without_hitan(self):
        """Once confirmed, Atruvia answers the poll directly with the answer
        to the order"""
        result = self._poll(
            b"HIRMG:2:2+0010::Nachricht entgegengenommen.'"
            b"HIRMS:3:2:4+0020::Auftrag ausgefuehrt.'"
        )
        self.assertEqual(result[0], "done")

    def test_client_error_9010_in_open_dialog(self):
        """A 9010 rejecting the order shows the message of the bank, not the
        hint of python-fints about the bank code"""
        client = self._client()
        response = SimpleNamespace(
            code="9010", text="Ungültiger Wert in Pain Nachricht.", parameters=[]
        )
        with self.assertRaisesRegex(FinTSClientError, "Ungültiger Wert"):
            client._process_response(SimpleNamespace(open=True), None, response)
        with self.assertRaisesRegex(FinTSClientError, "could not fetch BPD"):
            client._process_response(SimpleNamespace(open=False), None, response)
