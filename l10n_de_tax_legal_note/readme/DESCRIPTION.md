An invoice without German VAT must say why, for example with
*Steuerschuldnerschaft des Leistungsempfängers* (sections 14 and 14a UStG). The
taxes of the German charts of accounts have no such texts, so they have to be
entered again for every company.

This module fills the *Legal Notes* of these taxes in SKR03 and SKR04:

- intra-Community supplies, including new vehicles
- exports
- services to businesses in other EU member states
- intra-Community triangular transactions
- domestic reverse charge for construction services and mobile devices

The notes are in German and English. The module also makes the field translatable,
as it is from Odoo 19.0 on, so invoices print them in the language of the customer.

Companies that already use one of the charts get the notes when the module is
installed. Notes you have written yourself are kept.

The tax *0% C EXEMPT* gets no note, because small businesses and other
exemptions need different texts.
