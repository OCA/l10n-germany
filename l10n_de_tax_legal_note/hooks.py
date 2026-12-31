# Copyright 2026 Humanilog (https://humanilog.org)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.tools import is_html_empty


def post_init_hook(env):
    """Fill the empty legal notes of the companies that already have a German chart"""
    german_langs = [
        code for code, _name in env["res.lang"].get_installed() if code[:2] == "de"
    ]
    companies = env["res.company"].search(
        [("chart_template", "in", ("de_skr03", "de_skr04"))]
    )
    for company in companies:
        template = env["account.chart.template"].with_company(company)
        notes = template._get_l10n_de_tax_legal_notes(company.chart_template)
        for xmlid, vals in notes.items():
            # Users can delete unused taxes
            tax = template.ref(xmlid, raise_if_not_found=False)
            if not tax:
                continue
            tax = tax.with_context(lang="en_US")
            note = note_de = tax.invoice_legal_notes
            if is_html_empty(note):
                note = tax.invoice_legal_notes = vals["invoice_legal_notes"]
                note_de = vals["invoice_legal_notes@de"]
            # Also for own notes: Odoo loads missing translations from the template
            # later, which would replace them in German
            tax.update_field_translations(
                "invoice_legal_notes", {lang: {note: note_de} for lang in german_langs}
            )
