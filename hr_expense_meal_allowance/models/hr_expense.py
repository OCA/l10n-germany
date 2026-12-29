from datetime import date, datetime, time, timedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.safe_eval import safe_eval
from odoo.tools.safe_eval import time as safe_eval_time


class HrExpense(models.Model):
    _inherit = "hr.expense"

    travel_begin = fields.Datetime(tracking=True)
    travel_end = fields.Datetime(tracking=True)
    customer_id = fields.Many2one("res.partner")
    meal_allowance_rate_id = fields.Many2one(
        "hr.expense.meal.allowance.rate",
        string="Rate",
        domain="['|', ('expire_on', '=', False),('expire_on', '>=', travel_end)]",
    )

    number_of_days = fields.Integer(
        "Whole Days", compute="_compute_number_of_travel_days"
    )
    number_of_travel_days = fields.Integer(
        "Travel Days", compute="_compute_number_of_travel_days"
    )
    meal_allowance_ids = fields.One2many(
        "hr.expense.meal.allowance",
        "hr_expense_id",
        string="Included Meals",
        copy=True,
    )
    meal_allowance_attachment_id = fields.Many2one(
        "ir.attachment",
        string="Meal Allowance PDF",
        copy=False,
        readonly=True,
        help="Report generated when the expense was approved.",
    )
    overnight_stay = fields.Boolean(
        default=True,
        tracking=True,
        help="Only relevant for trips over two calendar days. With an overnight "
        "stay, both days are paid as arrival and departure day. Without, the "
        "trip is paid like a one day trip: once, if it takes more than 8 hours, "
        "for the day with the larger part of the absence.",
    )
    show_overnight_stay = fields.Boolean(compute="_compute_number_of_travel_days")
    is_meal_allowance = fields.Boolean(compute="_compute_meal_allowance_tag")
    overlapping_meal_allowance_ids = fields.Many2many(
        "hr.expense",
        compute="_compute_overlapping_meal_allowance_ids",
        help="Other meal allowances of the same employee whose travel period "
        "overlaps with the travel period of this expense.",
    )  # Used to trigger a warning

    @api.onchange("product_id")
    def _compute_meal_allowance_tag(self):
        meal_allowance_tag = self.env.ref(
            "hr_expense_meal_allowance.product_tag_meal_allowance", False
        )
        for record in self:
            record.is_meal_allowance = record.meal_allowance_ids or (
                meal_allowance_tag
                and meal_allowance_tag in record.product_id.product_tag_ids
            )

    # The decorator must be repeated: Odoo only registers a constraint when the
    # overriding method itself carries it.
    @api.constrains("state", "approval_state", "total_amount", "total_amount_currency")
    def _check_non_zero(self):
        """Allow meal allowances with a total of 0 beyond the draft state.

        A meal allowance can be fully reduced by provided meals and still has
        to be submitted, approved and posted. Other expenses keep the core
        restriction that only draft expenses can have a total of 0.
        """
        return super(
            HrExpense, self.filtered(lambda expense: not expense.is_meal_allowance)
        )._check_non_zero()

    @api.depends(
        "employee_id", "travel_begin", "travel_end", "product_id", "meal_allowance_ids"
    )
    def _compute_overlapping_meal_allowance_ids(self):
        """Find other meal allowances of the employee in the same travel period.

        Two travel periods overlap when one begins before the other ends.
        Refused expenses are ignored, they are not paid out.
        """
        for record in self:
            if not (
                record.is_meal_allowance
                and record.employee_id
                and record.travel_begin
                and record.travel_end
            ):
                record.overlapping_meal_allowance_ids = False
                continue
            domain = [
                ("employee_id", "=", record.employee_id.id),
                ("state", "!=", "refused"),
                ("travel_begin", "<", record.travel_end),
                ("travel_end", ">", record.travel_begin),
            ]
            if record._origin.id:
                domain.append(("id", "!=", record._origin.id))
            record.overlapping_meal_allowance_ids = self.search(domain).filtered(
                "is_meal_allowance"
            )

    def action_show_overlapping_meal_allowances(self):
        self.ensure_one()
        return self.overlapping_meal_allowance_ids._get_records_action(
            name=self.env._(
                "Meal allowances overlapping with %(expense)s", expense=self.name
            ),
        )

    @api.constrains("travel_begin", "travel_end")
    def _check_travel_dates(self):
        for record in self:
            if (
                record.travel_begin
                and record.travel_end
                and record.travel_end <= record.travel_begin
            ):
                raise ValidationError(
                    self.env._("Travel end must be later than travel begin.")
                )

    def _get_local_travel_period(self):
        """Return begin, end, first day and last day of the trip in the
        timezone of the employee, or False without a valid travel period.

        A trip ending at 00:00 ends with the day before.
        """
        self.ensure_one()
        if not self.travel_begin or not self.travel_end:
            return False
        # always use the timezone of the employee
        timezone = self.employee_id.tz or self.env.user.tz
        if not timezone:
            raise UserError(self.env._("Please set a timezone in user settings"))
        record = self.with_context(tz=timezone)
        local_start = fields.Datetime.context_timestamp(record, self.travel_begin)
        local_end = fields.Datetime.context_timestamp(record, self.travel_end)
        if local_end < local_start:
            return False
        first_day = local_start.date()
        last_day = local_end.date()
        if local_end.time() == time(0) and last_day > first_day:
            last_day -= timedelta(days=1)
        return local_start, local_end, first_day, last_day

    def _is_two_day_trip(self):
        """Only for trips over two calendar days an overnight stay is unclear."""
        period = self._get_local_travel_period()
        return bool(period) and (period[3] - period[2]).days == 1

    def _get_single_allowance_day(self):
        """Return the day a trip without overnight stay is paid for.

        Such a trip gets at most one allowance, if it takes more than 8 hours.
        This is a trip within one calendar day (unless it covers the whole
        day) or a trip over midnight without overnight stay. The latter is
        paid for the day with the larger part of the absence.
        Returns False for all other trips.
        """
        period = self._get_local_travel_period()
        if not period:
            return False
        local_start, local_end, first_day, last_day = period
        if first_day == last_day:
            whole_day = local_start.time() == time(0) and local_end.time() == time(0)
            return False if whole_day else first_day
        if self.overnight_stay or (last_day - first_day).days != 1:
            return False
        # wall clock times, the allowance follows the calendar day
        midnight = datetime.combine(last_day, time(0))
        before_midnight = midnight - local_start.replace(tzinfo=None)
        after_midnight = local_end.replace(tzinfo=None) - midnight
        return last_day if after_midnight > before_midnight else first_day

    def _get_number_of_days(self):
        self.ensure_one()
        period = self._get_local_travel_period()
        if not period:
            return 0, 0
        local_start, local_end, start_date, end_date = period

        if self._get_single_allowance_day():
            return 0, 1
        if start_date == end_date:
            return 1, 0

        span_days = (end_date - start_date).days + 1
        travel_days = 1 if local_start.time() != time(0) else 0
        if local_end.time() != time(0):
            travel_days += 1
        full_days = max(span_days - travel_days, 0)
        return full_days, travel_days

    @api.depends("travel_begin", "travel_end", "overnight_stay")
    def _compute_number_of_travel_days(self):
        for record in self:
            full_days, travel_days = record._get_number_of_days()
            record.number_of_days = full_days
            record.number_of_travel_days = travel_days
            record.show_overnight_stay = record._is_two_day_trip()

    @api.depends("is_meal_allowance", "meal_allowance_rate_id")
    def _compute_currency_id(self):
        res = super()._compute_currency_id()
        for expense in self:
            if expense.is_meal_allowance and expense.state in {"draft", "submitted"}:
                expense.currency_id = (
                    expense.meal_allowance_rate_id.currency_id
                    or expense.company_currency_id
                )
        return res

    @api.onchange("travel_begin", "travel_end", "customer_id", "overnight_stay")
    def _update_meal_lines(self):
        for record in self:
            if (
                not record.travel_begin
                or not record.travel_end
                or not record.is_meal_allowance
            ):
                record.meal_allowance_ids.unlink()
                continue

            if record.travel_end:
                record.date = record.travel_end.date()

            if record.is_meal_allowance:
                # create a line for each day in the timezone of the employee
                # if the end date is at 00:00, the last day does not count
                full_days, travel_days = record._get_number_of_days()
                local_start_date = (
                    record._get_single_allowance_day()
                    or record._get_local_travel_period()[2]
                )
                date_range = [
                    local_start_date + timedelta(n)
                    for n in range(full_days + travel_days)
                ]

                # Map existing lines by date
                existing_lines_by_date = {
                    line.date: line for line in record.meal_allowance_ids
                }

                # Prepare new lines, preserving values for overlapping dates
                new_entries = []
                for date_ds in date_range:
                    existing_line = existing_lines_by_date.get(date_ds)
                    if existing_line:
                        new_entries.append(Command.link(existing_line.id))
                    else:
                        new_entries.append(
                            Command.create(
                                {
                                    "date": date_ds,
                                    "hr_expense_id": record.id,
                                }
                            )
                        )

                # Remove all old lines and recreate
                for unlink in record.meal_allowance_ids.filtered(
                    lambda allowance, date_range=date_range: allowance.date
                    not in date_range
                ):
                    new_entries.append(Command.unlink(unlink.id))
                record.meal_allowance_ids = new_entries

    @api.depends(
        "meal_allowance_ids",
        "meal_allowance_ids.expense_for_day",
        "meal_allowance_rate_id",
    )
    def _compute_total_amount_currency(self):
        res = super(
            HrExpense, self.filtered(lambda x: not x.is_meal_allowance)
        )._compute_total_amount_currency()

        for expense in self.filtered(lambda x: x.is_meal_allowance):
            price = sum(map(lambda x: x.expense_for_day, expense.meal_allowance_ids))
            expense.total_amount_currency = price
            if expense.meal_allowance_rate_id.currency_id:
                expense.currency_id = expense.meal_allowance_rate_id.currency_id
            expense._inverse_total_amount_currency()

        return res

    @api.onchange("customer_id", "travel_end")
    def _onchange_recalculate_meal_allowance_rate_id(self):
        for record in self:
            rates = []

            if (
                record.customer_id.city
                and record.customer_id.country_id
                and record.travel_end
            ):
                rates = self.env["hr.expense.meal.allowance.rate"].search(
                    [
                        ("country_id", "=", record.customer_id.country_id.id),
                        ("city_name", "=", record.customer_id.city),
                        "|",
                        ("expire_on", "=", False),
                        ("expire_on", ">=", record.travel_end.date()),
                    ],
                )

            if not rates and record.customer_id.country_id and record.travel_end:
                rates = self.env["hr.expense.meal.allowance.rate"].search(
                    [
                        ("country_id", "=", record.customer_id.country_id.id),
                        ("city_name", "=", ""),
                        "|",
                        ("expire_on", "=", False),
                        ("expire_on", ">=", record.travel_end.date()),
                    ],
                )
            rates = sorted(
                rates,
                key=lambda r: (r.expire_on is None, r.expire_on or date.max),
            )

            record.meal_allowance_rate_id = rates[0] if rates else False

    def _do_approve(self, check=True):
        """Override to auto-generate the meal allowance PDF on approval."""
        expenses_to_process = self.filtered(lambda e: e.state in ("submitted", "draft"))
        res = super()._do_approve(check=check)
        expenses_to_process.filtered(
            lambda e: e.state == "approved"
        )._generate_expense_pdf_attachment()

        return res

    def _do_reset_approval(self):
        """Override to drop the meal allowance PDF of the withdrawn approval."""
        self._remove_expense_pdf_attachment()
        return super()._do_reset_approval()

    def _get_meal_allowance_report(self):
        return self.env.ref(
            "hr_expense_meal_allowance.action_report_hr_expense_meal_allowance"
        ).sudo()

    def _get_meal_allowance_report_filename(self, report):
        """Return the file name of the meal allowance PDF of this expense.

        Mirrors how the report controller names a printed report: the
        ``print_report_name`` expression, if any, without extension.
        """
        self.ensure_one()
        if report.print_report_name:
            name = safe_eval(
                report.print_report_name, {"object": self, "time": safe_eval_time}
            )
        else:
            name = self.name.replace("/", "_")
        return f"{name}.pdf"

    def _generate_expense_pdf_attachment(self):
        """Render the meal allowance report as PDF and attach it to the expense.

        Runs once per approval (see ``_do_approve``). The PDF is rendered in
        the language of the company, as it ends up in the accounting entry.
        The attachment is remembered on the expense, so that it can be removed
        when the approval is reset, see ``_remove_expense_pdf_attachment``.
        """
        # This method is the only writer of the attachment: a "Save as
        # Attachment Prefix" configured on the report must not add a second one.
        report = self._get_meal_allowance_report().with_context(
            report_pdf_no_attachment=True
        )
        for expense in self.filtered("is_meal_allowance"):
            lang = expense.company_id.partner_id.lang or self.env.lang
            pdf_content, _mime = report.with_context(lang=lang)._render_qweb_pdf(
                report, expense.ids
            )
            # sudo: core forbids adding attachments to an approved expense
            expense.sudo().meal_allowance_attachment_id = (
                self.env["ir.attachment"]
                .sudo()
                .create(
                    {
                        "name": expense._get_meal_allowance_report_filename(report),
                        "raw": pdf_content,
                        "res_model": "hr.expense",
                        "res_id": expense.id,
                        "mimetype": "application/pdf",
                    }
                )
            )

    def _remove_expense_pdf_attachment(self):
        """Remove the meal allowance PDF of the withdrawn approval.

        Once the approval is reset the expense can be changed and approved
        again, which generates a fresh PDF. The old one would otherwise stay
        on the expense and be carried along with the other receipts into
        the accounting entry of the new approval.
        """
        self.sudo().meal_allowance_attachment_id.unlink()
