In a German tax audit the auditor can ask for the accounting data on a data
carrier ("Datenträgerüberlassung", Z3 access under the GoBD). The tax office
reads it with IDEA and expects the GDPdU description standard: one CSV file
per table and an ``index.xml`` that describes the files and their columns.

This module exports the posted journal entries of a period, together with the
accounts, journals, taxes, partners and users they refer to, in that format.
The tables and columns keep their Odoo database names.
