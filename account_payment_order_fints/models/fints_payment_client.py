# Copyright 2026 Agent ERP GmbH
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""SEPA credit transfers with Verification of Payee for python-fints < 5"""

import re
import time
from dataclasses import dataclass, field

from fints.client import NeedTANResponse
from fints.exceptions import FinTSClientError
from fints.segments.transfer import HKCCM1, HKCCS1
from fints.types import SegmentSequence
from lxml import etree

from odoo.addons.account_statement_import_online_fints.models.fints_client import (
    FinTS3PinTanClient,
)

from .fints_vop import HIVPP1, HKVPA1, HKVPP1, PSRD1

VOP_DEFAULT_FORMAT = "urn:iso:std:iso:20022:tech:xsd:pain.002.001.10"
VOP_FORMAT_RE = re.compile(rb"urn:iso:std:iso:20022:tech:xsd:pain\.002\.\d{3}\.\d{2}")
# Results of the verification of payee
VOP_MATCH = "RCVC"
VOP_PENDING = "PDNG"
# Maximum number of polls for the result of the verification
VOP_MAX_POLLS = 15


@dataclass
class VopResult:
    """Result of the verification of payee of a transfer"""

    vop_id: bytes = None
    # Result of the whole order (group status of the pain.002, or the
    # result of the single transaction)
    status: str = None
    # One dict per transaction: end_to_end_id, status, name (as known by
    # the bank, if it differs)
    transactions: list = field(default_factory=list)
    # Text of the bank to show before executing despite a mismatch
    notice: str = None
    # Explanations of the bank per result code
    explanations: dict = field(default_factory=dict)

    @property
    def is_match(self):
        statuses = {t["status"] for t in self.transactions} or {self.status}
        return statuses == {VOP_MATCH}


def parse_payment_status_report(xml):
    """Return the group status, the transaction results and the explanations
    of the bank per result of a pain.002 (payment status report of the
    verification of payee).

    Atruvia sends the explanations of all results on the group level, each
    line prefixed with its result code ("RVMC Der von Ihnen ...").
    """
    if isinstance(xml, str):
        xml = xml.encode()
    root = etree.fromstring(xml)
    ns = {"ns": root.nsmap.get(None)} if root.nsmap.get(None) else {}
    prefix = "ns:" if ns else ""

    def text(node, path):
        found = node.xpath(path.replace("ns:", prefix), namespaces=ns)
        return found[0].text.strip() if found and found[0].text else None

    group_status = text(root, ".//ns:OrgnlGrpInfAndSts/ns:GrpSts")
    transactions = []
    for tx in root.xpath(".//" + prefix + "TxInfAndSts", namespaces=ns):
        transactions.append(
            {
                "end_to_end_id": text(tx, "ns:OrgnlEndToEndId"),
                "status": text(tx, "ns:TxSts"),
                "name": text(tx, "ns:OrgnlTxRef/ns:Cdtr/ns:Pty/ns:Nm"),
                "iban": text(tx, "ns:OrgnlTxRef/ns:CdtrAcct/ns:Id/ns:IBAN"),
                # e.g. the name known by the bank for a close match
                "info": " ".join(
                    node.text.strip()
                    for node in tx.xpath(
                        ".//" + prefix + "StsRsnInf/" + prefix + "AddtlInf",
                        namespaces=ns,
                    )
                    if node.text
                )
                or None,
            }
        )
    if not group_status and transactions:
        statuses = {t["status"] for t in transactions}
        group_status = statuses.pop() if len(statuses) == 1 else None
    explanations = {}
    for node in root.xpath(
        ".//" + prefix + "OrgnlGrpInfAndSts//" + prefix + "AddtlInf", namespaces=ns
    ):
        line = (node.text or "").strip()
        code, __, rest = line.partition(" ")
        if len(code) == 4 and code.isupper():
            explanations.setdefault(code, []).append(rest)
    explanations = {code: " ".join(lines) for code, lines in explanations.items()}
    return group_status, transactions, explanations


class FinTSPaymentClient(FinTS3PinTanClient):
    """FinTS client sending SEPA credit transfers with Verification of Payee.

    Steps, each within the standing dialog of the client (``with client:``
    or ``client.resume_dialog()``):

    1. :meth:`check_transfer` sends the order with HKVPP and returns the
       :class:`VopResult` (or, without VoP, already the answer of step 2).
    2. :meth:`execute_transfer` sends the order again with HKVPA and the VOP
       id; the bank asks for the confirmation (``NeedTANResponse``).
    3. :meth:`send_tan` polls the decoupled confirmation, until the bank
       returns the ``TransactionResponse``.
    """

    #: Seconds to wait between two polls of the result of the verification
    vop_poll_wait = 2

    def _sleep(self, seconds):
        time.sleep(seconds)

    def get_vop_format(self, segment_type):
        """Return the format of the payment status report for the
        verification of payee of the order type, or None if the bank needs
        none for it (no parameters HIVPPS, or the order is not listed)"""
        hivpps = self.bpd.find_segment_first("HIVPPS")
        if not hivpps:
            return None
        # The colons of the format names are escaped ("urn?:iso?:...")
        data = SegmentSequence([hivpps]).render_bytes().replace(b"?:", b":")
        if segment_type.encode() not in data:
            return None
        found = VOP_FORMAT_RE.findall(data)
        return found[0].decode() if found else VOP_DEFAULT_FORMAT

    def transfer_segment(
        self, account, pain_message, multiple, control_sum, pain_descriptor
    ):
        """Return the order segment, as python-fints' sepa_transfer() builds
        it (HKCCM for several transactions, HKCCS for one)"""
        command_class = HKCCM1 if multiple else HKCCS1
        hiccxs, hkccx = self._find_highest_supported_command(
            command_class, return_parameter_segment=True
        )
        seg = hkccx(
            account=hkccx._fields["account"].type.from_sepa_account(account),
            sepa_descriptor=pain_descriptor,
            sepa_pain_message=pain_message,
        )
        if multiple:
            seg.sum_amount.amount = control_sum
            seg.sum_amount.currency = "EUR"
        return seg

    @staticmethod
    def _response_codes(response):
        return {
            resp.code
            for seg in response.find_segments(["HIRMG", "HIRMS"])
            for resp in seg.responses
        }

    @staticmethod
    def _response_texts(response):
        return [
            f"{resp.code} {resp.text}"
            for seg in response.find_segments(["HIRMG", "HIRMS"])
            for resp in seg.responses
            if resp.code.startswith("9")
        ]

    @staticmethod
    def _touchdown(response):
        """Return the touchdown point (Aufsetzpunkt) of a 3040"""
        for seg in response.find_segments(["HIRMG", "HIRMS"]):
            for resp in seg.responses:
                if resp.code == "3040" and resp.parameters:
                    return resp.parameters[0]
        return None

    def _raise_on_error(self, response):
        errors = self._response_texts(response)
        if errors:
            raise FinTSClientError("; ".join(errors))

    def check_transfer(self, command_seg):
        """Send the order for the verification of payee.

        :return: a :class:`VopResult`, or, if the bank needs no VoP for the
            order, the answer of :meth:`execute_transfer`
        """
        vop_format = self.get_vop_format(command_seg.header.type)
        if not vop_format:
            return self.execute_transfer(command_seg, None)
        dialog = self._get_dialog()
        reports = PSRD1(psrd=[vop_format])
        tan_seg = self._get_tan_segment(command_seg, "4")
        response = dialog.send(HKVPP1(supported_reports=reports), command_seg, tan_seg)
        self._raise_on_error(response)
        hivpp = response.find_segment_first(HIVPP1)
        touchdown = self._touchdown(response)
        polls = 0
        while hivpp is not None and not self._vop_has_result(hivpp):
            if polls >= VOP_MAX_POLLS or not hivpp.polling_id:
                break
            self._sleep(hivpp.wait_for_seconds or self.vop_poll_wait)
            kwargs = {"supported_reports": reports, "polling_id": hivpp.polling_id}
            if touchdown:
                kwargs["aufsetzpunkt"] = touchdown
            response = dialog.send(HKVPP1(**kwargs))
            self._raise_on_error(response)
            hivpp = response.find_segment_first(HIVPP1) or hivpp
            touchdown = self._touchdown(response) or touchdown
            polls += 1
        if hivpp is None:
            raise FinTSClientError("The bank sent no result of the verification.")
        result = self._vop_result(hivpp)
        if not result.status or result.status == VOP_PENDING:
            raise FinTSClientError(
                "The bank sent no result of the verification in time."
            )
        return result

    @staticmethod
    def _vop_has_result(hivpp):
        single = hivpp.vop_single_result
        if single is not None and getattr(single, "result", None):
            return True
        return bool(hivpp.payment_status_report) or bool(hivpp.vop_id)

    @staticmethod
    def _vop_result(hivpp):
        result = VopResult(
            vop_id=hivpp.vop_id, notice=hivpp.manual_authorization_notice
        )
        single = hivpp.vop_single_result
        if single is not None and getattr(single, "result", None):
            result.status = single.result
            result.transactions = [
                {
                    "end_to_end_id": None,
                    "status": single.result,
                    "name": single.close_match_name,
                }
            ]
        elif hivpp.payment_status_report:
            (
                result.status,
                result.transactions,
                result.explanations,
            ) = parse_payment_status_report(hivpp.payment_status_report)
        elif hivpp.vop_id:
            # A VOP id without result: the check is done, nothing to show
            result.status = VOP_MATCH
        return result

    def execute_transfer(self, command_seg, vop_id):
        """Send the order for the execution (after the verification).

        :return: a ``NeedTANResponse`` if the bank asks for the
            confirmation, otherwise the ``TransactionResponse``
        """
        dialog = self._get_dialog()
        tan_seg = self._get_tan_segment(command_seg, "4")
        segments = [HKVPA1(vop_id=vop_id)] if vop_id else []
        response = dialog.send(*segments, command_seg, tan_seg)
        codes = self._response_codes(response)
        if "0030" in codes or "3955" in codes:
            return NeedTANResponse(
                command_seg,
                response.find_segment_first("HITAN"),
                "_continue_sepa_transfer",
                self.is_challenge_structured(),
                "3955" in codes,
            )
        self._raise_on_error(response)
        return self._continue_sepa_transfer(command_seg, response)

    def _process_response(self, dialog, segment, response):
        """Show the message of the bank for a 9010 in an open dialog.

        python-fints raises "could not fetch BPD ... correct bank identifier"
        for every 9010, which only fits the dialog initialization. Once the
        dialog is open, a 9010 rejects the order, e.g. "Ungültiger Wert in
        Pain Nachricht.", and the user needs that message.
        """
        if response.code == "9010" and dialog.open:
            raise FinTSClientError(f"{response.code} {response.text}")
        return super()._process_response(dialog, segment, response)

    def send_tan(self, challenge, tan):
        """Same as in python-fints, but the answer to the status poll of a
        decoupled confirmation may come without HITAN.

        python-fints 4.2.4 raises "No TAN status received" then. The Volksbanks
        (Atruvia) answer the poll without HITAN: with 3956 while the
        confirmation is pending, and directly with the answer to the order
        once it is confirmed.
        """
        if not challenge.decoupled:
            return super().send_tan(challenge, tan)
        with self._get_dialog() as dialog:
            tan_seg = self._get_tan_segment(
                challenge.command_seg, "S", challenge.tan_request
            )
            response = dialog.send(tan_seg)
            if "3956" in self._response_codes(response):
                return NeedTANResponse(
                    challenge.command_seg,
                    challenge.tan_request,
                    challenge.resume_method,
                    challenge.tan_request_structured,
                    challenge.decoupled,
                )
            resume_func = getattr(self, challenge.resume_method)
            return resume_func(challenge.command_seg, response)


def segment_to_bytes(seg):
    return SegmentSequence([seg]).render_bytes()


def segment_from_bytes(data):
    return SegmentSequence(data).segments[0]
