# Copyright 2026 Humanilog
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

{
    "name": "GoBD Export",
    "version": "16.0.1.0.0",
    "category": "Accounting",
    "license": "LGPL-3",
    "author": "Humanilog, Odoo Community Association (OCA)",
    "maintainers": ["smaddlsoft"],
    "summary": "Export accounting data for tax audits (GDPdU / IDEA)",
    "website": "https://github.com/OCA/l10n-germany",
    "depends": ["account"],
    "data": [
        "security/ir.model.access.csv",
        "views/l10n_de_gobd_export_views.xml",
    ],
    "installable": True,
}
