Odoo suggests no e-invoice format for the customers of a German company: an
invoice is only checked and sent as an e-invoice once somebody has chosen a
format on the customer.

With this module a customer of a company in Germany has a format without
anybody setting it, the one Odoo itself suggests for the XML export and for
Peppol:

- *XRechnung* for a German customer with a Leitweg-ID,
- *ZUGFeRD* for every other German customer,
- the format of its country for a customer abroad, a Peppol format only if
  the customer has a Peppol address (Odoo fills it from the VAT number),
- *ZUGFeRD* for every other customer: where Odoo knows no format for the
  country, the customer has no Peppol address or no country.

ZUGFeRD cannot be sent on Peppol. A customer registered there who has it
only as the suggestion is still reached with the format Odoo uses on Peppol
without a chosen one (*BIS Billing 3.0*).

Odoo embeds a Factur-X XML into the PDF of every invoice it sends, with or
without a format. Without one it does so silently: what the XML lacks (for
example the bank account of the company) is not reported, the XML is not kept
on the invoice, and the PDF only becomes a PDF/A-3 for a customer in Germany
or France. With the format the invoice is checked before it is sent, the XML
is kept on the invoice and the PDF is a PDF/A-3.

Mind what this changes for the customers who have no format chosen today, as
soon as the module is installed: their invoices are checked, and an invoice
that fails the check is not sent. For ZUGFeRD that is an invoice without a
bank account, a company without phone or email, or an invoice line without a
tax. *Send* reports the error, sending several invoices at once notes it on
the invoice, and code that sends through `account.move._generate_and_send()`
(automatic invoicing, for example) sends a pro forma PDF instead of the
invoice. Choose *no format* on a customer to send as before.
