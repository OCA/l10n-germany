# Copyright 2026 Agent ERP GmbH
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
#
# Segments of the Verification of Payee (VoP) for python-fints < 5.
#
# Taken from python-fints 5.0.1 (fints/segments/auth.py, fints/formals.py),
# Copyright the python-fints authors, LGPL-3.0-or-later
# (https://github.com/raphaelm/python-fints). python-fints 5 requires
# lxml>=6.0.2, which does not work with Odoo 18, and Python 3.11. Once
# python-fints 5 can be used, these classes are taken from there (see the
# imports below).
"""Verification of Payee segments (HKVPP, HIVPP, HKVPA)"""

try:  # python-fints >= 5
    from fints.formals import EVPE  # noqa: F401
    from fints.segments.auth import HIVPP1, HKVPA1, HKVPP1, PSRD1  # noqa: F401
except ImportError:
    from fints.fields import DataElementField, DataElementGroupField
    from fints.formals import ChallengeValidUntil, DataElementGroup
    from fints.segments.base import FinTS3Segment

    class EVPE(DataElementGroup):
        """Ergebnis VOP-Prüfung Einzeltransaktion"""

        recipient_IBAN = DataElementField(
            type="an", max_length=34, required=False, _d="IBAN Empfänger"
        )
        info_IBAN = DataElementField(
            type="an", max_length=140, required=False, _d="IBAN-Zusatzinformationen"
        )
        close_match_name = DataElementField(
            type="an", max_length=140, required=False, _d="Abweichender Empfängername"
        )
        other_identification = DataElementField(
            type="an",
            max_length=256,
            required=False,
            _d="Anderes Identifikationmerkmal",
        )
        # RCVC, RVMC, RVNM, RVNA, PDNG
        result = DataElementField(
            type="code", length=4, required=False, _d="VOP-Prüfergebnis"
        )
        na_reason = DataElementField(
            type="an", max_length=256, required=False, _d="Grund RVNA"
        )

    class PSRD1(DataElementGroup):
        """Unterstützte Payment Status Reports"""

        psrd = DataElementField(
            type="an",
            max_length=256,
            required=True,
            _d="Payment Status Report Descriptor",
            max_count=99,
        )

    class HKVPP1(FinTS3Segment):
        """Namensabgleich Prüfauftrag, version 1"""

        supported_reports = DataElementGroupField(
            type=PSRD1, required=True, _d="Unterstützte Payment Status Reports"
        )
        polling_id = DataElementField(type="bin", required=False, _d="Polling-ID")
        max_queries = DataElementField(
            type="num", max_length=4, required=False, _d="Maximale Anzahl Einträge"
        )
        aufsetzpunkt = DataElementField(
            type="an", max_length=35, required=False, _d="Aufsetzpunkt"
        )

    class HIVPP1(FinTS3Segment):
        """Namensabgleich Prüfergebnis, version 1"""

        vop_id = DataElementField(type="bin", required=False, _d="VOP-ID")
        vop_id_valid_until = DataElementGroupField(
            type=ChallengeValidUntil, required=False, _d="VOP-ID gültig bis"
        )
        polling_id = DataElementField(type="bin", required=False, _d="Polling-ID")
        payment_status_report_descriptor = DataElementField(
            type="an",
            max_length=256,
            required=False,
            _d="Payment Status Report Descriptor",
        )
        payment_status_report = DataElementField(
            type="bin", required=False, _d="Payment Status Report"
        )
        vop_single_result = DataElementGroupField(
            type=EVPE, required=False, _d="Ergebnis VOP-Prüfung Einzeltransaktion"
        )
        manual_authorization_notice = DataElementField(
            type="an",
            max_length=65535,
            required=False,
            _d="Aufklärungstext Autorisierung trotz Abweichung",
        )
        wait_for_seconds = DataElementField(
            type="num",
            length=1,
            required=False,
            _d="Wartezeit vor nächster Abfrage",
        )

    class HKVPA1(FinTS3Segment):
        """Namensabgleich Ausführungsauftrag, version 1"""

        vop_id = DataElementField(type="bin", required=False, _d="VOP-ID")
