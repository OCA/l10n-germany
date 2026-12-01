# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
import datetime
import io
import zipfile
from unittest.mock import patch

from dateutil.relativedelta import relativedelta

from odoo.exceptions import ValidationError
from odoo.tests import Form
from odoo.tests.common import TransactionCase


class TestDatevExportDtvf(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.range = cls.env["date.range"].create(
            {
                "name": "testrange",
                "type_id": cls.env["date.range.type"]
                .create(
                    {
                        "name": "testtype",
                    }
                )
                .id,
                "date_start": datetime.date.today(),
                "date_end": datetime.date.today(),
            }
        )
        with Form(cls.env["datev_export_dtvf.export"]) as WizardForm:
            WizardForm.fiscalyear_id = cls.range
            WizardForm.period_ids.add(cls.range)
            cls.wizard = WizardForm.save()
        cls.env.user.company_id.write(
            {
                "datev_consultant_number": "4242424",
                "datev_client_number": "42424",
                "datev_account_code_length": 4,
            }
        )
        cls.journal = cls.env["account.journal"].create(
            {
                "name": "Testjournal",
                "type": "sale",
                "code": "DTV",
            }
        )
        cls.account1 = cls.env["account.account"].create(
            {
                "name": "Revenue",
                "code": "424242",
                "account_type": "income",
            }
        )
        cls.account2 = cls.env["account.account"].create(
            {
                "name": "Receivable",
                "code": "424243",
                "account_type": "asset_receivable",
                "reconcile": True,
            }
        )
        cls.customer = cls.env["res.partner"].search(
            [("is_company", "=", True)],
            limit=1,
        )
        cls.move = cls.env["account.move"].create(
            {
                "journal_id": cls.journal.id,
                "line_ids": [
                    (
                        0,
                        0,
                        {
                            "account_id": cls.account1.id,
                            "credit": 42,
                        },
                    ),
                    (
                        0,
                        0,
                        {
                            "account_id": cls.account2.id,
                            "debit": 42,
                            "partner_id": cls.customer.id,
                        },
                    ),
                ],
            }
        )

    def test_validation(self):
        """Test that we validate our input data"""
        self.env.user.company_id.write(
            {
                "datev_consultant_number": None,
            }
        )
        with self.assertRaises(ValidationError):
            self.wizard.action_generate()

    def test_happy_flow(self):
        """Test generation works as expected"""
        self.wizard.name = "Hello World"
        self.move.action_post()
        self.wizard.action_generate()
        self.assertEqual(self.wizard.file_name, "Hello_World.zip")
        zip_buffer = io.BytesIO(base64.b64decode(self.wizard.file_data))
        self.assertTrue(zipfile.is_zipfile(zip_buffer))
        with zipfile.ZipFile(zip_buffer) as zip_file:
            files = zip_file.namelist()
            partners = "EXTF_DebKred_Stamm.csv"
            self.assertIn(partners, files)
            self.assertIn(
                self.customer.name,
                zip_file.open(partners).read().decode("utf8"),
            )
        self.wizard.action_draft()
        self.assertEqual(self.wizard.state, "draft")

    def test_nonautomatic_flag(self):
        """Test setting BU-Schlussel 40 works as it should"""
        self.account2.datev_export_nonautomatic = True
        self.move.action_post()
        self.wizard.journal_ids = self.journal
        self.wizard.action_generate()
        zip_buffer = io.BytesIO(base64.b64decode(self.wizard.file_data))
        with zipfile.ZipFile(zip_buffer) as zip_file:
            move_line_file_name = [
                f for f in zip_file.namelist() if f.startswith("EXTF_Buchungsstapel")
            ][0]
            with zip_file.open(move_line_file_name) as move_line_file:
                move_line = move_line_file.readlines()[2].decode("utf8")
                self.assertIn('"40"', move_line)

    def test_move_line_without_account(self):
        """
        Test that non-accounting (display_type!=False) lines don't crash the export
        """
        self.move.write(
            {
                "line_ids": [
                    (
                        0,
                        0,
                        {
                            "display_type": "line_note",
                            "name": "This should not crash the export",
                        },
                    )
                ],
            }
        )
        self.move.action_post()
        self.wizard.action_generate()

    def test_partner_numbering_sequence(self):
        """Test datev_partner_numbering = sequence"""
        self.wizard.company_id.datev_partner_numbering = "sequence"
        self.wizard.company_id.datev_customer_sequence_id = self.env[
            "ir.sequence"
        ].create(
            {
                "name": "DATEV customer sequence",
            }
        )
        self.wizard.company_id.datev_supplier_sequence_id = self.env[
            "ir.sequence"
        ].create(
            {
                "name": "DATEV supplier sequence",
            }
        )
        self.move.line_ids.write({"partner_id": self.customer.id})
        self.assertFalse(self.customer.l10n_de_datev_export_identifier_customer)
        self.assertFalse(self.customer.l10n_de_datev_export_identifier_supplier)
        self.move.action_post()
        self.wizard.action_generate()
        self.assertTrue(self.customer.l10n_de_datev_export_identifier_customer)

    def _enable_ee_numbering(self):
        """Pretend l10n_de_reports is installed, as it is not available in CI"""
        module_model = self.env["ir.module.module"]
        installed = dict(module_model._installed(), l10n_de_reports=0)
        with patch.object(type(module_model), "_installed", lambda self: installed):
            company = self.wizard.company_id
            self.assertIn("ee", dict(company._selection_datev_partner_numbering()))
            company.datev_partner_numbering = "ee"

    def test_partner_numbering_ee(self):
        """Test datev_partner_numbering = ee uses the l10n_de_reports numbering"""
        self._enable_ee_numbering()
        company = self.wizard.company_id
        self.assertEqual(company.datev_partner_numbering, "ee")
        partner_id = self.customer.id
        for code_length in (4, 6):
            company.datev_account_code_length = code_length
            self.assertEqual(
                self.wizard._get_partner_number(self.customer, "customer"),
                str(10**code_length + partner_id),
            )
            self.assertEqual(
                self.wizard._get_partner_number(self.customer, "supplier"),
                str(7 * 10**code_length + partner_id),
            )
        if "l10n_de_datev_identifier_customer" in self.customer._fields:
            self.customer.l10n_de_datev_identifier_customer = 424242
            self.assertEqual(
                self.wizard._get_partner_number(self.customer, "customer"),
                "424242",
            )

    def test_partner_numbering_ee_company(self):
        """Test identifiers of the exported company are used, not the active one's"""
        if "l10n_de_datev_identifier" not in self.customer._fields:
            self.skipTest("l10n_de_reports is not installed")
        self._enable_ee_numbering()
        company = self.wizard.company_id
        other_company = self.env["res.company"].create({"name": "Other company"})
        self.customer.with_company(company).l10n_de_datev_identifier = 424242
        self.customer.with_company(other_company).l10n_de_datev_identifier = 434343
        # the other company is the active one
        self.assertEqual(
            self.wizard.with_company(other_company)._get_partner_number(
                self.customer.with_company(other_company), "supplier"
            ),
            "424242",
        )

    def test_partner_numbering_ee_export(self):
        """Test receivables are exported on the partner's DATEV account"""
        self._enable_ee_numbering()
        self.move.action_post()
        self.wizard.journal_ids = self.journal
        self.wizard.action_generate()
        zip_buffer = io.BytesIO(base64.b64decode(self.wizard.file_data))
        with zipfile.ZipFile(zip_buffer) as zip_file:
            move_line_file_name = [
                f for f in zip_file.namelist() if f.startswith("EXTF_Buchungsstapel")
            ][0]
            with zip_file.open(move_line_file_name) as move_line_file:
                move_line = move_line_file.readlines()[2].decode("utf8")
        konto, gegenkonto = move_line.split(";")[6:8]
        self.assertEqual(konto, str(10**4 + self.customer.id))
        self.assertEqual(gegenkonto, "4242")

    def test_cron(self):
        """Test the cronjob"""
        last_month = self.env["date.range"].create(
            {
                "name": "month range",
                "type_id": self.env["date.range.type"]
                .create(
                    {
                        "name": "test month type",
                    }
                )
                .id,
                "date_start": datetime.date.today() - relativedelta(months=1, day=1),
                "date_end": datetime.date.today()
                - relativedelta(months=1, day=1)
                + relativedelta(months=1, days=-1),
            }
        )
        self.env["date.range"].create(
            {
                "name": "year range",
                "type_id": self.env["date.range.type"]
                .create(
                    {
                        "name": "test year type",
                    }
                )
                .id,
                "date_start": last_month.date_start + relativedelta(month=1, day=1),
                "date_end": last_month.date_start + relativedelta(month=12, day=31),
            }
        )
        cronjob = self.env.ref("datev_export_dtvf.cron_export")

        mails_before = self.env["mail.mail"].search([])
        cronjob.ir_actions_server_id.run()
        new_mail = self.env["mail.mail"].search([]) - mails_before
        self.assertTrue(new_mail)
