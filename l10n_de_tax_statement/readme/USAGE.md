To create a statement:

1.  Go to Invoicing \> Reporting \> German VAT Statement
2.  Create a statement and choose the year and the period, a month or a
    quarter, like in the ELSTER form. A new statement proposes the
    previous quarter if the last statement of the company is for a
    quarter, else the previous month. A period has one statement, any
    further statement of the period is a *Corrected Statement*.
3.  The statement computes its Kennzahlen from the posted journal items
    dated in the period when it is created. Kennzahl 83, the resulting
    advance payment, is computed from them. Check the lines: the amounts
    can't be changed by hand, correct the journal items, or book a
    manual journal entry with the tax grid of the Kennzahl, e.g. `39`,
    and press *Update* to compute them again. Kennzahl 83 is the sum of
    the booked taxes, but ELSTER computes the tax of the Kennzahlen
    without a tax of their own (81, 86, 89, 93) from the bases in full
    euros. With cents in such a base, the statement shows the result of
    ELSTER and the difference below Kennzahl 83. Mein ELSTER shows its
    result as well, next to the declared Kennzahl 83 as manual
    calculation.
4.  Press *Post* once the lines are right. The posting computes the
    lines again and stops if they changed since you checked them, e.g.
    because of journal items posted meanwhile. It asks first if the
    tax return lock date of the company doesn't cover the period yet.
5.  The posted statement is final and counts as declared. The posting
    attaches it as ELSTER XML: upload it in Mein ELSTER into the form of
    the Umsatzsteuer-Voranmeldung. It declares the tax bases in full
    euros, rounded half up. The XML needs the tax number, the federal
    state and the address of the company. Enter the W-IdNr. of the
    company as issued, e.g. `DE123456789-00001`: the XML declares it
    without the suffix, as ELSTER only takes `DE` and the nine digits.
    The W-IdNr. is optional, without it the XML leaves it out.
6.  A posted statement can't be changed or reset, correct it with a
    corrected statement of the period. Its posting refers to the last
    posted statement of the period in *Corrects*, empty if the period
    was declared outside of Odoo. It has the period of the statement it
    corrects: a quarter can't correct months, nor a month its quarter.
    A posted corrected statement gets the next number of its period,
    e.g. *March 2025 correction 2*, a draft is marked with *DRAFT*.

Journal items posted later into a period you already declared are not
part of any other statement, declare them with a corrected statement of
that period.

The module doesn't create the annual return (Umsatzsteuererklärung, USt
2 A), it has a form and Kennzahlen of its own, e.g. 846/847 instead of
46/47 for § 13b UStG. Take the amounts of the year by Kennzahl from the
journal items: Invoicing \> Accounting \> Journal Items, filter the
dates of the year and group the pivot view by *Tax Grids*.
