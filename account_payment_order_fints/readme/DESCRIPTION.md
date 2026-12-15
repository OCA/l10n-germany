Sends the SEPA credit transfers of a payment order directly to the bank via FinTS, with the bank connection of
`account_statement_import_online_fints` (no third party service).

- The generated pain.001 goes to the bank as one order (several payments: HKCCM, one payment: HKCCS).
- Verification of Payee (VoP): the bank checks the name of every payee. If all names match, the payments are executed
  right away; otherwise the result is shown per payee, with the explanation of the bank, and the payments are only
  executed on request.
- The payments are confirmed once, in the banking app (decoupled) or with a TAN.
- On success the order is set to _File Successfully Uploaded_.

python-fints 4 has no VoP segments and python-fints 5 does not work with Odoo 18 (it requires lxml 6), so the VoP
segments of python-fints 5 (LGPL-3.0) are part of this module. The module also accepts the answer of the Volksbanks
(Atruvia) to the status poll of a confirmation in the banking app, which comes without HITAN.
