# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import logging
import os
import re
from datetime import datetime, time, timedelta
from decimal import Decimal
from time import monotonic, sleep

import requests
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from fints.client import NeedTANResponse
from fints.exceptions import (
    FinTSClientError,
    FinTSClientPINError,
    FinTSClientTemporaryAuthError,
    FinTSDialogAbortedError,
    FinTSError,
    FinTSSCARequiredError,
)
from lxml import etree
from stdnum import iban

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.osv import expression
from odoo.tools import config

from ..exceptions import FinTSAccessError, FinTSTanRequest
from .fints_client import FinTS3PinTanClient

_logger = logging.getLogger(__name__)

# System parameter of the FinTS product registration number
PRODUCT_REGISTRATION_KEY = "account_statement_import_online_fints.product_registration"
# Key of the transactions fetched during a pull in the cache of the cursor
PULL_CACHE_KEY = "account_statement_import_online_fints.pull"
# Key of the transactions fetched before a pull, e.g. after a TAN, by provider
PREFETCHED_CACHE_KEY = "account_statement_import_online_fints.prefetched"


class OnlineBankStatementProvider(models.Model):
    _inherit = "online.bank.statement.provider"

    # The PIN gives access to the bank account. Only administrators set it, it
    # is stored encrypted and can not be read again. Not the password of the
    # base module, which the other services read without sudo.
    fints_pin = fields.Char(
        string="PIN",
        compute="_compute_fints_pin",
        inverse="_inverse_fints_pin",
        groups="base.group_system",
        help="Stored encrypted, it can not be read again. Leave it empty to "
        "enter it on each manual pull, the statements are then not pulled "
        "automatically.",
    )
    fints_pin_encrypted = fields.Char(copy=False, groups="base.group_system")
    fints_pin_set = fields.Boolean(
        string="PIN Stored", compute="_compute_fints_pin_set"
    )
    fints_blz = fields.Char(
        string="Bank Code (BLZ)",
        compute="_compute_fints_blz",
        store=True,
        readonly=False,
        help="Taken from the IBAN of the journal, change it if the bank code "
        "differs, e.g. after a merger of the bank.",
    )
    fints_customer_id = fields.Char(
        string="Customer ID",
        help="Only needed if your bank uses a customer ID that differs "
        "from the login name.",
    )
    fints_tan_mechanism = fields.Char(
        string="TAN Method",
        help="Code of the TAN method (security function) to use, see the "
        "available TAN methods. Leave empty to select one automatically.",
    )
    fints_tan_mechanisms = fields.Text(
        string="Available TAN Methods",
        readonly=True,
        copy=False,
    )
    fints_tan_medium = fields.Char(
        string="TAN Medium",
        help="Name of the TAN medium (e.g. the device of the banking app), "
        "only needed if your bank asks for one.",
    )
    fints_confirmation_timeout = fields.Integer(
        string="Wait for App Confirmation (Minutes)",
        help="For banks asking to confirm each access in the banking app: "
        "time a pull waits for the confirmation. 0 means a pull fails "
        "and the provider has to be connected again.",
    )
    fints_max_command_versions = fields.Char(
        string="Maximum Command Versions",
        help="For banks announcing a version of a command which they reject: "
        "the highest version to use, e.g. HKKAZ:6. Several "
        "commands are separated by commas. Set automatically for fetching "
        "the transactions, if the bank rejects a version with the error 9010.",
    )
    fints_state = fields.Selection(
        selection=[
            ("disconnected", "Not Connected"),
            ("tan_required", "Confirmation Required"),
            ("connected", "Connected"),
        ],
        string="FinTS Connection",
        default="disconnected",
        readonly=True,
        copy=False,
    )
    # Opaque state of the FinTS client (system id, bank and user parameter
    # data, the latter including the account numbers and names). The strong
    # customer authentication is bound to the system id, so it has to be kept
    # between the pulls. Stored encrypted like the PIN, with which it gives
    # access to the transactions without a new confirmation. Only for
    # administrators, accessed with sudo.
    fints_client_data = fields.Char(copy=False, groups="base.group_system")
    # Types of the commands the bank only accepts with a TAN segment, whatever
    # its parameters announce, comma separated
    fints_tan_segment_types = fields.Char(readonly=True, copy=False)

    def _compute_fints_pin(self):
        # Write only
        self.fints_pin = False

    def _inverse_fints_pin(self):
        for provider in self:
            if provider.fints_pin:
                provider.sudo().fints_pin_encrypted = self._fints_encrypt(
                    provider.fints_pin.encode()
                )

    @api.depends("fints_pin_encrypted")
    def _compute_fints_pin_set(self):
        for provider in self:
            provider.fints_pin_set = bool(provider.sudo().fints_pin_encrypted)

    @api.model
    def _fints_fernet(self):
        """Return the cipher of the secrets: the first key of the option
        fints_encryption_key of the server configuration, or else of the
        environment variable FINTS_ENCRYPTION_KEY, encrypts, all of them
        decrypt, to replace a key"""
        keys = config.get("fints_encryption_key") or os.environ.get(
            "FINTS_ENCRYPTION_KEY"
        )
        keys = [key.strip() for key in (keys or "").split(",") if key.strip()]
        if not keys:
            raise UserError(
                self.env._(
                    "FinTS stores the PIN and the connection encrypted: set the "
                    "option fints_encryption_key in the configuration file of the "
                    "Odoo server or the environment variable FINTS_ENCRYPTION_KEY "
                    "first, see the configuration of the module."
                )
            )
        try:
            return MultiFernet([Fernet(key) for key in keys])
        except ValueError as error:
            raise UserError(
                self.env._(
                    "The option fints_encryption_key of the server configuration "
                    "is invalid: %s",
                    error,
                )
            ) from error

    @api.model
    def _fints_encrypt(self, data):
        return self._fints_fernet().encrypt(data).decode()

    @api.model
    def _fints_decrypt(self, token):
        """Return the decrypted data, or None if the token was encrypted with
        another key"""
        try:
            return self._fints_fernet().decrypt(token.encode())
        except InvalidToken:
            return None

    def _fints_get_login(self):
        """Return the login entered by the user, or else the stored one"""
        self.ensure_one()
        login = self.env.context.get("fints_login") or self.username
        if not login:
            raise UserError(
                self.env._(
                    "Enter the login of provider %s, it is not stored.", self.name
                )
            )
        return login

    def _fints_get_pin(self):
        """Return the PIN entered by the user, or else the stored one"""
        self.ensure_one()
        if self.env.context.get("fints_pin"):
            return self.env.context["fints_pin"]
        token = self.sudo().fints_pin_encrypted
        if not token:
            raise UserError(
                self.env._("Enter the PIN of provider %s, it is not stored.", self.name)
            )
        pin = self._fints_decrypt(token)
        if pin is None:
            self.action_fints_disconnect()
            self.message_post(
                body=self.env._(
                    "The PIN can not be decrypted with the key of the server "
                    "configuration, an administrator has to set it again."
                ),
                subtype_xmlid="mail.mt_comment",
            )
            raise FinTSAccessError(
                self.env._(
                    "The PIN of provider %s can not be decrypted, set it again.",
                    self.name,
                )
            )
        return pin.decode()

    def action_fints_remove_pin(self):
        if not self.env.is_system():
            raise AccessError(self.env._("Only administrators can remove the PIN."))
        self.sudo().fints_pin_encrypted = False

    @api.depends("account_number")
    def _compute_fints_blz(self):
        """Fill in the bank code from the IBAN, but never change one already
        set: a change goes through write(), which removes the PIN when others
        than administrators change it, and the bank code may have been
        corrected by hand, e.g. after a merger of the bank"""
        for provider in self:
            number = iban.compact(provider.account_number or "")
            if (
                not provider.fints_blz
                and number.startswith("DE")
                and iban.is_valid(number)
            ):
                provider.fints_blz = number[4:12]
            else:
                provider.fints_blz = provider.fints_blz

    @api.constrains("fints_max_command_versions")
    def _check_fints_max_command_versions(self):
        for provider in self:
            if not re.fullmatch(
                r"\s*([A-Z]{5,6}:\d+\s*(,\s*|$))*",
                provider.fints_max_command_versions or "",
            ):
                raise ValidationError(
                    self.env._(
                        "The maximum command versions of provider %s must be "
                        "given as command and version, e.g. HKKAZ:6, separated "
                        "by commas.",
                        provider.name,
                    )
                )

    def _fints_get_max_command_versions(self):
        """Return the highest version to use per command, e.g. {"HKKAZ": 6}"""
        self.ensure_one()
        versions = {}
        for part in (self.fints_max_command_versions or "").split(","):
            if part.strip():
                command, version = part.strip().split(":")
                versions[command] = int(version)
        return versions

    @api.constrains("service", "fints_blz")
    def _check_fints_blz(self):
        for provider in self:
            if (
                provider.service == "fints"
                and provider.fints_blz
                and not re.fullmatch(r"\d{8}", provider.fints_blz)
            ):
                raise ValidationError(
                    self.env._(
                        "The bank code (BLZ) of provider %s must have 8 digits, "
                        "it is not the BIC.",
                        provider.name,
                    )
                )

    @api.model
    def _fints_connection_fields(self):
        """Fields defining the server and the login the PIN is sent to"""
        return ["api_base", "fints_blz", "username", "fints_customer_id"]

    def write(self, vals):
        # Others than administrators can change the connection, but must not
        # be able to send the PIN to a server of their own: neither the stored
        # one, nor the one the next user enters for a pull
        changed = self.browse()
        fnames = set(vals) & set(self._fints_connection_fields())
        if fnames and not self.env.is_system():
            changed = self.filtered(
                lambda provider: (
                    provider.service == "fints" or provider.sudo().fints_pin_encrypted
                )
                and any((provider[f] or False) != (vals[f] or False) for f in fnames)
            )
        res = super().write(vals)
        if changed:
            changed.sudo()._fints_connection_changed()
        return res

    def _fints_connection_changed(self):
        """Remove the stored PIN and disconnect: the followers see who changed
        the connection before a PIN is set or entered again"""
        with_pin = self.filtered("fints_pin_encrypted")
        with_pin.write({"fints_pin_encrypted": False})
        self.action_fints_disconnect()
        for provider in self:
            if provider in with_pin:
                body = self.env._(
                    "The connection to the bank was changed, an administrator "
                    "has to set the PIN again."
                )
            else:
                body = self.env._(
                    "The connection to the bank was changed, the provider has "
                    "to be connected again."
                )
            provider.message_post(body=body, subtype_xmlid="mail.mt_comment")

    @api.model
    def _get_available_services(self):
        return super()._get_available_services() + [("fints", "FinTS")]

    @api.model
    def _scheduled_pull(self):
        return super(
            OnlineBankStatementProvider,
            self.with_context(fints_scheduled_pull=True),
        )._scheduled_pull()

    @api.model
    def _search(self, domain, *args, **kwargs):
        if self.env.context.get("fints_scheduled_pull"):
            # Without a stored PIN and login, the statements are only pulled
            # manually, and a provider that is not connected waits for
            # 'Connect': the scheduled pull does not even find the provider
            domain = expression.AND(
                [
                    domain,
                    [
                        "|",
                        ("service", "!=", "fints"),
                        "&",
                        "&",
                        ("fints_state", "=", "connected"),
                        ("fints_pin_encrypted", "!=", False),
                        ("username", "!=", False),
                    ],
                ]
            )
        return super()._search(domain, *args, **kwargs)

    def _pull(self, date_since, date_until):
        """FinTS only knows dates: the transactions of all the statement periods
        of a pull are fetched at once, with one login (and confirmation)
        instead of one per period"""
        cache = self.env.cr.cache
        previous = cache.get(PULL_CACHE_KEY)
        cache[PULL_CACHE_KEY] = {
            "until": date_until,
            "data": cache.pop(PREFETCHED_CACHE_KEY, None) or {},
        }
        try:
            return super()._pull(date_since, date_until)
        finally:
            cache[PULL_CACHE_KEY] = previous

    def _obtain_statement_data(self, date_since, date_until):
        self.ensure_one()
        if self.service != "fints":
            return super()._obtain_statement_data(date_since, date_until)
        return self._fints_obtain_statement_data(date_since, date_until)

    def _fints_obtain_statement_data(self, date_since, date_until):
        """Return the transactions of the pull, fetched on its first statement
        period until its end. The base module takes each period's lines and
        corrects its balances for the lines out of the period."""
        self.ensure_one()
        pull = self.env.cr.cache.get(PULL_CACHE_KEY)
        if not pull:
            return self._fints_fetch_statement_data(date_since, date_until)
        if self.id not in pull["data"]:
            pull["data"][self.id] = self._fints_fetch_statement_data(
                date_since, max(date_until, pull["until"])
            )
        if self.env.context.get("account_statement_online_import_debug"):
            # Show the transactions once, in the first period. Not derived from
            # the data being there: after a TAN, the fetched data is handed
            # over before the first period.
            shown = pull.setdefault("debug_shown", set())
            if self.id in shown:
                return [], {}
            shown.add(self.id)
        lines, balances = pull["data"][self.id]
        # The base module changes the values
        return [dict(line) for line in lines], dict(balances)

    def _fints_get_client_class(self):
        """Hook for extension: return the python-fints client class, e.g. one
        with corrections for a specific bank"""
        self.ensure_one()
        return FinTS3PinTanClient

    def _fints_get_client(self):
        self.ensure_one()
        product_registration = (
            self.env["ir.config_parameter"].sudo().get_param(PRODUCT_REGISTRATION_KEY)
        )
        if not product_registration:
            raise UserError(
                self.env._(
                    "Set the FinTS product registration number in the settings "
                    "of the accounting first."
                )
            )
        pin = self._fints_get_pin()
        client_data = None
        if self.sudo().fints_client_data:
            client_data = self._fints_decrypt(self.sudo().fints_client_data)
            if client_data is None:
                # Encrypted with another key: start over, the bank asks for a
                # confirmation again
                _logger.warning(
                    "FinTS provider %s: the client data can not be decrypted",
                    self.name,
                )
        client = self._fints_get_client_class()(
            self.fints_blz,
            self._fints_get_login(),
            pin,
            self.api_base,
            customer_id=self.fints_customer_id or None,
            product_id=product_registration,
            from_data=client_data,
            max_command_versions=self._fints_get_max_command_versions(),
        )
        if self.fints_tan_medium:
            client.selected_tan_medium = self.fints_tan_medium
        if self.fints_tan_segment_types:
            client.tan_segment_types = frozenset(
                self.fints_tan_segment_types.split(",")
            )
        return client

    def _fints_store_client(self, client, state=None):
        self.ensure_one()
        vals = {
            "fints_tan_segment_types": ",".join(sorted(client.tan_segment_types))
            or False,
        }
        if state:
            vals["fints_state"] = state
        self.write(vals)
        self.sudo().fints_client_data = self._fints_encrypt(
            client.deconstruct(including_private=True)
        )

    def _fints_select_tan_mechanism(self, client):
        """Fetch the TAN methods of the bank and select the configured one"""
        self.ensure_one()
        client.fetch_tan_mechanisms()
        mechanisms = client.get_tan_mechanisms()
        self.fints_tan_mechanisms = "\n".join(
            f"{code}: {mechanism.name}" for code, mechanism in mechanisms.items()
        )
        if self.fints_tan_mechanism:
            if self.fints_tan_mechanism not in mechanisms:
                raise UserError(
                    self.env._(
                        "The bank does not offer the TAN method %s.",
                        self.fints_tan_mechanism,
                    )
                )
            client.set_tan_mechanism(self.fints_tan_mechanism)
        elif mechanisms and client.get_current_tan_mechanism() not in mechanisms:
            # python-fints keeps the one step method (999) if the bank allows
            # it for the user, use the first TAN method instead
            client.set_tan_mechanism(next(iter(mechanisms)))
        if (
            not self.fints_tan_medium
            and client.get_current_tan_mechanism() in mechanisms
            and client.is_tan_media_required()
        ):
            __, media = client.get_tan_media()
            if media:
                self.fints_tan_medium = media[0].tan_medium_name
                client.selected_tan_medium = self.fints_tan_medium

    def _fints_get_account(self, accounts):
        self.ensure_one()
        for account in accounts:
            if (
                self.journal_id._sanitize_bank_account_number(account.iban)
                == self.account_number
            ):
                return account
        raise UserError(
            self.env._(
                "The bank account %(account)s is not available with the FinTS "
                "login of provider %(provider)s.",
                account=self.account_number,
                provider=self.name,
            )
        )

    def _fints_continue_connect(self, client, response=None):
        """Continue the connection within the standing dialog of the client.

        :param response: the response to the last command, None or the
            response to the dialog initialization when nothing was sent yet
        :return: a NeedTANResponse if the bank asks for a confirmation
        """
        self.ensure_one()
        if not isinstance(response, list):
            response = client.get_sepa_accounts()
            if isinstance(response, NeedTANResponse):
                return response
        account = self._fints_get_account(response)
        # Some banks only ask for the confirmation when fetching the
        # transactions, ask for it now instead of failing the next pull
        today = self._utc_to_provider_tz(fields.Datetime.now()).date()
        response = self._fints_get_transactions(client, account, today, today)
        if isinstance(response, NeedTANResponse):
            # The confirmed check is not continued, the connection starts over
            response.resume_method = "_continue_check_transactions_access"
            return response
        return None

    def _fints_get_transactions(self, client, account, start_date, end_date):
        self.ensure_one()
        if not self._fints_supports_mt940(client):
            return client.get_transactions_xml(account, start_date, end_date)
        # Some banks announce a version of the command but reject it with
        # "9010 Verarbeitung nicht möglich": each lower version the bank
        # announces is tried once, the one it accepts is kept
        versions = self._fints_command_versions(client, "HKKAZ")
        for lower_version in [*versions[1:], None]:
            try:
                response = client.get_transactions(account, start_date, end_date)
                break
            except FinTSClientError as error:
                if lower_version is None or not self._fints_version_rejected(error):
                    raise
                _logger.info(
                    "FinTS provider %s: the bank rejected HKKAZ, trying version %s",
                    self.name,
                    lower_version,
                )
                client.max_command_versions["HKKAZ"] = lower_version
                # Learned from the rejected version, e.g. by its 9075
                client.tan_segment_types = client.tan_segment_types - {"HKKAZ"}
        self._fints_store_max_command_versions(client)
        return response

    @api.model
    def _fints_command_versions(self, client, command):
        """Return the versions of the command the bank announces, up to the
        limit of the client, highest first"""
        parameter = "HI" + command[2:] + "S"
        limit = client.max_command_versions.get(command)
        return sorted(
            {
                segment.header.version
                for segment in client.bpd.find_segments(parameter)
                if limit is None or segment.header.version <= limit
            },
            reverse=True,
        )

    @api.model
    def _fints_version_rejected(self, error):
        """Whether the error of the bank may reject the version of a command"""
        return not isinstance(
            error,
            FinTSClientPINError
            | FinTSClientTemporaryAuthError
            | FinTSDialogAbortedError,
        ) and bool(re.search(r"\b9010\b", str(error)))

    def _fints_store_max_command_versions(self, client):
        """Keep the versions the client was limited to, for the next ones"""
        self.ensure_one()
        versions = ", ".join(
            f"{command}:{version}"
            for command, version in sorted(client.max_command_versions.items())
        )
        if versions != ", ".join(
            f"{command}:{version}"
            for command, version in sorted(
                self._fints_get_max_command_versions().items()
            )
        ):
            self.fints_max_command_versions = versions

    def action_fints_connect(self):
        """Connect to the bank, confirming the access with a TAN if needed"""
        self.ensure_one()
        if not self.account_number:
            # Checked before the login, which would only fail after it
            raise UserError(
                self.env._(
                    "Set the bank account of journal %s first: FinTS connects "
                    "to the bank for this account.",
                    self.journal_id.display_name,
                )
            )
        if not (self.env.context.get("fints_pin") or self.fints_pin_set) or not (
            self.env.context.get("fints_login") or self.username
        ):
            return self._fints_ask_pin()
        client = self._fints_get_client()
        try:
            self._fints_select_tan_mechanism(client)
            self.message_subscribe(partner_ids=self.env.user.partner_id.ids)
            with client:
                response = client.init_tan_response or self._fints_continue_connect(
                    client
                )
                if response:
                    dialog_data = client.pause_dialog()
        except (FinTSError, ValueError, requests.RequestException) as error:
            # python-fints hides the error of the bank in some cases, e.g.
            # "Could not find system_id" for a wrong bank code
            _logger.warning(
                "FinTS provider %s failed to connect", self.name, exc_info=True
            )
            raise UserError(
                self.env._(
                    "Provider %(name)s failed to connect to the bank: %(error)s\n\n"
                    "Check:\n"
                    "- the bank code: the 8 digits of the BLZ, not the BIC\n"
                    "- the FinTS server URL of the bank\n"
                    "- the login: some banks do not accept an alias via FinTS, "
                    "e.g. use the VR-NetKey\n"
                    "- the PIN\n"
                    "- the FinTS product registration number in the settings: "
                    "a new one may not be activated yet",
                    name=self.name,
                    error=error,
                )
            ) from error
        if response:
            return self._fints_request_tan(client, response, dialog_data)
        return self._fints_connected(client)

    def _fints_ask_pin(self):
        """Ask for the PIN, which is not stored"""
        self.ensure_one()
        wizard = self.env["online.bank.statement.fints.pin"].create(
            {"provider_id": self.id}
        )
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Connect to the Bank"),
            "res_model": wizard._name,
            "res_id": wizard.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_fints_disconnect(self):
        """Forget the FinTS client state, e.g. to change the login"""
        self.write(
            {
                "fints_state": "disconnected",
                "fints_tan_mechanisms": False,
                "fints_tan_segment_types": False,
            }
        )
        self.sudo().fints_client_data = False

    def _fints_request_tan(self, client, response, dialog_data):
        """Pause the connection and ask the user for the confirmation"""
        self.ensure_one()
        self._fints_store_client(client, "tan_required")
        Wizard = self.env["online.bank.statement.fints.tan"]
        wizard = Wizard.create(
            {
                "provider_id": self.id,
                **Wizard._fints_tan_request_values(self, response, dialog_data),
            }
        )
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Confirm Bank Access"),
            "res_model": wizard._name,
            "res_id": wizard.id,
            "view_mode": "form",
            "target": "new",
            "context": Wizard._fints_login_context(),
        }

    def _fints_connected(self, client):
        self.ensure_one()
        self._fints_store_client(client, "connected")
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": self.env._("Connected to the bank."),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

    def _fints_user_error(self, error):
        """Return the error of python-fints, e.g. an unreachable server or an
        order rejected by the bank, as an error to show to the user"""
        self.ensure_one()
        return UserError(
            self.env._(
                "Provider %(name)s failed to access the bank: %(error)s",
                name=self.name,
                error=error,
            )
        )

    def _fints_tan_required(self):
        """Inform the followers, once, that the access needs a confirmation"""
        self.ensure_one()
        if self.fints_state != "tan_required":
            self.fints_state = "tan_required"
            self.message_post(
                body=self.env._(
                    "The bank asks to confirm the access again. Click on "
                    "'Connect' to confirm it, until then no statements are "
                    "pulled."
                ),
                subtype_xmlid="mail.mt_comment",
            )

    def _fints_login_rejected(self):
        """Stop the pulls after the bank rejected the PIN or locked the
        access, trying again would lock it (for longer)"""
        self.ensure_one()
        self.fints_state = "disconnected"
        self.message_post(
            body=self.env._(
                "The bank rejected the login, e.g. because the PIN was changed, "
                "or locked the access. No statements are pulled until the PIN "
                "is corrected and the provider connected again, as further "
                "tries could lock the online access."
            ),
            subtype_xmlid="mail.mt_comment",
        )

    def _fints_fetch_statement_data(self, date_since, date_until):
        """Translate the transactions booked from date_since until date_until
        (exclusive) into statement line values"""
        self.ensure_one()
        # FinTS only knows the dates of the bank and rejects end dates in the
        # future
        start_date = self._utc_to_provider_tz(date_since).date()
        end_date = min(
            self._utc_to_provider_tz(date_until - timedelta(seconds=1)).date(),
            self._utc_to_provider_tz(fields.Datetime.now()).date(),
        )
        if start_date > end_date:
            return [], {}
        # A manual pull asks for the confirmation itself
        states = ["connected"]
        if self.env.context.get("fints_interactive"):
            states.append("tan_required")
        if self.fints_state not in states:
            raise UserError(
                self.env._(
                    "Provider %s is not connected to the bank, click on 'Connect'.",
                    self.name,
                )
            )
        return self._fints_run_fetch(self._fints_get_client(), start_date, end_date)

    def _fints_run_fetch(
        self, client, start_date, end_date, paused=None, stage=None, tan=None
    ):
        """Fetch the transactions from start_date until end_date (inclusive),
        or resume a fetch paused for a TAN.

        :param paused: the paused dialog and the TAN request to resume
        :param stage: the step of the fetch the dialog was paused at
        :raise FinTSTanRequest: in a manual pull, if the bank asks for a TAN
        """
        self.ensure_one()
        dialog_data = None
        try:
            if paused:
                context = client.resume_dialog(paused[0])
            else:
                context = client
            with context:
                if paused:
                    response = client.send_tan(paused[1], tan or "")
                else:
                    stage = "init"
                    response = client.init_tan_response
                    if response:
                        response = self._fints_wait_confirmation(client, response)
                stage, response = self._fints_fetch_steps(
                    client, stage, response, start_date, end_date
                )
                if self._fints_ask_tan(response):
                    dialog_data = client.pause_dialog()
        except (FinTSClientPINError, FinTSClientTemporaryAuthError) as error:
            # A PIN or login entered by the user is not tried again
            # automatically
            ctx = self.env.context
            if not (ctx.get("fints_pin") or ctx.get("fints_login")):
                self._fints_login_rejected()
            raise FinTSAccessError(
                self.env._(
                    "The bank rejected the login of provider %(name)s: %(error)s",
                    name=self.name,
                    error=error,
                )
            ) from error
        except FinTSDialogAbortedError as error:
            # E.g. a wrong TAN: the bank ended the dialog, the pull starts over
            raise FinTSAccessError(
                self.env._(
                    "The bank rejected the TAN for provider %(name)s, pull "
                    "again: %(error)s",
                    name=self.name,
                    error=error,
                )
            ) from error
        except FinTSSCARequiredError:
            # Some banks ask for the confirmation of the access by rejecting
            # a command instead of asking for a TAN
            response = None
            sca_required = True
        else:
            sca_required = False
        self._fints_store_client(client)
        if dialog_data:
            raise FinTSTanRequest(response, dialog_data, stage, start_date, end_date)
        if sca_required:
            self._fints_tan_required()
            raise FinTSAccessError(
                self.env._(
                    "The bank asks to confirm the access of provider %s again.",
                    self.name,
                )
            )
        if isinstance(response, NeedTANResponse):
            if response.decoupled and self.fints_confirmation_timeout:
                # Missed the confirmation of this pull, the next one asks again
                raise FinTSAccessError(
                    self.env._(
                        "The access of provider %s was not confirmed in the "
                        "banking app in time.",
                        self.name,
                    )
                )
            self._fints_tan_required()
            raise FinTSAccessError(
                self.env._(
                    "The bank asks to confirm the access of provider %s again.",
                    self.name,
                )
            )
        if self.fints_state == "tan_required":
            self.fints_state = "connected"
        if self._fints_supports_mt940(client):
            lines = [self._fints_prepare_mt940_line(t.data) for t in response]
            balance_end = self._fints_mt940_balance_end(response)
        else:
            booked_streams, __ = response
            lines = self._fints_parse_camt(booked_streams)
            balance_end = self._fints_camt_balance_end(booked_streams)
        return lines, self._fints_statement_balances(lines, balance_end)

    def _fints_fetch_steps(self, client, stage, response, start_date, end_date):
        """Continue the fetch from the given step, until the transactions are
        fetched or the bank asks for a TAN.

        :param stage: "init" after the dialog initialization, "accounts" after
            fetching the accounts, "transactions" after fetching the
            transactions
        :param response: the response to the command of the step
        :return: the step and the response the fetch stopped at
        """
        if stage == "init":
            if isinstance(response, NeedTANResponse):
                return stage, response
            stage = "accounts"
            response = self._fints_wait_confirmation(client, client.get_sepa_accounts())
        if stage == "accounts":
            if isinstance(response, NeedTANResponse):
                return stage, response
            account = self._fints_get_account(response)
            stage = "transactions"
            response = self._fints_wait_confirmation(
                client,
                self._fints_get_transactions(client, account, start_date, end_date),
            )
        return stage, response

    def _fints_ask_tan(self, response):
        """Whether to pause the dialog for the user to confirm it: only in a
        manual pull, which did not wait for the confirmation in the app"""
        return (
            isinstance(response, NeedTANResponse)
            and self.env.context.get("fints_interactive")
            and not (response.decoupled and self.fints_confirmation_timeout)
        )

    @api.model
    def _fints_statement_balances(self, lines, balance_end):
        """Return the balances of the statement period from the closing
        balance reported by the bank. The opening balance is computed from the
        lines: the bank reports one per statement (day), only the one of the
        first statement fits the period.
        """
        if balance_end is None:
            return {}
        balance_end = Decimal(str(balance_end))
        return {
            "balance_start": balance_end
            - sum(Decimal(str(line["amount"])) for line in lines),
            "balance_end_real": balance_end,
        }

    def _fints_wait_confirmation(self, client, response):
        """Wait for the confirmation of a decoupled TAN request in the banking
        app, if configured, polling the bank as allowed by its parameters"""
        self.ensure_one()
        if (
            not isinstance(response, NeedTANResponse)
            or not response.decoupled
            or not self.fints_confirmation_timeout
        ):
            return response
        mechanism = client.get_tan_mechanisms()[client.get_current_tan_mechanism()]
        wait = getattr(mechanism, "wait_before_first_poll", None) or 5
        wait_next = getattr(mechanism, "wait_before_next_poll", None) or 2
        max_polls = getattr(mechanism, "decoupled_max_poll_number", None)
        deadline = monotonic() + self.fints_confirmation_timeout * 60
        polls = 0
        while isinstance(response, NeedTANResponse) and monotonic() + wait < deadline:
            if max_polls and polls >= max_polls:
                break
            sleep(wait)
            response = client.send_tan(response, "")
            polls += 1
            wait = wait_next
        return response

    @api.model
    def _fints_supports_mt940(self, client):
        return bool(client.bpd.find_segment_first("HIKAZS"))

    def _fints_prepare_mt940_line(self, data):
        """Translate a MT940 transaction into statement line values"""
        self.ensure_one()
        # Some banks pad the fields with spaces
        data = {
            key: value.strip() if isinstance(value, str) else value
            for key, value in data.items()
        }
        date = data.get("guessed_entry_date") or data.get("entry_date") or data["date"]
        purpose = " ".join(
            filter(None, [data.get("purpose"), data.get("additional_purpose")])
        )
        end_to_end_reference = self._fints_reference(data.get("end_to_end_reference"))
        ref = end_to_end_reference or self._fints_reference(
            data.get("customer_reference")
        )
        narration = {
            self.env._("Posting Text"): data.get("posting_text"),
            self.env._("Purpose"): purpose,
            self.env._("End to End Reference"): end_to_end_reference,
            self.env._("Creditor ID"): data.get("applicant_creditor_id"),
            self.env._("Mandate Reference"): data.get("additional_position_reference"),
            self.env._("Bank Reference"): data.get("bank_reference"),
        }
        partner_name = data.get("applicant_name")
        account_number = data.get("applicant_iban")
        if not account_number and partner_name:
            account_number, partner_name = self._fints_split_iban(partner_name)
        return {
            "date": self._fints_line_date(date),
            "amount": float(data["amount"].amount),
            "payment_ref": purpose or data.get("posting_text") or "/",
            "ref": ref or False,
            "partner_name": partner_name or False,
            "account_number": account_number or False,
            "transaction_type": data.get("transaction_code") or False,
            "narration": "\n".join(
                f"{key}: {value}" for key, value in narration.items() if value
            ),
        }

    def _fints_line_date(self, date):
        """Return the date of the bank as the start of that day in the
        timezone of the provider, in UTC: the statement periods are days of
        that timezone, and the base module takes a plain date for midnight
        UTC, which is another day west of UTC"""
        self.ensure_one()
        return self._provider_tz_to_utc(datetime.combine(date, time.min))

    @api.model
    def _fints_reference(self, reference):
        """Return the reference, or None if it is only made of placeholders
        (e.g. "NONREF" sent twice on separate lines)"""
        placeholders = {"NOTPROVIDED", "NONREF"}
        if not reference or set(reference.split()) <= placeholders:
            return None
        return reference

    @api.model
    def _fints_split_iban(self, name):
        """Split the IBAN of the counterparty from the start of its name.

        python-fints parses MT940 with the defaults of the mt940 library,
        which join the IBAN of the counterparty (field ?31) and its name
        (fields ?32 and ?33) in applicant_name, e.g.
        "DE02120300000000202051Some Customer", and leave applicant_iban empty.

        The prefixes of the name are checked from the longest (34) to the
        shortest (15) possible IBAN length, the first valid IBAN is split off.
        Checking the longest first avoids that a shorter valid prefix leaves
        digits of the IBAN in the name. A name without IBAN practically never
        starts with a valid one, as the country code, length and check digits
        have to match.

        :param name: the name of the counterparty as parsed by mt940
        :return: the IBAN, or None if the name does not start with one, and
            the name
        """
        for length in range(34, 14, -1):
            if iban.is_valid(name[:length]):
                return name[:length], name[length:].strip()
        return None, name

    @api.model
    def _fints_mt940_balance_end(self, transactions):
        """Return the closing balance of the last statement, if any. The mt940
        library keeps the balances of the last statement on the transactions.
        """
        if not transactions:
            return None
        closing = transactions[0].transactions.data.get("final_closing_balance")
        return closing.amount.amount if closing else None

    @api.model
    def _fints_camt_balance_end(self, streams):
        """Return the closing balance of the last report, if any. The CAMT
        parser returns 0 for a missing balance, so check its presence first.
        """
        if not streams:
            return None
        parser = self.env["account.statement.import.camt.parser"]
        root = etree.fromstring(streams[-1])
        ns = root.tag[1 : root.tag.index("}")]
        node = root[0][-1]
        if not node.xpath(
            './ns:Bal/ns:Tp/ns:CdOrPrtry/ns:Cd[text()="CLBD" or text()="ITBD"]',
            namespaces={"ns": ns},
        ):
            return None
        return parser.get_balance_amounts(ns, node)[1]

    def _fints_parse_camt(self, streams):
        """Translate CAMT reports into statement line values. The entries are
        parsed one by one, to complete their lines with the additional entry
        information, e.g. "Gutschr. SEPA" for a credit transfer without
        remittance information, which the parser only adds to the notes"""
        self.ensure_one()
        parser = self.env["account.statement.import.camt.parser"]
        lines = []
        for stream in streams:
            root = etree.fromstring(stream, parser=etree.XMLParser(recover=True))
            ns = root.tag[1 : root.tag.index("}")]
            parser.check_version(ns, root)
            for report in root[0][1:]:
                for entry in report.xpath("./ns:Ntry", namespaces={"ns": ns}):
                    info = entry.findtext("ns:AddtlNtryInf", namespaces={"ns": ns})
                    for line in parser.parse_entry(ns, entry):
                        line["date"] = self._fints_line_date(
                            fields.Date.to_date(line["date"])
                        )
                        lines.append(self._fints_complete_camt_line(line, info))
        return lines

    @api.model
    def _fints_complete_camt_line(self, line, info):
        """Drop the placeholders the parser or the bank use for a missing
        reference or remittance information"""
        if not self._fints_reference(line.get("ref")):
            line.pop("ref", None)
        payment_ref = self._fints_reference(line.get("payment_ref"))
        if not payment_ref or payment_ref == "/":
            line["payment_ref"] = (info or "").strip() or "/"
        return line
