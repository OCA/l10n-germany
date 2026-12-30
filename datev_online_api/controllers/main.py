# © 2026 initOS GmbH
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

import json
import logging

from werkzeug.exceptions import BadRequest, Forbidden

from odoo import http
from odoo.http import request
from odoo.tools import consteq

_logger = logging.getLogger(__name__)


class DatevApiAuth(http.Controller):
    @http.route("/datev/authentication", type="http", auth="user")
    def datev_oauth_callback(self, **kw):
        """Handle the redirect of the user with the authorization data"""

        code = kw.get("code")
        try:
            state = json.loads(kw.get("state", "{}"))
        except json.JSONDecodeError as e:
            raise BadRequest() from e

        if not isinstance(state, dict):
            raise BadRequest()

        csrf = state.get("csrf")
        if not isinstance(csrf, str):
            raise BadRequest()

        company_id = state.get("id")
        company = request.env["res.company"].sudo().search([("id", "=", company_id)])
        if not company:
            raise BadRequest()

        if not csrf or not consteq(csrf, company._datev_hmac_csrf()):
            _logger.error("DATEV API: Wrong CSRF token during datev authentication")
            raise Forbidden()

        action = company.env.ref("account.action_account_config", False)
        url_return = f"/odoo/action-{action.id}" if action else "/odoo"
        if code:
            base_url = (
                request.httprequest.url_root.strip("/")
                or request.env.user.get_base_url()
            )

            company._datev_get_token(
                code, redirect_uri=f"{base_url}/datev/authentication"
            )
            return request.redirect(url_return)

        if error := kw.get("error"):
            company.datev_api_error = error
            _logger.error(f"DATEV API: oauth error {error!r}")
            return request.redirect(url_return)

        company.datev_api_error = request.env._("Unknown error")
        return request.redirect(url_return)
