This module implements FinTS only on top of
[fints-oca](https://pypi.org/project/fints-oca/), a fork of
[python-fints](https://github.com/raphaelm/python-fints) which runs with
the lxml version of Odoo and carries fixes for German banks until
python-fints releases them. Changes needed for a specific bank, e.g. to
work around a bank that deviates from the FinTS specification or from
the parameters it announces, do not belong in this module: propose them
as a pull request to python-fints, and to the
[fork](https://github.com/mt-software-de/python-fints) until then, so
that every user of the library benefits from them.
