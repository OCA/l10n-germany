1.  Create the statement and check its lines as described in *German
    VAT Statement*.
2.  Press *Post*: with this module the posting sends the statement
    to ELSTER. ERiC validates it against the rules of ELSTER first,
    errors stop the posting before anything is sent. With the
    certificate and its PIN stored on the company it sends it right
    away. Otherwise it asks for them: upload the certificate file of
    Mein ELSTER, enter its PIN and press *Send*, which posts the
    statement with them. The first transmission of a user also asks to
    read the privacy information of the tax administration, once per
    license of ERiC: again after an update of ERiC with another license.
    Without
    ERiC configured on the server, *Post* attaches the XML for the
    upload in Mein ELSTER like without this module.
3.  ELSTER returns a transfer ticket and the transmission protocol: the
    statement is *Posted* and its message in the chatter has the
    ticket, the notes of ERiC and ELSTER and the protocol. Errors of
    ERiC or ELSTER are shown and the statement stays a draft. A test
    transmission leaves it a draft as well.
4.  If the posting fails after ERiC sent the statement, e.g. as the
    worker of Odoo was stopped, ELSTER may have received it although
    the statement is still a draft. Odoo records every transmission at
    once and doesn't send a statement again while one of its
    transmissions didn't finish: the statement shows a warning. Check
    the transmission in Mein ELSTER, then mark it on the tab *ELSTER*
    of the statement: *Received* posts the statement without sending
    it, *Not Received* lets it be sent again.
