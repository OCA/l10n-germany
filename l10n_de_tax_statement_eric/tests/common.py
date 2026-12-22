# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
import unittest
from datetime import date

from dateutil.relativedelta import relativedelta

from odoo.addons.base.tests.common import BaseCommon
from odoo.addons.l10n_de_eric.models.l10n_de_eric_mixin import HERSTELLER_ID_PARAM
from odoo.addons.l10n_de_eric.tests.common import (
    TEST_SEND_SETTINGS,
    TEST_SEND_SKIP_REASON,
)


@unittest.skipUnless(TEST_SEND_SETTINGS, TEST_SEND_SKIP_REASON)
class EricTestSendCase(BaseCommon):
    """Send to the test interface of ELSTER with the real ERiC: only with
    L10N_DE_ERIC_TEST_SEND set, and L10N_DE_ERIC_LIBRARY and
    L10N_DE_ERIC_TEST_HERSTELLER_ID. The test certificate of ERiC only sends
    test cases, which ELSTER deletes right after their receipt."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _library, certificate, pin, hersteller_id = TEST_SEND_SETTINGS
        cls.certificate, cls.pin = certificate, pin
        cls.company = cls.env["res.company"].create(
            {
                "name": "Test company",
                "country_id": cls.env.ref("base.de").id,
                "state_id": cls.env.ref("base.state_de_bw").id,
                "currency_id": cls.env.ref("base.EUR").id,
                "street": "Testgasse 13",
                "zip": "08151",
                "city": "Musterstadt",
                "phone": "0815 99999",
                "vat": "DE123456788",
                "l10n_de_eric_test": True,
            }
        )
        cls.company.l10n_de_stnr = "93815/08152"
        cls.env.user.company_ids |= cls.company
        cls.env.user.company_id = cls.company
        cls.env = cls.env(
            context=dict(cls.env.context, allowed_company_ids=[cls.company.id])
        )
        cls.env["ir.config_parameter"].sudo().set_param(
            HERSTELLER_ID_PARAM, hersteller_id
        )
        cls.env["account.chart.template"].try_loading("de_skr03", cls.company)
        # the last month: a period ERiC supports
        cls.period_date = date.today().replace(day=15) - relativedelta(months=1)

    def _store_credentials(self):
        self.company.write(
            {
                "l10n_de_eric_store_certificate": True,
                "l10n_de_eric_certificate": base64.b64encode(self.certificate),
                "l10n_de_eric_pin": self.pin,
            }
        )
        self.env.user._l10n_de_eric_confirm_privacy_notice()

    def _create_statement(self):
        return self.env["l10n.de.tax.statement"].create(
            {
                "company_id": self.company.id,
                "year": self.period_date.year,
                "period": f"{self.period_date.month:02d}",
            }
        )

    def _get_transmission(self, statement, name):
        """Return the message of the test transmission ``name``"""
        return statement.message_ids.filtered(
            lambda message: f"ELSTER received {name} as a test" in message.body
        )

    def _assert_accepted(self, statement, name):
        message = self._get_transmission(statement, name)
        self.assertEqual(len(message), 1, f"no transmission of {name}")
        self.assertIn("Transfer ticket:", message.body)
        self.assertEqual(message.attachment_ids.name, f"{name}_Protokoll.pdf")
        self.assertTrue(message.attachment_ids.raw.startswith(b"%PDF"))
