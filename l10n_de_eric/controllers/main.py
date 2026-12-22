# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import http
from odoo.http import content_disposition, request


class L10nDeTaxStatementEric(http.Controller):
    @http.route("/l10n_de_eric/license", type="http", auth="user")
    def eric_license(self):
        """Show the license of the installed ERiC: its Anhang 2 is the privacy
        information which the users read before they send"""
        if not request.env.user._l10n_de_eric_can_read_license():
            raise request.not_found()
        path = request.env["l10n.de.eric.mixin"]._get_eric_license_path()
        if not path:
            raise request.not_found()
        with open(path, "rb") as file:
            content = file.read()
        return request.make_response(
            content,
            headers=[
                ("Content-Type", "application/pdf"),
                ("Content-Disposition", content_disposition("lizenz.pdf", "inline")),
            ],
        )
