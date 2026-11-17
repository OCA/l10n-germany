# Copyright (C) 2022-2024 initOS GmbH
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from odoo import http
from odoo.http import request


class DatevController(http.Controller):
    @http.route("/datev/xml/download/<int:line_id>", type="http", auth="user")
    def datev_xml_download_attachment(self, line_id):
        line = request.env["datev.export.xml.line"].browse(line_id).exists()
        if not line.attachment_id:
            return request.not_found()

        # Stream the file instead of loading the whole ZIP into memory
        return http.Stream.from_attachment(line.attachment_id).get_response(
            as_attachment=True
        )
