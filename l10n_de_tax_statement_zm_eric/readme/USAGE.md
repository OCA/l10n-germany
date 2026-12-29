1.  Create a German VAT Statement, which computes its ZM lines, and
    check them.
2.  *Post* sends the ZM to the BZSt along with the statement to the
    tax office, with the same certificate and PIN. ERiC validates the
    ZM before the statement is sent. The message of the posting has
    the transfer ticket and the transmission protocol of the ZM too.
3.  If ELSTER rejects the ZM, the statement stays posted and the message
    of the posting has the error: correct the cause and send the ZM with
    *Send ZM to the BZSt*.

The ZM covers the period of the statement: a month is sent as monthly ZM,
a quarter as quarterly ZM. A corrected statement sends a corrected ZM
(Meldeart 11).

The transmission of the ZM is recorded on the tab *ELSTER* like the one
of the statement: if it didn't finish, check it in Mein ELSTER and mark
it *Received*, which records the ZM as sent, or *Not Received*, which
lets it be sent again.
