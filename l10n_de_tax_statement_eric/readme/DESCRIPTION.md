This module sends the German VAT Statement (Umsatzsteuer-Voranmeldung)
of *l10n_de_tax_statement* to ELSTER with ERiC, the ELSTER Rich Client
library of the tax administration, instead of the upload of the XML
export in Mein ELSTER.

It validates the statement with ERiC and sends it on its posting with
the ELSTER certificate of the company and posts the transfer ticket and
the transmission protocol of ELSTER in the chatter.

The installation of ERiC and its configuration are described in
*L10n DE ERiC* (`l10n_de_eric`), which this module installs.
