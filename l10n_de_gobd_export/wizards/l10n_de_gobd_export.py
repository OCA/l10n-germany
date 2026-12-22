# Copyright 2026 Humanilog
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import base64
import csv
import io
import zipfile
from copy import deepcopy

from lxml import etree
from lxml.builder import E

from odoo import fields, models
from odoo.modules.module import get_resource_path

DTD = "gdpdu-01-09-2004.dtd"
DATE_FORMAT = "%d.%m.%Y"
# Exported columns per model, in file order. The table names are those of
# the database tables, so the auditor's queries work for every Odoo database.
GOBD_EXPORT_MODELS = {
    "account.account": [
        "id",
        "code",
        "name",
        "account_type",
        "reconcile",
        "deprecated",
        "currency_id",
    ],
    "account.journal": [
        "id",
        "code",
        "name",
        "type",
        "default_account_id",
        "currency_id",
        "active",
    ],
    "account.move": [
        "id",
        "name",
        "ref",
        "date",
        "move_type",
        "state",
        "journal_id",
        "partner_id",
        "invoice_date",
        "invoice_date_due",
        "payment_reference",
        "currency_id",
        "amount_untaxed",
        "amount_tax",
        "amount_total",
        "reversed_entry_id",
        "secure_sequence_number",
        "inalterable_hash",
        "create_uid",
        "create_date",
        "write_uid",
        "write_date",
    ],
    "account.move.line": [
        "id",
        "move_id",
        "date",
        "journal_id",
        "account_id",
        "partner_id",
        "name",
        "display_type",
        "debit",
        "credit",
        "balance",
        "amount_currency",
        "currency_id",
        "tax_line_id",
        "tax_repartition_line_id",
        "tax_base_amount",
        "matching_number",
        "create_uid",
        "create_date",
        "write_uid",
        "write_date",
    ],
    "account.tax": [
        "id",
        "name",
        "type_tax_use",
        "amount_type",
        "amount",
        "price_include",
        "active",
    ],
    "account.tax.repartition.line": [
        "id",
        "invoice_tax_id",
        "refund_tax_id",
        "repartition_type",
        "factor_percent",
        "account_id",
        "use_in_tax_closing",
    ],
    "res.country": ["id", "code", "name"],
    "res.currency": ["id", "name", "symbol"],
    "res.partner": [
        "id",
        "name",
        "display_name",
        "ref",
        "vat",
        "street",
        "street2",
        "zip",
        "city",
        "country_id",
        "is_company",
        "commercial_partner_id",
    ],
    "res.users": ["id", "login", "name", "partner_id"],
}


class L10nDeGobdExport(models.TransientModel):
    _name = "l10n.de.gobd.export"
    _description = "GoBD Export"

    date_from = fields.Date(required=True)
    date_to = fields.Date(required=True)
    data = fields.Binary(readonly=True, attachment=False)
    filename = fields.Char(readonly=True)

    def _gobd_get_models_to_export(self):
        """Return the exported fields per model, override to add fields."""
        return deepcopy(GOBD_EXPORT_MODELS)

    def action_export(self):
        self.ensure_one()
        export_models = self._gobd_get_models_to_export()
        company = self.env.company
        moves = self.env["account.move"].search(
            [
                ("company_id", "=", company.id),
                ("state", "=", "posted"),
                ("date", ">=", self.date_from),
                ("date", "<=", self.date_to),
            ]
        )
        lines = moves.line_ids
        users = moves.create_uid | moves.write_uid | lines.create_uid | lines.write_uid
        partners = (
            company.partner_id | moves.partner_id | lines.partner_id | users.partner_id
        )
        company_domain = [("company_id", "=", company.id)]
        taxes = (
            self.env["account.tax"]
            .with_context(active_test=False)
            .search(company_domain)
        )
        records = {
            "account.account": self.env["account.account"].search(company_domain),
            "account.journal": self.env["account.journal"]
            .with_context(active_test=False)
            .search(company_domain),
            "account.move": moves,
            "account.move.line": lines,
            "account.tax": taxes,
            "account.tax.repartition.line": taxes.invoice_repartition_line_ids
            | taxes.refund_repartition_line_ids,
            "res.country": self.env["res.country"].search([]),
            "res.currency": self.env["res.currency"]
            .with_context(active_test=False)
            .search([]),
            # Only the partners and users the exported entries refer to
            "res.partner": partners | partners.commercial_partner_id,
            "res.users": users,
        }
        # The amounts of a journal item are in its own or the company currency
        monetary_accuracy = max(
            (lines.currency_id | company.currency_id).mapped("decimal_places")
        )
        media = E.Media(E.Name("GoBD"))
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for model, fnames in export_models.items():
                model_fields = [self.env[model]._fields[fname] for fname in fnames]
                rows = [
                    [
                        self._gobd_format(field, values[field.name], monetary_accuracy)
                        for field in model_fields
                    ]
                    for values in records[model].read(fnames, load=None)
                ]
                url = model.replace(".", "_") + ".csv"
                archive.writestr(url, self._gobd_csv(fnames, rows))
                columns = []
                foreign_keys = []
                for field in model_fields:
                    tag = E.VariableColumn
                    if field.name == "id":
                        tag = E.VariablePrimaryKey
                    columns.append(
                        tag(
                            E.Name(field.name),
                            E.Description(field.string),
                            self._gobd_type(field, monetary_accuracy),
                        )
                    )
                    if field.type == "many2one" and field.comodel_name in export_models:
                        foreign_keys.append(
                            self._gobd_foreign_key(field.name, field.comodel_name)
                        )
                media.append(
                    self._gobd_table(
                        url,
                        model,
                        self.env[model]._description,
                        columns + foreign_keys,
                    )
                )
            # The taxes of the journal items are a many2many relation table
            rel = "account_move_line_account_tax_rel"
            rows = [
                [values["id"], tax_id]
                for values in lines.read(["tax_ids"])
                for tax_id in values["tax_ids"]
            ]
            archive.writestr(
                rel + ".csv",
                self._gobd_csv(["account_move_line_id", "account_tax_id"], rows),
            )
            media.append(
                self._gobd_table(
                    rel + ".csv",
                    rel,
                    "Taxes of journal items",
                    [
                        E.VariableColumn(E.Name("account_move_line_id"), E.Numeric()),
                        E.VariableColumn(E.Name("account_tax_id"), E.Numeric()),
                        self._gobd_foreign_key(
                            "account_move_line_id", "account.move.line"
                        ),
                        self._gobd_foreign_key("account_tax_id", "account.tax"),
                    ],
                )
            )
            dataset = E.DataSet(
                E.Version("1.0"),
                E.DataSupplier(
                    E.Name(company.name),
                    E.Location(", ".join(filter(None, [company.zip, company.city]))),
                    E.Comment("GoBD export from Odoo"),
                ),
                media,
            )
            archive.writestr(
                "index.xml",
                etree.tostring(
                    dataset,
                    xml_declaration=True,
                    encoding="UTF-8",
                    pretty_print=True,
                    doctype=f'<!DOCTYPE DataSet SYSTEM "{DTD}">',
                ),
            )
            archive.write(get_resource_path("l10n_de_gobd_export", "data", DTD), DTD)
        self.write(
            {
                "data": base64.b64encode(buffer.getvalue()),
                "filename": "gobd_%s_%s.zip"
                % (self.date_from.isoformat(), self.date_to.isoformat()),
            }
        )
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/?model={self._name}&id={self.id}"
            "&field=data&filename_field=filename&download=true",
            "target": "self",
        }

    def _gobd_format(self, field, value, monetary_accuracy):
        if field.type == "boolean":
            return int(value)
        if value is False:
            return ""
        if field.type in ("float", "monetary"):
            accuracy = monetary_accuracy if field.type == "monetary" else 4
            return f"{value:.{accuracy}f}".replace(".", ",")
        if field.type == "date":
            return value.strftime(DATE_FORMAT)
        if field.type == "datetime":
            return value.strftime(DATE_FORMAT + " %H:%M:%S")
        if isinstance(value, str):
            # Not every GDPdU reader accepts line breaks inside a value
            return " ".join(value.splitlines())
        return value

    def _gobd_type(self, field, monetary_accuracy):
        if field.type in ("integer", "many2one", "boolean"):
            return E.Numeric()
        if field.type == "monetary":
            return E.Numeric(E.Accuracy(str(monetary_accuracy)))
        if field.type == "float":
            return E.Numeric(E.Accuracy("4"))
        if field.type == "date":
            return E.Date(E.Format("DD.MM.YYYY"))
        return E.AlphaNumeric()

    def _gobd_foreign_key(self, fname, table):
        return E.ForeignKey(
            E.Name(fname),
            E.References(table),
            E.Alias(E.From(fname), E.To("id")),
        )

    def _gobd_csv(self, header, rows):
        stream = io.StringIO()
        writer = csv.writer(stream, delimiter=";", lineterminator="\r\n")
        writer.writerow(header)
        writer.writerows(rows)
        return stream.getvalue().encode("utf-8")

    def _gobd_table(self, url, name, description, columns):
        return E.Table(
            E.URL(url),
            E.Name(name),
            E.Description(description),
            E.Validity(
                E.Range(
                    E.From(self.date_from.strftime(DATE_FORMAT)),
                    E.To(self.date_to.strftime(DATE_FORMAT)),
                ),
                E.Format("DD.MM.YYYY"),
            ),
            E.UTF8(),
            E.DecimalSymbol(","),
            E.DigitGroupingSymbol("."),
            # The first line of each file holds the column names
            E.Range(E.From("2")),
            E.VariableLength(
                E.ColumnDelimiter(";"),
                E.RecordDelimiter("\r\n"),
                E.TextEncapsulator('"'),
                *columns,
            ),
        )
