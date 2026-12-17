# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.exceptions import UserError


class FinTSAccessError(UserError):
    """The bank refuses the access until someone acts, e.g. confirms it or
    corrects the PIN. The state of the provider is stored before raising it,
    a manual pull shows it without rolling back"""


class FinTSTanRequest(Exception):
    """The bank asks for a TAN during a manual pull: the FinTS dialog is
    paused, to be resumed with the TAN entered by the user"""

    def __init__(self, response, dialog_data, stage, start_date, end_date):
        super().__init__("TAN required")
        self.response = response
        self.dialog_data = dialog_data
        self.stage = stage
        self.start_date = start_date
        self.end_date = end_date
