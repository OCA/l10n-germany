This module connects Odoo to ELSTER with ERiC, the ELSTER Rich Client
library of the German tax administration. It is the base of the modules
which send declarations with it, e.g. *L10n DE Tax Statement ERiC* for
the Umsatzsteuer-Voranmeldung.

It provides:

- the loading of ERiC, configured on the Odoo server, and its
  validation, sending and printing of a declaration;
- the ELSTER HerstellerID, the test transmissions and the certificate
  of Mein ELSTER with its PIN, stored on the company on request;
- the privacy information the license of ERiC requires, confirmed by
  every user before the first transmission;
- the dialog which asks for the certificate and its PIN, and the record
  of every transmission which keeps a declaration from being sent twice
  when the transaction which sent it fails.

ERiC isn't part of this module: its license doesn't allow to pass it on,
see *Installation*.
