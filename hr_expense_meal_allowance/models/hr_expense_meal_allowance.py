from datetime import time, timedelta

from odoo import api, fields, models
from odoo.tools import format_date


class HrExpenseMealAllowance(models.Model):
    _name = "hr.expense.meal.allowance"
    _description = "Expense Meal Allowances for a date."
    _order = "date"

    date = fields.Date(required=True)
    day = fields.Char(compute="_compute_date")
    breakfast_included = fields.Boolean(string="Breakfast included?")
    lunch_included = fields.Boolean(string="Lunch included?")
    dinner_included = fields.Boolean(string="Dinner included?")

    currency_id = fields.Many2one(
        "res.currency",
        related="hr_expense_id.currency_id",
        readonly=True,
        help="Utility field to express amount currency",
    )
    expense_for_day = fields.Monetary(
        string="Amount",
        compute="_compute_expense_for_day",
        currency_field="currency_id",
    )
    hr_expense_id = fields.Many2one("hr.expense", string="Expense", readonly=True)

    employee_id = fields.Many2one(related="hr_expense_id.employee_id")
    company_id = fields.Many2one(related="hr_expense_id.company_id")
    is_editable = fields.Boolean(
        related="hr_expense_id.is_editable",
    )

    @api.depends_context("lang")
    @api.depends("date")
    def _compute_date(self):
        for record in self:
            if record.date:
                record.day = format_date(record.env, record.date, date_format="EEEE")
            else:
                record.day = ""

    @api.depends(
        "date",
        "breakfast_included",
        "lunch_included",
        "dinner_included",
        "hr_expense_id.travel_end",
        "hr_expense_id.travel_begin",
        "hr_expense_id.overnight_stay",
        "hr_expense_id.meal_allowance_rate_id",
    )
    def _compute_expense_for_day(self):
        for record in self:
            expense = record.hr_expense_id
            period = expense._get_local_travel_period()

            expense_for_day = 0
            if record.date and period:
                local_start, local_end, first_day, last_day = period
                city = expense.meal_allowance_rate_id
                single_day = expense._get_single_allowance_day()
                if single_day:
                    # one day trip or trip over midnight without overnight stay
                    duration = expense.travel_end - expense.travel_begin
                    if record.date == single_day and duration > timedelta(hours=8):
                        expense_for_day = city.daily_rate_8h
                elif (record.date == first_day and local_start.time() != time(0)) or (
                    record.date == last_day and local_end.time() != time(0)
                ):
                    # trip start or end day
                    expense_for_day = city.daily_rate_8h
                else:
                    expense_for_day = city.daily_rate_24h

                if record.breakfast_included:
                    expense_for_day -= city.breakfast_rate
                if record.lunch_included:
                    expense_for_day -= city.lunch_rate
                if record.dinner_included:
                    expense_for_day -= city.dinner_rate

            record.expense_for_day = max(expense_for_day, 0)
