# Copyright 2026 Agent ERP GmbH
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
{
    "name": "Payment Orders via FinTS",
    "summary": "Send SEPA credit transfers of payment orders to the bank via "
    "FinTS, with Verification of Payee",
    "version": "18.0.1.0.0",
    "category": "Accounting/Payment",
    "website": "https://github.com/OCA/l10n-germany",
    "author": "Agent ERP GmbH, Odoo Community Association (OCA)",
    "license": "AGPL-3",
    "external_dependencies": {"python": ["fints>=4.2.4,<5"]},
    "depends": [
        "account_banking_sepa_credit_transfer",
        "account_statement_import_online_fints",
    ],
    "data": [
        "security/ir.model.access.csv",
        "wizards/account_payment_order_fints_wizard.xml",
        "views/account_payment_order.xml",
    ],
}
