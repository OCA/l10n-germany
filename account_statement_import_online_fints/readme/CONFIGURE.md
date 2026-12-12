The PIN and the state of the FinTS connection, including the account
numbers and names provided by the bank, are stored encrypted. Generate a
key once:

    python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

and set it in the configuration file of the Odoo server:

    [options]
    fints_encryption_key = <the generated key>

or, without this option, in the environment variable
`FINTS_ENCRYPTION_KEY` of the Odoo server. Keep the key apart from the
backups of the database: a backup without the key does not reveal the
PIN. To replace the key, put the new one first and keep the old one
after it, comma separated, until the PIN is set again. Without the old
key, the PIN has to be set again and the provider connected again.

FinTS requires a product registration number, which Die Deutsche
Kreditwirtschaft assigns for free at
<https://www.fints.org/de/hersteller/produktregistrierung>. Set it once
for all providers in *Invoicing \> Configuration \> Settings*, section
*Bank & Cash*, field *FinTS*.

To configure a provider:

1.  Go to *Invoicing \> Configuration \> Journals* and open the bank
    journal, its bank account must be set.
2.  Set *Bank Feeds* to *Online* and select *FinTS* as provider.
3.  As administrator, open the provider and fill in the FinTS server
    URL of your bank, your login and your PIN. The bank code (BLZ) is
    taken from the IBAN, change it if it differs, e.g. after a merger
    of the bank.
4.  Click on *Connect*. Confirm the access with a TAN or in your
    banking app, as asked by the dialog.

To not store the PIN or the login at all, leave it empty: *Connect* and
*Pull Online Bank Statement* then ask for it and use it only for that
connection or pull, and the statements are not pulled automatically.
Always enter the same login: the confirmation of the access by the bank
belongs to it.

Only administrators can set the PIN, nobody can read it again. *Remove
PIN* deletes it, e.g. to switch to entering it on each pull. If users
other than administrators change the bank code, the server URL, the
login or the customer ID, a stored PIN is removed, the provider is
disconnected and its followers are informed, so that neither the stored
PIN nor one entered for a pull can be sent to another server unnoticed.
Do not enable the debug log of fints-oca (logger `fints`) in production:
it logs the messages exchanged with the bank, including the transactions
and the TAN, only the PIN is masked.

The transactions provided via FinTS carry no unique identifier.
Selecting FinTS as provider therefore enables *Generate Missing Import
IDs* of `account_statement_import_generate_unique_id` on the journal. It
cannot be disabled while FinTS is the provider of the journal, otherwise
pulling an overlapping period would duplicate the lines.

The available TAN methods are listed after the first connection. To use
another one than the automatically selected method, set its code as *TAN
Method* and connect again.

Some banks announce a version of a command which they reject, e.g.
version 7 of fetching the transactions with *9010 Verarbeitung nicht
möglich*. For fetching the transactions, the next lower version is
then tried and kept in *Maximum Command Versions*, e.g. `HKKAZ:6`. The
field can also be set by hand.

Check also the configuration of `account_statement_import_online` for
the schedule of the pulls. FinTS only knows dates: each pull logs in and
fetches the transactions of whole days again, the ones already imported
are skipped. A pull covering several statement periods, e.g. over
midnight or after missed pulls, logs in only once for all of them. The
default schedule pulls every hour; every few hours, e.g. every 4 hours,
is enough for most needs and logs in less often.

Some banks ask to confirm every access in their banking app. For them,
set *Wait for App Confirmation* to the minutes a pull waits for the
confirmation, and schedule the pulls when you can confirm them, e.g.
once a day, or do not store the PIN and pull manually.

While waiting, the pull keeps an Odoo worker busy. With multiple workers,
Odoo stops a scheduled pull after `limit_time_real_cron` seconds (by
default `limit_time_real`, 120 seconds) and a manual pull after
`limit_time_real` seconds. Keep the waiting time below these limits or
raise them accordingly.
