# © 2026 initOS GmbH
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from . import models


def post_init_hook(env):
    # Prevent the upload of history data on module installation
    # Just assume that everything previous was uploaded manually and flag it like that
    env["datev_export_dtvf.export"].search([("state", "=", "done")]).state = "uploaded"
