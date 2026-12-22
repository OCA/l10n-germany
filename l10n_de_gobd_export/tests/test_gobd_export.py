# Copyright 2026 Humanilog
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import base64
import io
import zipfile

from lxml import etree

from odoo.modules.module import get_resource_path
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestGobdExport(AccountTestInvoicingCommon):
    def test_export(self):
        invoice = self.init_invoice(
            "out_invoice",
            invoice_date="2025-03-15",
            amounts=[100.0],
            taxes=self.tax_sale_a,
            post=True,
        )
        wizard = self.env["l10n.de.gobd.export"].create(
            {"date_from": "2025-01-01", "date_to": "2025-12-31"}
        )
        wizard.action_export()
        archive = zipfile.ZipFile(io.BytesIO(base64.b64decode(wizard.data)))
        dtd_path = get_resource_path(
            "l10n_de_gobd_export", "data", "gdpdu-01-09-2004.dtd"
        )
        with open(dtd_path, "rb") as dtd_file:
            dtd = etree.DTD(dtd_file)
        index = etree.fromstring(archive.read("index.xml"))
        self.assertTrue(dtd.validate(index), dtd.error_log)
        for url in index.xpath("//Table/URL/text()"):
            self.assertIn(url, archive.namelist())
        move_lines = archive.read("account_move_line.csv").decode()
        self.assertEqual(len(move_lines.splitlines()), 1 + len(invoice.line_ids))
        # Receivable line of 100.0 plus 15% tax
        self.assertIn(";115,00;0,00;115,00;", move_lines)
        partners = archive.read("res_partner.csv").decode()
        self.assertIn(f"\r\n{invoice.create_uid.partner_id.id};", partners)
        tax_rel = archive.read("account_move_line_account_tax_rel.csv").decode()
        product_line = invoice.invoice_line_ids
        self.assertIn(f"{product_line.id};{self.tax_sale_a.id}", tax_rel)
