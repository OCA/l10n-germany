# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
import os
import tempfile
from unittest.mock import patch

from odoo.exceptions import UserError, ValidationError
from odoo.modules.neutralize import get_neutralization_queries
from odoo.tests import HttpCase, new_test_user, tagged
from odoo.tools import config

from ..models.l10n_de_eric_mixin import HERSTELLER_ID_PARAM, LICENSE_OPTION
from .common import EricFakeCase


@tagged("-at_install", "post_install")
class TestEric(EricFakeCase):
    """The configuration of ERiC, without a record which sends"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.eric = cls.env["l10n.de.eric.mixin"]

    def _store_credentials(self, certificate=b"stored", pin="4321"):
        self.company.write(
            {
                "l10n_de_eric_store_certificate": True,
                "l10n_de_eric_certificate": base64.b64encode(certificate),
                "l10n_de_eric_pin": pin,
            }
        )

    def test_settings_hersteller_id(self):
        """The settings only take a HerstellerID of five digits"""
        settings = self.env["res.config.settings"]
        with self.assertRaises(ValidationError):
            settings.create({"l10n_de_eric_hersteller_id": "1234"})
        with self.assertRaises(ValidationError):
            settings.create({"l10n_de_eric_hersteller_id": "1234a"})
        settings.create({"l10n_de_eric_hersteller_id": "54321"}).execute()
        self.assertEqual(self.eric._get_eric_hersteller_id(), "54321")
        self.assertEqual(
            self.env["ir.config_parameter"].sudo().get_param(HERSTELLER_ID_PARAM),
            "54321",
        )
        settings.create({"l10n_de_eric_hersteller_id": False}).execute()
        self.assertFalse(self.eric._get_eric_hersteller_id())
        with self.assertRaisesRegex(UserError, "HerstellerID"):
            self.eric._check_eric_hersteller_id()

    def test_stored_credentials(self):
        """The company keeps the certificate and its PIN only with the
        option, removing it deletes them"""
        self.assertIsNone(self.company._l10n_de_eric_get_stored_credentials())
        self._store_credentials()
        self.assertEqual(
            self.company._l10n_de_eric_get_stored_credentials(), (b"stored", "4321")
        )
        # the web client reads the dialog with bin_size
        self.assertEqual(
            self.company.with_context(
                bin_size=True
            )._l10n_de_eric_get_stored_credentials(),
            (b"stored", "4321"),
        )
        self.company.l10n_de_eric_store_certificate = False
        self.assertFalse(self.company.sudo().l10n_de_eric_certificate)
        self.assertFalse(self.company.sudo().l10n_de_eric_pin)
        self.assertIsNone(self.company._l10n_de_eric_get_stored_credentials())

    def test_privacy_notice(self):
        """The privacy information is confirmed once per user and license of
        ERiC: another license asks again"""
        user = self.env.user
        self.assertFalse(user._l10n_de_eric_is_privacy_notice_confirmed())
        user._l10n_de_eric_confirm_privacy_notice()
        self.assertTrue(user._l10n_de_eric_is_privacy_notice_confirmed())
        date = user.l10n_de_eric_privacy_notice_date
        # a second confirmation keeps the date of the first one
        user._l10n_de_eric_confirm_privacy_notice()
        self.assertEqual(user.l10n_de_eric_privacy_notice_date, date)
        self._change_license(b"%PDF-1.4 Lizenz 2")
        self.assertFalse(user._l10n_de_eric_is_privacy_notice_confirmed())

    def test_privacy_notice_settings(self):
        """The settings show the confirmation after they reload, which the
        web client does with an onchange"""
        settings = self.env["res.config.settings"]
        spec = {"l10n_de_eric_privacy_notice_date": {}}
        values = settings.onchange({}, [], spec)["value"]
        self.assertFalse(values["l10n_de_eric_privacy_notice_date"])
        settings.create({}).action_l10n_de_eric_confirm_privacy_notice()
        values = settings.onchange({}, [], spec)["value"]
        self.assertEqual(
            values["l10n_de_eric_privacy_notice_date"],
            self.env.user.l10n_de_eric_privacy_notice_date,
        )

    def test_eric_license_missing(self):
        """Without the license of ERiC nobody can read its privacy
        information"""
        with patch.dict(config.options, {LICENSE_OPTION: "/nonexistent/lizenz.pdf"}):
            with self.assertRaisesRegex(UserError, "/nonexistent/lizenz.pdf"):
                self.eric._check_eric_license()
            with self.assertRaisesRegex(UserError, "license of ERiC"):
                self.env.user._l10n_de_eric_confirm_privacy_notice()
            self.assertFalse(self.env.user._l10n_de_eric_is_privacy_notice_confirmed())

    def test_eric_license_paths(self):
        """Without the option the license is next to the library or one
        directory above it, as in the package of ERiC"""
        with tempfile.TemporaryDirectory() as directory:
            lib = os.path.join(directory, "lib")
            os.mkdir(lib)
            library = os.path.join(lib, "libericapi.so")
            above = os.path.join(directory, "lizenz.pdf")
            beside = os.path.join(lib, "lizenz.pdf")
            with (
                patch.dict(
                    config.options,
                    {LICENSE_OPTION: "", "l10n_de_eric_library": library},
                ),
                patch.dict(os.environ),
            ):
                os.environ.pop(LICENSE_OPTION.upper(), None)
                self.assertIsNone(self.eric._get_eric_license_path())
                with open(above, "wb") as file:
                    file.write(b"above")
                self.assertEqual(self.eric._get_eric_license_path(), above)
                with open(beside, "wb") as file:
                    file.write(b"beside")
                self.assertEqual(self.eric._get_eric_license_path(), beside)

    def test_eric_not_configured(self):
        with (
            patch.dict(config.options, {"l10n_de_eric_library": ""}),
            patch.dict("os.environ", {"L10N_DE_ERIC_LIBRARY": ""}),
        ):
            self.assertFalse(self.eric._use_eric())
            with self.assertRaisesRegex(UserError, "ERiC isn't configured"):
                self.eric._get_eric()

    def test_neutralize(self):
        """A neutralized copy of the database can't declare with the stored
        certificate"""
        self._store_credentials()
        self.env.flush_all()
        for query in get_neutralization_queries(["l10n_de_eric"]):
            self.env.cr.execute(query)
        self.env.invalidate_all()
        company = self.company.sudo()
        self.assertFalse(company.l10n_de_eric_store_certificate)
        self.assertFalse(company.l10n_de_eric_certificate)
        self.assertFalse(company.l10n_de_eric_pin)
        self.assertTrue(company.l10n_de_eric_test)
        self.assertIsNone(company._l10n_de_eric_get_stored_credentials())


@tagged("-at_install", "post_install")
class TestEricLicense(HttpCase):
    """The license of ERiC, whose Anhang 2 the users read"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.license_path = os.path.join(directory.name, "lizenz.pdf")
        with open(cls.license_path, "wb") as file:
            file.write(b"%PDF-1.4 Lizenz")
        cls.addClassCleanup(
            config.options.__setitem__,
            LICENSE_OPTION,
            config.options.get(LICENSE_OPTION),
        )
        config.options[LICENSE_OPTION] = cls.license_path
        cls.accountant = new_test_user(
            cls.env,
            "eric_license_accountant",
            groups="account.group_account_manager,account.group_account_user",
        )
        cls.bookkeeper = new_test_user(
            cls.env, "eric_license_bookkeeper", groups="account.group_account_user"
        )

    def test_license(self):
        url = "/l10n_de_eric/license"
        self.authenticate("eric_license_accountant", "eric_license_accountant")
        response = self.url_open(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Type"], "application/pdf")
        self.assertEqual(response.content, b"%PDF-1.4 Lizenz")
        self.authenticate("eric_license_bookkeeper", "eric_license_bookkeeper")
        self.assertEqual(self.url_open(url).status_code, 404)
