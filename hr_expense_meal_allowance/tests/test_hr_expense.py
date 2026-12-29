from datetime import datetime
from unittest.mock import patch

import pytz

from odoo import models
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Command, Form

from odoo.addons.base.tests.common import BaseCommon


class HrExpense(BaseCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.tz = "Europe/Berlin"
        cls.country = cls.env.ref("base.de")
        cls.product = cls.env.ref(
            "hr_expense_meal_allowance.product_meal_allowance"
        ).product_variant_id
        cls.customer = cls.env["res.partner"].create(
            {
                "name": "Test Customer",
                "city": "Berlin",
                "country_id": cls.country.id,
            }
        )

        cls.employee = cls.env.ref("hr.employee_admin")
        cls.employee_tz = pytz.timezone(cls.employee.tz)
        cls.meal_report_xmlid = (
            "hr_expense_meal_allowance.action_report_hr_expense_meal_allowance"
        )
        cls.meal_report = cls.env.ref(cls.meal_report_xmlid)
        # Mirrors the report's print_report_name expression.
        cls.meal_report_pdf_name = f"Meal Allowance - {cls.employee.name} - Test.pdf"

        cls.rate = cls.env["hr.expense.meal.allowance.rate"].create(
            {
                "country_id": cls.country.id,
                "city_name": "Berlin",
                "currency_id": cls.env.ref("base.EUR").id,
                "expire_on": datetime(2023, 12, 31).date(),
                "daily_rate_8h": 50,
                "daily_rate_24h": 100,
                "percentage_for_breakfast": 0.2,
                "percentage_for_lunch": 0.4,
                "percentage_for_dinner": 0.4,
            }
        )
        cls.rate_before = cls.env["hr.expense.meal.allowance.rate"].create(
            {
                "country_id": cls.country.id,
                "city_name": "Berlin",
                "currency_id": cls.env.ref("base.EUR").id,
                "expire_on": datetime(2022, 12, 31).date(),
            }
        )
        cls.rate_next = cls.env["hr.expense.meal.allowance.rate"].create(
            {
                "country_id": cls.country.id,
                "city_name": "Berlin",
                "currency_id": cls.env.ref("base.EUR").id,
                "expire_on": False,
            }
        )

    def test_rate_display_name(self):
        """Test that meal allowance rate display name is correct."""
        # assert
        self.assertEqual(
            self.rate.display_name, "Germany - Berlin (valid until 12/31/2023)"
        )
        self.assertEqual(
            self.rate_before.display_name, "Germany - Berlin (valid until 12/31/2022)"
        )
        self.assertEqual(self.rate_next.display_name, "Germany - Berlin")

    def test_onchange_customer_with_city_and_country(self):
        """Test that meal allowance rate is set to correct year."""

        # act
        with Form(self.env["hr.expense"]) as f:
            f.product_id = self.product
            f.employee_id = self.employee
            f.travel_begin = (
                self.employee_tz.localize(datetime(2023, 10, 30, 8, 0, 0))
                .astimezone(pytz.utc)
                .replace(tzinfo=None)
            )
            f.travel_end = (
                self.employee_tz.localize(datetime(2023, 10, 31, 18, 0, 0))
                .astimezone(pytz.utc)
                .replace(tzinfo=None)
            )
            f.customer_id = self.customer

        # assert
        self.assertEqual(f.meal_allowance_rate_id, self.rate)

    def test_update_meal_lines_end_midnight(self):
        """Test that meal lines are created correctly based on travel dates."""
        expense = self.env["hr.expense"].create(
            {
                "name": "Test Expense",
                "product_id": self.product.id,
                "employee_id": self.employee.id,
                "travel_begin": (
                    self.employee_tz.localize(datetime(2023, 10, 1, 0, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "travel_end": (
                    self.employee_tz.localize(datetime(2023, 10, 5, 12, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "meal_allowance_rate_id": self.rate.id,
                "company_id": self.company.id,
            }
        )
        expense._update_meal_lines()

        self.assertEqual(expense.number_of_days, 4)
        self.assertEqual(expense.number_of_travel_days, 1)

    def test_update_meal_lines_start_midnight(self):
        """Test that meal lines are created correctly based on travel dates."""

        expense = self.env["hr.expense"].create(
            {
                "name": "Test Expense",
                "product_id": self.product.id,
                "employee_id": self.employee.id,
                "travel_begin": (
                    self.employee_tz.localize(datetime(2023, 10, 1, 8, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "travel_end": (
                    self.employee_tz.localize(datetime(2023, 10, 5, 0, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "meal_allowance_rate_id": self.rate.id,
                "company_id": self.company.id,
            }
        )
        expense._update_meal_lines()

        self.assertEqual(expense.number_of_days, 3)
        self.assertEqual(expense.number_of_travel_days, 1)

    def test_update_meal_lines_full_day(self):
        """Test that meal lines are created correctly based on travel dates."""

        expense = self.env["hr.expense"].create(
            {
                "name": "Test Expense",
                "product_id": self.product.id,
                "employee_id": self.employee.id,
                "travel_begin": (
                    self.employee_tz.localize(datetime(2023, 10, 1, 0, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "travel_end": (
                    self.employee_tz.localize(datetime(2023, 10, 2, 0, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "meal_allowance_rate_id": self.rate.id,
                "company_id": self.company.id,
            }
        )
        expense._update_meal_lines()

        self.assertEqual(expense.number_of_days, 1)
        self.assertEqual(expense.number_of_travel_days, 0)

    def test_update_meal_lines(self):
        """Test that meal lines are created correctly based on travel dates."""
        expense = self.env["hr.expense"].create(
            {
                "name": "Test Expense",
                "product_id": self.product.id,
                "employee_id": self.employee.id,
                "travel_begin": self.employee_tz.localize(
                    datetime(2023, 10, 30, 8, 0, 0)
                )
                .astimezone(pytz.utc)
                .replace(tzinfo=None),
                "travel_end": self.employee_tz.localize(datetime(2023, 11, 1, 18, 0, 0))
                .astimezone(pytz.utc)
                .replace(tzinfo=None),
                "meal_allowance_rate_id": self.rate.id,
                "company_id": self.company.id,
            }
        )
        # act
        expense._update_meal_lines()

        # assert
        meal_lines = expense.meal_allowance_ids
        self.assertEqual(len(meal_lines), 3)
        self.assertEqual(meal_lines[0].date, datetime(2023, 10, 30).date())
        self.assertEqual(meal_lines[1].date, datetime(2023, 10, 31).date())
        self.assertEqual(meal_lines[2].date, datetime(2023, 11, 1).date())

        self.assertEqual(meal_lines[0].expense_for_day, 50)
        self.assertEqual(meal_lines[1].expense_for_day, 100)
        self.assertEqual(meal_lines[2].expense_for_day, 50)

        self.assertEqual(expense.number_of_days, 1)
        self.assertEqual(expense.number_of_travel_days, 2)

        # act
        meal_lines[0].breakfast_included = True
        meal_lines[1].lunch_included = True
        meal_lines[2].lunch_included = True

        # assert
        self.assertEqual(meal_lines[0].expense_for_day, 30)
        self.assertEqual(meal_lines[1].expense_for_day, 60)
        self.assertEqual(meal_lines[2].expense_for_day, 10)

    def test_total_amount_currency_less_8h(self):
        """Test that meal lines are created correctly based on travel dates."""
        expense = self.env["hr.expense"].create(
            {
                "name": "Test Expense",
                "product_id": self.product.id,
                "employee_id": self.employee.id,
                "travel_begin": self.employee_tz.localize(
                    datetime(2023, 10, 30, 8, 0, 0)
                )
                .astimezone(pytz.utc)
                .replace(tzinfo=None),
                "travel_end": self.employee_tz.localize(
                    datetime(2023, 10, 30, 16, 0, 0)
                )
                .astimezone(pytz.utc)
                .replace(tzinfo=None),
                "meal_allowance_rate_id": self.rate.id,
                "company_id": self.company.id,
            }
        )
        # act
        expense._update_meal_lines()
        # assert
        self.assertEqual(expense.total_amount_currency, 0)

    def test_total_amount_currency_more_8h(self):
        """Test that meal lines are created correctly based on travel dates."""
        expense = self.env["hr.expense"].create(
            {
                "name": "Test Expense",
                "product_id": self.product.id,
                "employee_id": self.employee.id,
                "travel_begin": (
                    self.employee_tz.localize(datetime(2023, 10, 30, 8, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "travel_end": (
                    self.employee_tz.localize(datetime(2023, 10, 30, 16, 1, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "meal_allowance_rate_id": self.rate.id,
                "company_id": self.company.id,
            }
        )
        # act
        expense._update_meal_lines()
        # assert
        self.assertEqual(expense.total_amount_currency, 50)

    def test_travel_end_must_be_after_travel_begin(self):
        start = (
            self.employee_tz.localize(datetime(2023, 10, 30, 8, 0, 0))
            .astimezone(pytz.utc)
            .replace(tzinfo=None)
        )
        with self.assertRaises(ValidationError):
            self.env["hr.expense"].create(
                {
                    "name": "Invalid Trip",
                    "product_id": self.product.id,
                    "employee_id": self.employee.id,
                    "meal_allowance_rate_id": self.rate.id,
                    "company_id": self.company.id,
                    "travel_begin": start,
                    "travel_end": start,
                }
            )

    def test_total_amount_currency_recomputed_after_meal_change(self):
        expense = self.env["hr.expense"].create(
            {
                "name": "Test Expense",
                "product_id": self.product.id,
                "employee_id": self.employee.id,
                "travel_begin": (
                    self.employee_tz.localize(datetime(2023, 10, 30, 8, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "travel_end": (
                    self.employee_tz.localize(datetime(2023, 11, 1, 18, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "meal_allowance_rate_id": self.rate.id,
                "company_id": self.company.id,
            }
        )
        expense._update_meal_lines()
        initial_amount = expense.total_amount_currency

        expense.meal_allowance_ids[0].breakfast_included = True
        self.assertLess(expense.total_amount_currency, initial_amount)

    def test_number_of_travel_days_single_line(self):
        expense = self.env["hr.expense"].create(
            {
                "name": "Test",
                "employee_id": self.employee.id,
                "meal_allowance_rate_id": self.rate.id,
                "company_id": self.company.id,
                "travel_begin": (
                    self.employee_tz.localize(datetime(2023, 10, 30, 8, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "travel_end": (
                    self.employee_tz.localize(datetime(2023, 10, 30, 20, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
            }
        )
        expense.meal_allowance_ids = [
            Command.create({"date": datetime(2023, 10, 30).date()})
        ]
        expense._compute_number_of_travel_days()
        self.assertEqual(expense.number_of_days, 0)
        self.assertEqual(expense.number_of_travel_days, 1)

    def test_number_of_travel_days_zero_duration_midnight(self):
        start = (
            self.employee_tz.localize(datetime(2023, 10, 30, 0, 0, 0))
            .astimezone(pytz.utc)
            .replace(tzinfo=None)
        )

        with self.assertRaises(ValidationError):
            self.env["hr.expense"].create(
                {
                    "name": "Zero Duration",
                    "product_id": self.product.id,
                    "employee_id": self.employee.id,
                    "meal_allowance_rate_id": self.rate.id,
                    "company_id": self.company.id,
                    "travel_begin": start,
                    "travel_end": start,
                }
            )

    def test_update_meal_lines_sets_expense_date(self):
        expense = self.env["hr.expense"].create(
            {
                "name": "Test",
                "product_id": self.product.id,
                "employee_id": self.employee.id,
                "travel_begin": (
                    self.employee_tz.localize(datetime(2023, 10, 30, 8, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "travel_end": (
                    self.employee_tz.localize(datetime(2023, 11, 1, 18, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "meal_allowance_rate_id": self.rate.id,
                "company_id": self.company.id,
            }
        )
        expense._update_meal_lines()
        self.assertEqual(expense.date, datetime(2023, 11, 1).date())

    def test_update_meal_lines_removes_old_lines(self):
        expense = self.env["hr.expense"].create(
            {
                "name": "Test Expense",
                "product_id": self.product.id,
                "employee_id": self.employee.id,
                "travel_begin": (
                    self.employee_tz.localize(datetime(2023, 10, 30, 8, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "travel_end": (
                    self.employee_tz.localize(datetime(2023, 11, 1, 18, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "meal_allowance_rate_id": self.rate.id,
                "company_id": self.company.id,
            }
        )
        expense._update_meal_lines()
        self.assertEqual(len(expense.meal_allowance_ids), 3)
        expense.travel_end = (
            self.employee_tz.localize(datetime(2023, 10, 31, 18, 0, 0))
            .astimezone(pytz.utc)
            .replace(tzinfo=None)
        )
        expense._update_meal_lines()
        self.assertEqual(len(expense.meal_allowance_ids), 2)

    def test_onchange_rate_fallback_country_only(self):
        customer = self.env["res.partner"].create(
            {
                "name": "No City Customer",
                "country_id": self.country.id,
            }
        )
        with Form(self.env["hr.expense"]) as f:
            f.product_id = self.product
            f.employee_id = self.employee
            f.travel_begin = (
                self.employee_tz.localize(datetime(2023, 10, 30, 8, 0, 0))
                .astimezone(pytz.utc)
                .replace(tzinfo=None)
            )
            f.travel_end = (
                self.employee_tz.localize(datetime(2023, 10, 31, 18, 0, 0))
                .astimezone(pytz.utc)
                .replace(tzinfo=None)
            )
            f.customer_id = customer

        self.assertTrue(f.meal_allowance_rate_id)

    def _create_meal_expense(self, name="Test"):
        expense = self.env["hr.expense"].create(
            {
                "name": name,
                "product_id": self.product.id,
                "employee_id": self.employee.id,
                "meal_allowance_rate_id": self.rate.id,
                "company_id": self.company.id,
                "travel_begin": (
                    self.employee_tz.localize(datetime(2023, 10, 30, 8, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "travel_end": (
                    self.employee_tz.localize(datetime(2023, 10, 30, 20, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
            }
        )
        expense._update_meal_lines()
        expense.flush_model()
        expense.is_meal_allowance = True
        return expense

    def _is_meal_report_ref(self, report_ref):
        """Match a report reference however ir.actions.report accepts it:
        xmlid, database id or record. A recordset must not be compared to a
        string with ``==``, Odoo warns about it and never matches."""
        if isinstance(report_ref, models.BaseModel):
            return report_ref.ids == self.meal_report.ids
        if isinstance(report_ref, int):
            return report_ref == self.meal_report.id
        return report_ref == self.meal_report_xmlid

    def _get_expense_attachments(self, expense):
        return (
            self.env["ir.attachment"]
            .sudo()
            .search(
                [
                    ("res_model", "=", "hr.expense"),
                    ("res_id", "=", expense.id),
                ]
            )
        )

    @patch("odoo.addons.base.models.ir_actions_report.IrActionsReport._render_qweb_pdf")
    def test_do_approve_generates_report(self, mock_render):
        mock_render.return_value = (b"PDF content", "application/pdf")
        expense = self._create_meal_expense()
        expense.action_submit()
        if expense.state != "approved":
            expense.action_approve()
        # Count only renders of the meal allowance report: other installed
        # modules may render additional reports during approval, which must
        # not fail this test.
        meal_report_calls = [
            call
            for call in mock_render.call_args_list
            if self._is_meal_report_ref(call.args[0])
        ]
        self.assertEqual(len(meal_report_calls), 1)
        attachments = self._get_expense_attachments(expense)
        self.assertEqual(len(attachments), 1)
        self.assertEqual(attachments.name, self.meal_report_pdf_name)

    @patch("odoo.addons.base.models.ir_actions_report.IrActionsReport._render_qweb_pdf")
    def test_reset_approval_removes_report_and_reapprove_regenerates(self, mock_render):
        mock_render.return_value = (b"PDF content", "application/pdf")
        expense = self._create_meal_expense()
        receipt = self.env["ir.attachment"].create(
            {
                "name": "receipt.png",
                "raw": b"receipt",
                "res_model": "hr.expense",
                "res_id": expense.id,
                "mimetype": "image/png",
            }
        )
        expense.action_submit()
        if expense.state != "approved":
            expense.action_approve()
        self.assertEqual(len(self._get_expense_attachments(expense)), 2)

        # The report is found again even if its file name would differ now
        expense.name = "Renamed"
        expense.action_reset()
        self.assertEqual(expense.state, "draft")
        attachments = self._get_expense_attachments(expense)
        self.assertEqual(attachments, receipt, "Only the report must be removed")
        self.assertFalse(expense.meal_allowance_attachment_id)

        expense.action_submit()
        if expense.state != "approved":
            expense.action_approve()
        attachments = self._get_expense_attachments(expense)
        self.assertEqual(attachments, receipt + expense.meal_allowance_attachment_id)
        meal_report_calls = [
            call
            for call in mock_render.call_args_list
            if self._is_meal_report_ref(call.args[0])
        ]
        self.assertEqual(len(meal_report_calls), 2)

    @patch("odoo.addons.base.models.ir_actions_report.IrActionsReport._render_qweb_pdf")
    def test_do_approve_generates_report_with_receipt(self, mock_render):
        mock_render.return_value = (b"PDF content", "application/pdf")
        expense = self._create_meal_expense()
        receipt = self.env["ir.attachment"].create(
            {
                "name": "receipt.png",
                "raw": b"receipt",
                "res_model": "hr.expense",
                "res_id": expense.id,
                "mimetype": "image/png",
            }
        )
        expense.action_submit()
        if expense.state != "approved":
            expense.action_approve()
        attachments = self._get_expense_attachments(expense)
        self.assertEqual(len(attachments), 2)
        self.assertIn(self.meal_report_pdf_name, attachments.mapped("name"))
        self.assertIn(receipt, attachments)

    def test_report_rendered_in_company_language(self):
        """The PDF goes to accounting: it uses the language of the company,
        not the one of the approving user or the employee."""
        self.env["res.lang"]._activate_lang("de_DE")
        self.company.partner_id.lang = "de_DE"
        expense = self._create_meal_expense()
        langs = []

        def render(report, report_ref, res_ids=None, data=None):
            if self._is_meal_report_ref(report_ref):
                langs.append(report.env.lang)
            return b"PDF content", "application/pdf"

        with patch.object(
            type(self.meal_report),
            "_render_qweb_pdf",
            autospec=True,
            side_effect=render,
        ):
            expense.action_submit()
            if expense.state != "approved":
                expense.action_approve()
        self.assertNotEqual(self.env.lang, "de_DE")
        self.assertEqual(langs, ["de_DE"])

    def test_copy_keeps_included_meals(self):
        expense = self._create_meal_expense()
        expense.meal_allowance_ids.breakfast_included = True
        copy = expense.copy()
        self.assertEqual(len(copy.meal_allowance_ids), 1)
        self.assertTrue(copy.meal_allowance_ids.breakfast_included)
        self.assertEqual(copy.total_amount_currency, expense.total_amount_currency)
        self.assertTrue(expense.total_amount_currency)

    def test_update_meal_lines_missing_timezone(self):
        expense = self.env["hr.expense"].create(
            {
                "name": "Test",
                "product_id": self.product.id,
                "employee_id": self.employee.id,
                "travel_begin": (
                    self.employee_tz.localize(datetime(2023, 10, 30, 8, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "travel_end": (
                    self.employee_tz.localize(datetime(2023, 10, 31, 18, 0, 0))
                    .astimezone(pytz.utc)
                    .replace(tzinfo=None)
                ),
                "meal_allowance_rate_id": self.rate.id,
                "company_id": self.company.id,
            }
        )
        expense.is_meal_allowance = True
        with (
            patch.object(type(expense.employee_id), "tz", new_callable=lambda: False),
            patch.object(type(self.env.user), "tz", new_callable=lambda: False),
        ):
            with self.assertRaises(UserError):
                expense._update_meal_lines()

    def _create_zero_expense(self, product, payment_mode="own_account"):
        expense = self.env["hr.expense"].create(
            {
                "name": "Zero expense",
                "employee_id": self.employee.id,
                "product_id": product.id,
                "payment_mode": payment_mode,
                "company_id": self.company.id,
            }
        )
        expense.total_amount_currency = 0.0
        return expense

    def _approve_and_post(self, expense):
        expense.action_submit()
        if expense.state != "approved":
            expense.action_approve()
        action = expense.action_post()
        if action:
            self.env["hr.expense.post.wizard"].with_context(**action["context"]).browse(
                action["res_id"]
            ).action_post_entry()
        # Other modules may only create a draft entry, post it to validate it
        move = expense.account_move_id
        self.assertTrue(move)
        if move.state == "draft":
            move.action_post()
        self.assertEqual(move.state, "posted")

    def test_zero_meal_allowance_employee_paid_can_be_posted(self):
        expense = self._create_zero_expense(self.product)
        self.assertTrue(expense.is_meal_allowance)
        self._approve_and_post(expense)

    def test_zero_meal_allowance_company_paid_can_be_posted(self):
        expense = self._create_zero_expense(self.product, "company_account")
        self.assertTrue(expense.is_meal_allowance)
        self._approve_and_post(expense)

    def test_zero_other_expense_cannot_be_submitted(self):
        product = self.env["product.product"].create(
            {"name": "Other expense", "can_be_expensed": True, "standard_price": 0.0}
        )
        expense = self._create_zero_expense(product)
        self.assertFalse(expense.is_meal_allowance)
        with self.assertRaisesRegex(
            ValidationError, "Only draft expenses can have a total of 0."
        ):
            expense.action_submit()

    def _to_utc(self, value):
        return (
            self.employee_tz.localize(value).astimezone(pytz.utc).replace(tzinfo=None)
        )

    def _create_meal_allowance(self, begin, end, employee=None, product=None):
        to_utc = self._to_utc

        return self.env["hr.expense"].create(
            {
                "name": "Meal allowance",
                "product_id": (product or self.product).id,
                "employee_id": (employee or self.employee).id,
                "travel_begin": to_utc(begin),
                "travel_end": to_utc(end),
                "company_id": self.company.id,
            }
        )

    def test_trip_over_midnight_overnight_stay(self):
        """Without an overnight stay a trip over midnight is paid like a one
        day trip: once if it takes more than 8 hours, for the day with the
        larger part of the absence."""
        cases = [
            # end, overnight stay, show checkbox, {day: amount}
            (datetime(2023, 10, 31, 0, 0), False, False, {30: 0}),
            (datetime(2023, 10, 31, 1, 0), False, True, {30: 0}),
            (datetime(2023, 10, 31, 6, 0), False, True, {31: 50}),
            (datetime(2023, 10, 31, 3, 0), False, True, {30: 0}),
            (datetime(2023, 10, 31, 6, 0), True, True, {30: 50, 31: 50}),
        ]
        for end, overnight_stay, show, expected in cases:
            with self.subTest(end=end, overnight_stay=overnight_stay):
                expense = self._create_meal_allowance(datetime(2023, 10, 30, 20), end)
                expense.meal_allowance_rate_id = self.rate
                expense.overnight_stay = overnight_stay
                expense._update_meal_lines()
                self.assertEqual(expense.show_overnight_stay, show)
                self.assertEqual(
                    {
                        line.date.day: line.expense_for_day
                        for line in expense.meal_allowance_ids
                    },
                    expected,
                )
                self.assertEqual(expense.number_of_days, 0)
                self.assertEqual(expense.number_of_travel_days, len(expected))
                self.assertEqual(expense.total_amount_currency, sum(expected.values()))

    def test_overnight_stay_in_form(self):
        with Form(self.env["hr.expense"]) as form:
            form.name = "Night trip"
            form.employee_id = self.employee
            form.product_id = self.product
            form.travel_begin = self._to_utc(datetime(2023, 10, 30, 20, 0))
            form.travel_end = self._to_utc(datetime(2023, 10, 31, 6, 0))
            form.meal_allowance_rate_id = self.rate
            self.assertEqual(form.total_amount_currency, 100)
            form.overnight_stay = False
            self.assertEqual(form.total_amount_currency, 50)
            self.assertEqual(form.number_of_travel_days, 1)

    def test_overlapping_meal_allowance(self):
        """Overlapping travel periods of one employee are detected both ways."""
        first = self._create_meal_allowance(
            datetime(2023, 10, 30, 8, 0), datetime(2023, 11, 1, 18, 0)
        )
        second = self._create_meal_allowance(
            datetime(2023, 11, 1, 12, 0), datetime(2023, 11, 2, 18, 0)
        )
        self.assertEqual(first.overlapping_meal_allowance_ids, second)
        self.assertEqual(second.overlapping_meal_allowance_ids, first)

        action = second.action_show_overlapping_meal_allowances()
        self.assertEqual(action["res_model"], "hr.expense")
        self.assertEqual(action["res_id"], first.id)

    def test_overlapping_meal_allowance_adjacent_periods(self):
        """A trip starting when the previous one ends is no overlap."""
        first = self._create_meal_allowance(
            datetime(2023, 10, 30, 8, 0), datetime(2023, 11, 1, 0, 0)
        )
        second = self._create_meal_allowance(
            datetime(2023, 11, 1, 0, 0), datetime(2023, 11, 2, 18, 0)
        )
        self.assertFalse(first.overlapping_meal_allowance_ids)
        self.assertFalse(second.overlapping_meal_allowance_ids)

    def test_overlapping_meal_allowance_other_employee_or_refused(self):
        """Other employees' and refused meal allowances are ignored."""
        other_employee = (
            self.env["hr.employee"].sudo().create({"name": "Other Employee"})
        )
        begin, end = datetime(2023, 10, 30, 8, 0), datetime(2023, 11, 1, 18, 0)
        expense = self._create_meal_allowance(begin, end)
        self._create_meal_allowance(begin, end, employee=other_employee)
        refused = self._create_meal_allowance(begin, end)
        self.assertEqual(expense.overlapping_meal_allowance_ids, refused)

        refused.action_submit()
        refused._do_refuse("Duplicate")
        self.assertEqual(refused.state, "refused")
        expense.invalidate_recordset(["overlapping_meal_allowance_ids"])
        self.assertFalse(expense.overlapping_meal_allowance_ids)

    def test_overlapping_meal_allowance_in_form(self):
        """The warning is computed for an unsaved expense in the form."""
        existing = self._create_meal_allowance(
            datetime(2023, 10, 30, 8, 0), datetime(2023, 11, 1, 18, 0)
        )
        with Form(self.env["hr.expense"]) as form:
            form.name = "New meal allowance"
            form.product_id = self.product
            form.employee_id = self.employee
            form.travel_begin = datetime(2023, 10, 31, 8, 0)
            form.travel_end = datetime(2023, 11, 3, 8, 0)
            self.assertEqual(form.overlapping_meal_allowance_ids[:], existing)
