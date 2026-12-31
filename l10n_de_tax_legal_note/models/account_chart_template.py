# Copyright 2026 Humanilog (https://humanilog.org)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import models

from odoo.addons.account.models.chart_template import template

EU_SUPPLY = (
    "Exempt intra-community supplies - Article 138 of the Directive 2006/112/EC",
    "Steuerfreie innergemeinschaftliche Lieferung "
    "(§ 4 Nr. 1 Buchst. b i. V. m. § 6a UStG)",
)
REVERSE_CHARGE_DE = "Steuerschuldnerschaft des Leistungsempfängers"
# Same texts as in odoo/odoo#312484, in English and German
LEGAL_NOTES = {
    "tax_eu_sale": EU_SUPPLY,
    "tax_free_newcar": EU_SUPPLY,
    "tax_export": (
        "Exempt export of goods - Article 146 of the Directive 2006/112/EC",
        "Steuerfreie Ausfuhrlieferung (§ 4 Nr. 1 Buchst. a i. V. m. § 6 UStG)",
    ),
    "tax_free_eu": (
        "VAT Reverse charge - Article 196 of the Directive 2006/112/EC",
        REVERSE_CHARGE_DE,
    ),
    "tax_ust_19_3eck_first": (
        "VAT Reverse charge, triangular transaction - "
        "Article 141 of the Directive 2006/112/EC",
        "Innergemeinschaftliches Dreiecksgeschäft (§ 25b UStG) - "
        f"{REVERSE_CHARGE_DE}",
    ),
    "tax_ust_free_bau": (
        "VAT Reverse charge - Article 199 of the Directive 2006/112/EC",
        REVERSE_CHARGE_DE,
    ),
    "tax_ust_free_mobil": (
        "VAT Reverse charge - Article 199a of the Directive 2006/112/EC",
        REVERSE_CHARGE_DE,
    ),
}


class AccountChartTemplate(models.AbstractModel):
    _inherit = "account.chart.template"

    @template("de_skr03", "account.tax")
    def _get_de_skr03_account_tax_legal_notes(self):
        return self._get_l10n_de_tax_legal_notes("de_skr03")

    @template("de_skr04", "account.tax")
    def _get_de_skr04_account_tax_legal_notes(self):
        return self._get_l10n_de_tax_legal_notes("de_skr04")

    def _get_l10n_de_tax_legal_notes(self, template_code):
        """Return the legal notes as template data of the taxes of a German chart"""
        chart = template_code.removeprefix("de_")
        return {
            f"{tax}_{chart}": {
                "invoice_legal_notes": note_en,
                "invoice_legal_notes@de": note_de,
            }
            for tax, (note_en, note_de) in LEGAL_NOTES.items()
        }
