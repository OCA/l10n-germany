In Invoicing \> Configuration \> Settings \> ELSTER:

- **ELSTER HerstellerID**: the HerstellerID of the installation, see
  *Installation*. ERiC can't send without it: a transmission asks for it
  first.
- **ELSTER Test Transmission**: send the declarations with the
  Testmerker 700000004. ELSTER deletes them right after their receipt,
  they aren't declared and the record isn't marked as sent. Use it to
  test the installation and the certificate.
- **Store the ELSTER Certificate**: by default every transmission asks
  for the certificate file (`.pfx`) of Mein ELSTER and its PIN, without
  storing them in the database. With this option the file and its PIN
  are kept on the company, given here or with the first successful
  transmission, and a declaration is sent right away. Only administrators can read or replace
  them. Removing the option deletes the stored file and PIN.
- **Privacy Information**: the license of ERiC requires to inform every
  user before sending with it: the privacy notice of the tax
  administration, its general information on Articles 12 to 14 GDPR
  (Anhang 2 of `lizenz.pdf` of the installed ERiC, linked here), the
  log files of ERiC and the need of backups. Confirm having read it
  here, or the first transmission of the user asks for it. Odoo records
  the confirmation on the user with the license it was for: after an
  update of ERiC with another license every user confirms again.

Whoever has the certificate file and its PIN can send declarations in
the name of the company: keep the option off if the database, its
backups or its administrators shouldn't have them. With the option on,
both are part of every backup of the database and its filestore. A
neutralized copy of the database, e.g. a staging database or one
neutralized with `odoo-bin neutralize`, loses them and sends test cases
only.

Only users of the group *Billing Administrator* (Adviser) can send a
declaration.
