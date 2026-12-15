- python-fints 5 requires a version of lxml that is not compatible with
  Odoo 18, the module therefore requires python-fints 4.
- Pay via FinTS: send SEPA credit transfers, e.g. the payment orders of
  `account_payment_order`, to the bank, confirmed with a TAN like the
  access.
- python-fints masks the PIN in its log by a flag of the class, also
  while sending: two FinTS requests in parallel threads of the same Odoo
  process can send the masked PIN, the bank then rejects the login and
  the provider is disconnected. This can be fixed in a fork of
  python-fints, if one becomes necessary, together with other fixes the
  module needs, e.g. a timeout for the requests, which the module sets
  itself until then.
