# Copyright 2026 Agent ERP GmbH
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from base64 import b64decode, b64encode
from hashlib import sha256

from fints.client import NeedRetryResponse, NeedTANResponse
from fints.exceptions import (
    FinTSClientError,
    FinTSClientPINError,
    FinTSClientTemporaryAuthError,
    FinTSSCARequiredError,
)
from markupsafe import Markup, escape

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import consteq, hmac

from ..models.fints_payment_client import (
    VOP_MATCH,
    VopResult,
    segment_from_bytes,
    segment_to_bytes,
)


class AccountPaymentOrderFintsWizard(models.TransientModel):
    _name = "account.payment.order.fints.wizard"
    _description = "Send a payment order via FinTS"

    order_id = fields.Many2one(
        comodel_name="account.payment.order", required=True, ondelete="cascade"
    )
    provider_id = fields.Many2one(
        comodel_name="online.bank.statement.provider",
        required=True,
        ondelete="cascade",
    )
    step = fields.Selection(
        selection=[("vop", "Verification of Payee"), ("tan", "Confirmation")],
        required=True,
        readonly=True,
    )
    # State of the paused FinTS dialog, the order sent to the bank, the VOP
    # id and the TAN request. Restored with pickle by python-fints: only data
    # signed by the server may be used, a user can write the wizard.
    dialog_data = fields.Binary(attachment=False, required=True)
    command_data = fields.Binary(attachment=False, required=True)
    vop_id = fields.Binary(attachment=False)
    tan_data = fields.Binary(attachment=False)
    signature = fields.Char(readonly=True)
    decoupled = fields.Boolean(readonly=True)
    vop_result = fields.Html(readonly=True, sanitize=True)
    challenge = fields.Html(readonly=True, sanitize=True)
    tan = fields.Char(string="TAN")
    pending = fields.Boolean(
        readonly=True,
        help="The confirmation in the banking app is still pending.",
    )

    @api.model
    def _get_signature(self, vals):
        message = ":".join(
            [str(vals["order_id"]), str(vals["provider_id"]), vals["step"]]
            + [
                sha256(b64decode(vals.get(name) or b"")).hexdigest()
                for name in ("dialog_data", "command_data", "vop_id", "tan_data")
            ]
            + [str(bool(vals.get("decoupled")))]
        )
        return hmac(self.env(su=True), "account_payment_order_fints.wizard", message)

    def _check_signature(self):
        self.ensure_one()
        vals = {
            "order_id": self.order_id.id,
            "provider_id": self.provider_id.id,
            "step": self.step,
            "dialog_data": self.dialog_data,
            "command_data": self.command_data,
            "vop_id": self.vop_id,
            "tan_data": self.tan_data,
            "decoupled": self.decoupled,
        }
        if not consteq(self.signature or "", self._get_signature(vals)):
            raise UserError(
                self.env._(
                    "The data of the bank dialog is invalid, send the order again."
                )
            )

    @api.model
    def _fints_create(self, order, provider, command_seg, result, dialog_data):
        vals = {
            "order_id": order.id,
            "provider_id": provider.id,
            "dialog_data": b64encode(dialog_data),
            "command_data": b64encode(segment_to_bytes(command_seg)),
        }
        if isinstance(result, VopResult):
            vals.update(
                {
                    "step": "vop",
                    "vop_id": b64encode(result.vop_id) if result.vop_id else False,
                    "vop_result": self._vop_result_html(order, result),
                }
            )
        else:
            vals.update(
                {
                    "step": "tan",
                    "tan_data": b64encode(result.get_data()),
                    # The decoupled flag gets lost by NeedTANResponse.get_data()
                    "decoupled": result.decoupled,
                    "challenge": result.challenge_html,
                }
            )
        vals["signature"] = self._get_signature(vals)
        return self.create(vals)

    def _vop_label(self, status):
        """Translated label of a result of the verification of payee"""
        labels = {
            "RCVC": self.env._("Name matches"),
            "RVMC": self.env._("Name almost matches"),
            "RVNM": self.env._("Name does not match"),
            "RVNA": self.env._("Check not possible"),
            "PDNG": self.env._("Check pending"),
        }
        return labels.get(status, status or "")

    @api.model
    def _vop_result_html(self, order, result):
        """Table of the payees, with the result of the bank for each"""
        rows = []
        for tx in result.transactions:
            status = tx.get("status") or result.status
            rows.append(
                Markup(
                    "<tr><td>{}</td><td>{}</td><td><b>{}</b></td><td>{}</td></tr>"
                ).format(
                    tx.get("name") or "",
                    tx.get("iban") or "",
                    self._vop_label(status),
                    tx.get("info") or "",
                )
            )
        html = Markup(
            "<table class='table table-sm'><thead><tr><th>{}</th><th>{}</th>"
            "<th>{}</th><th>{}</th></tr></thead><tbody>{}</tbody></table>"
        ).format(
            self.env._("Payee"),
            self.env._("IBAN"),
            self.env._("Result"),
            self.env._("Bank"),
            Markup("").join(rows),
        )
        statuses = {tx.get("status") for tx in result.transactions} or {result.status}
        for status in sorted(statuses - {VOP_MATCH, None}):
            explanation = result.explanations.get(status)
            if explanation:
                html += Markup("<p><b>{}</b>: {}</p>").format(
                    self._vop_label(status), explanation
                )
        if result.notice:
            html += Markup("<p>{}</p>").format(escape(result.notice))
        return html

    def _action_open(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Send Payments via FinTS"),
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    def _resume(self, step_function):
        """Resume the paused dialog and run the next step in it"""
        self.ensure_one()
        self.order_id._fints_check_access()
        self._check_signature()
        order = self.order_id
        provider = self.provider_id.sudo()
        command_seg = segment_from_bytes(b64decode(self.command_data))
        client = provider._fints_get_client()
        try:
            with client.resume_dialog(b64decode(self.dialog_data)):
                response = order._fints_poll_confirmation(
                    client, step_function(client, command_seg)
                )
                dialog_data = None
                if isinstance(response, NeedTANResponse):
                    dialog_data = client.pause_dialog()
        except (FinTSClientPINError, FinTSClientTemporaryAuthError) as exc:
            provider._fints_login_rejected()
            return order._fints_failed(str(exc))
        except (FinTSClientError, FinTSSCARequiredError) as exc:
            provider._fints_store_client(client)
            return order._fints_failed(str(exc))
        provider._fints_store_client(client)
        action = order._fints_next_step(provider, command_seg, response, dialog_data)
        if (
            isinstance(response, NeedTANResponse)
            and self.step == "tan"
            and self.decoupled
            and response.decoupled
        ):
            # Still the same confirmation, which is not done yet
            self.browse(action["res_id"]).pending = True
        return action

    def action_execute(self):
        """Execute the order despite the result of the verification"""
        self.ensure_one()
        if self.step != "vop":
            raise UserError(self.env._("The order was already executed."))
        vop_id = b64decode(self.vop_id) if self.vop_id else None
        self.order_id.message_post(
            body=self.env._(
                "Executed despite the verification of payee by %s.",
                self.env.user.name,
            )
        )
        return self._resume(
            lambda client, command_seg: client.execute_transfer(command_seg, vop_id)
        )

    def action_confirm(self):
        """The order was confirmed in the banking app, or with the TAN"""
        self.ensure_one()
        if self.step != "tan":
            raise UserError(self.env._("Execute the order first."))
        challenge = NeedRetryResponse.from_data(b64decode(self.tan_data))
        challenge.decoupled = self.decoupled
        return self._resume(
            lambda client, command_seg: client.send_tan(challenge, self.tan or "")
        )

    def action_cancel(self):
        self.ensure_one()
        self.order_id.write({"fints_state": "none", "fints_message": False})
        self.order_id.message_post(
            body=self.env._("Sending via FinTS cancelled by %s.", self.env.user.name)
        )
        return {"type": "ir.actions.act_window_close"}
