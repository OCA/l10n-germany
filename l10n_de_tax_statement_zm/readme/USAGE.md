To use this module, you need to:

1.  Go to Invoicing \> Reporting \> VAT & EC Sales List and create a
    statement. Like its Kennzahlen, the statement computes the
    Zusammenfassende Meldung from the journal items of
    Kennzahl 41 (products) and 21 (services) of its period, by partner,
    when it is created and when you press *Update*.
2.  Check the ZM lines along with the lines of the statement.
3.  Press *Post*: it checks the VAT numbers and the countries of the
    ZM lines and attaches the ZM as CSV file next to the XML of the
    statement. Upload it in Mein ELSTER, which forwards it to the BZSt.
    Products and services of the same partner are separate lines in that
    file. A VAT number of Northern Ireland (XI) is accepted for
    deliveries of goods only, services to Northern Ireland aren't part
    of the ZM. Without ZM lines the statement attaches no ZM.
4.  A corrected statement contains the corrected ZM as well, with all
    lines of the period, not only the changed ones. The lines of the
    corrected statement which are gone, e.g. after a credit note or for a
    wrong VAT number, are declared with 0. A corrected statement without
    ZM lines contains such a ZM as well.
