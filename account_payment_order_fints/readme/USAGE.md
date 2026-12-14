1.  Create the payment order as usual, confirm it and generate the payment file.
2.  Click on _Send via FinTS_ (accounting managers only).
3.  If the bank reports a mismatch of payee names, check them and either _Execute Anyway_ or _Cancel_ and correct the
    bank accounts.
4.  Confirm the payments in the banking app right away: the request waits up to 75 seconds for it. If it takes longer,
    click on _I Confirmed in the App_ after confirming.

If the confirmation dialog was closed without confirming, check the online banking, then _Reset FinTS_ to send the order
again.

Transfers are sent for execution as soon as possible: the requested execution date of the payment file is replaced by
1999-01-01, as the banks require for transfers which are not scheduled.
