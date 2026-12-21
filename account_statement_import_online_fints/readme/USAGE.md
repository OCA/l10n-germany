The statements are pulled by the scheduled action of
`account_statement_import_online`, or manually with *Pull Online Bank
Statement* on the provider or the journal. The scheduled action only
pulls connected providers with a stored PIN and login.

On a manual pull of a provider without a stored PIN or login, the pull
dialog asks for it. It is only used for this pull and not stored.

When the bank asks to confirm the access during a manual pull, the pull
dialog shows the request: enter the TAN or confirm the access in your
banking app, the pull then continues. When the bank rejects the TAN, e.g.
a mistyped one, it ends the connection: pull, or connect, again.

When the bank asks to confirm the access during a scheduled pull, the
provider switches to *Confirmation Required* and its followers get a
message. Click on *Connect* or pull manually and confirm the access,
until then no statements are pulled automatically.

When the bank rejects the login, e.g. because the PIN was changed, the
provider is disconnected and its followers get a message: no further
login is tried, as it could lock the online access. Set the correct PIN
and click on *Connect* again. A PIN or login entered in the pull dialog
is not stored, a rejected one leaves the provider connected.
