# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

{
    "name": "L10n DE ERiC",
    "summary": "Send declarations to ELSTER with ERiC, the library of the German "
    "tax administration",
    "version": "18.0.1.0.0",
    "category": "Localization",
    "license": "AGPL-3",
    "author": "MT Software, Odoo Community Association (OCA)",
    "website": "https://github.com/OCA/l10n-germany",
    "development_status": "Alpha",
    "depends": ["account"],
    "data": [
        "security/ir.model.access.csv",
        "views/l10n_de_eric_transmission_view.xml",
        "views/res_config_settings_view.xml",
        "wizards/l10n_de_eric_send_view.xml",
    ],
    "maintainers": ["mt-software-de"],
}
