# Copyright 2026 Agent ERP GmbH
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
import time
from decimal import Decimal

from fints.client import NeedTANResponse
from fints.exceptions import (
    FinTSClientError,
    FinTSClientPINError,
    FinTSClientTemporaryAuthError,
    FinTSSCARequiredError,
)
from lxml import etree

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .fints_payment_client import VopResult

# OCA pain versions the bank gets as SEPA descriptor
PAIN_URN = "urn:iso:std:iso:20022:tech:xsd:"
# Seconds a request waits for the confirmation in the banking app, polling
# every FINTS_CONFIRMATION_INTERVAL seconds. The bank cancels the
# confirmation if the dialog idles (Atruvia: 9941/3999 "Direktfreigabe
# abgebrochen" after less than 2 minutes), so it has to be polled right
# away. Below limit_time_real (120 s by default).
FINTS_CONFIRMATION_WAIT = 75
FINTS_CONFIRMATION_INTERVAL = 3
# Requested execution date of transfers which are not scheduled ("as soon as
# possible"), as required by Die Deutsche Kreditwirtschaft. Other dates are
# rejected for HKCCS/HKCCM (Atruvia: 9210 "Angabe eines Ausführungsdatums
# nicht zugelassen"), scheduled transfers would need HKCSE/HKCME.
FINTS_ASAP_DATE = "1999-01-01"


class AccountPaymentOrder(models.Model):
    _inherit = "account.payment.order"

    fints_provider_id = fields.Many2one(
        comodel_name="online.bank.statement.provider",
        compute="_compute_fints_provider_id",
        string="FinTS Provider",
    )
    fints_state = fields.Selection(
        selection=[
            ("none", "Not Sent"),
            ("confirmation", "Confirmation Pending"),
            ("done", "Sent to the Bank"),
            ("failed", "Failed"),
        ],
        string="FinTS",
        default="none",
        readonly=True,
        copy=False,
        tracking=True,
    )
    fints_message = fields.Text(readonly=True, copy=False)
    fints_payment_method_code = fields.Char(related="payment_method_id.code")

    @api.depends("journal_id", "company_id")
    def _compute_fints_provider_id(self):
        Provider = self.env["online.bank.statement.provider"]
        for order in self:
            order.fints_provider_id = Provider.search(
                [
                    ("service", "=", "fints"),
                    ("journal_id", "=", order.journal_id.id),
                    ("company_id", "=", order.company_id.id),
                ],
                limit=1,
            )

    def _fints_check_access(self):
        """Sending payments to the bank is for accounting managers only, the
        buttons are hidden, but the methods can be called via RPC"""
        if not self.env.user.has_group("account.group_account_manager"):
            raise AccessError(
                self.env._("Only accounting managers can send payments to the bank.")
            )

    def _fints_check(self):
        """Collect the reasons why the order cannot be sent via FinTS"""
        self.ensure_one()
        self._fints_check_access()
        errors = []
        if self.state != "generated":
            errors.append(self.env._("The payment file has to be generated first."))
        if self.payment_type != "outbound" or (
            self.payment_method_id.code != "sepa_credit_transfer"
        ):
            errors.append(
                self.env._("Only SEPA credit transfers can be sent via FinTS.")
            )
        provider = self.fints_provider_id
        if not provider:
            errors.append(
                self.env._(
                    "No FinTS provider is configured for the journal %s.",
                    self.journal_id.display_name,
                )
            )
        elif provider.fints_state != "connected":
            errors.append(
                self.env._(
                    "The FinTS provider %s is not connected to the bank.",
                    provider.name,
                )
            )
        elif not (provider.fints_pin_set and provider.username):
            # Payments are only sent with the stored login and PIN, the
            # confirmation in the banking app or the TAN is asked for anyway
            errors.append(
                self.env._(
                    "The login and the PIN of the FinTS provider %s are not "
                    "stored, an administrator has to set them.",
                    provider.name,
                )
            )
        if self.fints_state in ("confirmation", "done"):
            errors.append(self.env._("The order was already sent to the bank."))
        if any(payment.currency_id.name != "EUR" for payment in self.payment_ids):
            errors.append(self.env._("Only payments in EUR can be sent via FinTS."))
        if any(line.local_instrument == "INST" for line in self.payment_line_ids):
            # Instant transfers need their own orders (HKIPZ/HKIPM), the banks
            # reject them in a credit transfer (HKCCS/HKCCM)
            errors.append(self.env._("Instant transfers cannot be sent via FinTS yet."))
        return errors

    def _fints_payment_file(self):
        """Return the pain.001 of the order: the generated file, as attached
        when the file was generated, or a new one"""
        self.ensure_one()
        attachment = self.env["ir.attachment"].search(
            [
                ("res_model", "=", self._name),
                ("res_id", "=", self.id),
                ("mimetype", "in", ("application/xml", "text/xml")),
            ],
            order="id desc",
            limit=1,
        )
        if attachment:
            return base64.b64decode(attachment.datas)
        payment_file, __ = self.generate_payment_file()
        return payment_file

    @api.model
    def _fints_prepare_pain(self, pain):
        """Return the pain.001 with the requested execution dates set to
        "as soon as possible" (both <ReqdExctnDt>date</ReqdExctnDt> of
        pain.001.001.03 and <ReqdExctnDt><Dt>date</Dt></ReqdExctnDt> of
        pain.001.001.09)"""
        root = etree.fromstring(pain)
        ns = {"ns": root.nsmap[None]}
        for node in root.xpath("//ns:ReqdExctnDt", namespaces=ns):
            date_node = node.find("ns:Dt", namespaces=ns)
            (date_node if date_node is not None else node).text = FINTS_ASAP_DATE
        return etree.tostring(root, xml_declaration=True, encoding="UTF-8")

    @api.model
    def _fints_pain_summary(self, pain):
        """Return the number of transactions and the control sum of a pain"""
        root = etree.fromstring(pain)
        ns = {"ns": root.nsmap[None]}
        count = int(root.xpath("string(//ns:GrpHdr/ns:NbOfTxs)", namespaces=ns))
        control_sum = Decimal(
            root.xpath("string(//ns:GrpHdr/ns:CtrlSum)", namespaces=ns) or "0"
        )
        return count, control_sum

    def action_fints_send(self):
        """Send the payment file to the bank, check the payees first"""
        self.ensure_one()
        errors = self._fints_check()
        if errors:
            raise UserError("\n".join(errors))
        provider = self.fints_provider_id.sudo()
        pain = self._fints_prepare_pain(self._fints_payment_file())
        count, control_sum = self._fints_pain_summary(pain)
        client = provider._fints_get_client()
        try:
            with client:
                account = provider._fints_get_account(client.get_sepa_accounts())
                command_seg = client.transfer_segment(
                    account,
                    pain,
                    count > 1,
                    control_sum,
                    PAIN_URN + self.payment_method_id.pain_version,
                )
                result = client.check_transfer(command_seg)
                if isinstance(result, VopResult) and result.is_match:
                    # All payees match: execute right away, the bank asks for
                    # the confirmation in the banking app
                    result = client.execute_transfer(command_seg, result.vop_id)
                    result = self._fints_poll_confirmation(client, result)
                dialog_data = None
                if isinstance(result, VopResult | NeedTANResponse):
                    dialog_data = client.pause_dialog()
        except (FinTSClientPINError, FinTSClientTemporaryAuthError) as exc:
            # Do not try the rejected PIN again, e.g. in the scheduled pull of
            # the statements, which could lock the online access
            provider._fints_login_rejected()
            return self._fints_failed(str(exc))
        except (FinTSClientError, FinTSSCARequiredError) as exc:
            provider._fints_store_client(client)
            return self._fints_failed(str(exc))
        provider._fints_store_client(client)
        return self._fints_next_step(provider, command_seg, result, dialog_data)

    @api.model
    def _fints_poll_confirmation(self, client, response):
        """Poll the decoupled confirmation within the standing dialog, until
        the bank answers or FINTS_CONFIRMATION_WAIT is over"""
        polls = FINTS_CONFIRMATION_WAIT // FINTS_CONFIRMATION_INTERVAL
        while (
            isinstance(response, NeedTANResponse) and response.decoupled and polls > 0
        ):
            time.sleep(FINTS_CONFIRMATION_INTERVAL)
            response = client.send_tan(response, "")
            polls -= 1
        return response

    def _fints_next_step(self, provider, command_seg, result, dialog_data):
        """Ask the user for the next step, or finish the order"""
        self.ensure_one()
        if isinstance(result, VopResult | NeedTANResponse):
            Wizard = self.env["account.payment.order.fints.wizard"]
            wizard = Wizard._fints_create(
                self, provider, command_seg, result, dialog_data
            )
            if isinstance(result, NeedTANResponse):
                self.fints_state = "confirmation"
            return wizard._action_open()
        return self._fints_finish(result)

    def _fints_finish(self, response):
        """Evaluate the answer of the bank to the executed order"""
        self.ensure_one()
        texts = [
            f"{resp.code} {resp.text}" for resp in getattr(response, "responses", [])
        ]
        codes = {resp.code for resp in getattr(response, "responses", [])}
        # 0020: order executed, 0900: confirmation accepted
        failed = any(code.startswith("9") for code in codes) or not (
            codes & {"0020", "0900"}
        )
        if failed:
            return self._fints_failed(
                "\n".join(texts) or self.env._("No answer of the bank.")
            )
        self.write({"fints_state": "done", "fints_message": "\n".join(texts)})
        self.message_post(
            body=self.env._("Sent to the bank via FinTS: %s", ", ".join(texts)),
        )
        self.generated2uploaded()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": self.env._("The payments were sent to the bank."),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

    def _fints_failed(self, message):
        """Keep the failure on the order (no exception, which would roll it
        back) and tell the user"""
        self.ensure_one()
        self.write({"fints_state": "failed", "fints_message": message})
        self.message_post(body=self.env._("Sending via FinTS failed: %s", message))
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "danger",
                "sticky": True,
                "message": self.env._("Sending via FinTS failed: %s", message),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

    def action_fints_reset(self):
        """Allow to send the order again, e.g. after closing the confirmation
        without confirming. Check in the online banking first that the
        payments were not executed."""
        self._fints_check_access()
        self.filtered(lambda o: o.fints_state in ("confirmation", "failed")).write(
            {"fints_state": "none", "fints_message": False}
        )
        return True
