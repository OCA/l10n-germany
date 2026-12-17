# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from fints import client


class FinTS3PinTanClient(client.FinTS3PinTanClient):
    def _continue_check_transactions_access(self, command_seg, response):
        """Resume method of a confirmation asked for by a check of the access
        to the transactions, which only needs the confirmation. A TAN
        rejected by the bank without ending the dialog does not confirm it."""
        self._raise_if_order_rejected(response)
        return None
