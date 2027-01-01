# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
import os
import tempfile
from contextlib import contextmanager
from unittest.mock import patch

from odoo.tools import config

from odoo.addons.base.tests.common import BaseCommon

from ..models.l10n_de_eric_mixin import LIBRARY_OPTION, LICENSE_OPTION
from ..tools.eric import ERIC_GLOBAL_PRUEF_FEHLER, ERIC_OK, ERIC_SENDE, Eric, EricResult

RESPONSE = """<?xml version="1.0" encoding="UTF-8"?>
<EricBearbeiteVorgang
    xmlns="http://www.elster.de/EricXML/1.2/EricBearbeiteVorgang">
  <Erfolg/>
</EricBearbeiteVorgang>"""
SERVER_RESPONSE = """<?xml version="1.0" encoding="UTF-8"?>
<Elster xmlns="http://www.elster.de/elsterxml/schema/v11">
  <TransferHeader version="11">
    <TransferTicket>%s</TransferTicket>
    <RC><Rueckgabe><Code>0</Code>
      <Text>Daten wurden erfolgreich angenommen.</Text></Rueckgabe></RC>
  </TransferHeader>
</Elster>"""
HINT_RESPONSE = """<?xml version="1.0" encoding="UTF-8"?>
<EricBearbeiteVorgang
    xmlns="http://www.elster.de/EricXML/1.2/EricBearbeiteVorgang">
  <Hinweis>
    <Nutzdatenticket>1</Nutzdatenticket>
    <Text>Bitte die Kennzahl 83 prüfen.</Text>
  </Hinweis>
</EricBearbeiteVorgang>"""
ERROR_RESPONSE = """<?xml version="1.0" encoding="UTF-8"?>
<EricBearbeiteVorgang
    xmlns="http://www.elster.de/EricXML/1.2/EricBearbeiteVorgang">
  <FehlerRegelpruefung>
    <Nutzdatenticket>1</Nutzdatenticket>
    <Text>Die Steuernummer ist ungültig.</Text>
  </FehlerRegelpruefung>
</EricBearbeiteVorgang>"""

# Sends to the test interface of ELSTER when set, see EricTestSendCase
TEST_SEND = "L10N_DE_ERIC_TEST_SEND"
# The test certificate of ERiC, next to the library in Beispiel by default
TEST_CERTIFICATE = "L10N_DE_ERIC_TEST_CERTIFICATE"
TEST_CERTIFICATE_DEFAULT = "../Beispiel/ericdemo-python/test-softidnr-pse.pfx"
TEST_PIN = "L10N_DE_ERIC_TEST_PIN"
TEST_PIN_DEFAULT = "123456"
# The HerstellerID of the developer, ELSTER blocks the one of its examples
TEST_HERSTELLER_ID = "L10N_DE_ERIC_TEST_HERSTELLER_ID"


def _get_test_send_settings():
    """Return the library, the test certificate, its PIN and the HerstellerID
    for the test interface of ELSTER, or the reason to skip"""
    if not os.environ.get(TEST_SEND):
        return None, f"set {TEST_SEND} to send to the test interface of ELSTER"
    library = os.environ.get(LIBRARY_OPTION.upper())
    if not library:
        return None, f"set {LIBRARY_OPTION.upper()} to the path of libericapi.so"
    hersteller_id = os.environ.get(TEST_HERSTELLER_ID)
    if not hersteller_id:
        return None, f"set {TEST_HERSTELLER_ID} to your HerstellerID"
    certificate = os.environ.get(TEST_CERTIFICATE) or os.path.join(
        os.path.dirname(library), TEST_CERTIFICATE_DEFAULT
    )
    if not os.path.isfile(certificate):
        return None, f"set {TEST_CERTIFICATE} to the test certificate of ERiC"
    with open(certificate, "rb") as file:
        certificate = file.read()
    pin = os.environ.get(TEST_PIN, TEST_PIN_DEFAULT)
    return (library, certificate, pin, hersteller_id), None


TEST_SEND_SETTINGS, TEST_SEND_SKIP_REASON = _get_test_send_settings()


LICENSE = b"%PDF-1.4 Lizenz"


class EricFakeCase(BaseCommon):
    """Replace ERiC by a fake which records its calls in ``self.calls``. The
    subclasses set ``cls.record``, which sends ``declaration``."""

    declaration = None

    # the transfer ticket of a sent Datenartversion, "ab1234" by default
    fake_tickets = {}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.calls = []
        # the transmissions are recorded in a cursor of their own, which
        # shares the transaction of the test in test mode
        cls.registry.enter_test_mode(cls.cr)
        cls.addClassCleanup(cls.registry.leave_test_mode)
        # the license of ERiC, whose privacy information the users confirm
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.license_path = os.path.join(directory.name, "lizenz.pdf")
        cls._write_license(LICENSE)
        # set for the class: Odoo checks the patchers left active after a test
        cls.addClassCleanup(
            config.options.__setitem__,
            LICENSE_OPTION,
            config.options.get(LICENSE_OPTION),
        )
        config.options[LICENSE_OPTION] = cls.license_path

    @classmethod
    def _write_license(cls, content):
        with open(cls.license_path, "wb") as file:
            file.write(content)
        # another modification time for the cache of its hash
        stat = os.stat(cls.license_path)
        os.utime(cls.license_path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1))

    def _change_license(self, content):
        """Replace the license of ERiC, e.g. by an update, for this test"""
        self.addCleanup(self._write_license, LICENSE)
        self._write_license(content)

    @contextmanager
    def _fake_eric(
        self, fail=False, server_response=None, response=RESPONSE, code=None
    ):
        """``fail``: True or a function of the Datenartversion and whether it
        is sent, the failing calls return a failed Plausibilitätsprüfung.
        ``code`` makes every call fail with this error code of ERiC.
        ``server_response`` replaces the answer of ELSTER to a sending,
        ``response`` the answer of ERiC."""
        test = self

        class FakeEric:
            def process(self, xml, datenart_version, flags, **kwargs):
                test.calls.append((xml, datenart_version, flags, kwargs))
                sending = bool(flags & ERIC_SENDE)
                if code:
                    return EricResult(code, f"Fehler {code}", "", "", {})
                if fail is True or (fail and fail(datenart_version, sending)):
                    return EricResult(
                        ERIC_GLOBAL_PRUEF_FEHLER,
                        "Fehler bei der Plausibilitätsprüfung",
                        ERROR_RESPONSE,
                        "",
                        {},
                    )
                answer = ""
                if sending:
                    ticket = test.fake_tickets.get(datenart_version, "ab1234")
                    answer = (
                        SERVER_RESPONSE % ticket
                        if server_response is None
                        else server_response
                    )
                return EricResult(ERIC_OK, "", response, answer, {"1": b"%PDF-1.4"})

        @contextmanager
        def session(eric):
            yield FakeEric()

        self.calls.clear()
        with (
            patch.dict(config.options, {LIBRARY_OPTION: "/opt/libericapi.so"}),
            patch.object(Eric, "session", session),
        ):
            yield

    def _get_sent(self):
        """Return the Datenartversionen sent, in their order"""
        return [call[1] for call in self.calls if call[2] & ERIC_SENDE]

    def _send(self, action=None, **vals):
        """Send with the dialog of ``action``, the dialog of the record by
        default: saving it sends"""
        if not action:
            action = self.record._get_eric_send_action(self.declaration)
        return (
            self.env["l10n.de.eric.send"]
            .with_context(**action["context"])
            .create(
                {
                    "certificate": base64.b64encode(b"pfx"),
                    "pin": "1234",
                    "privacy_notice_read": True,
                    **vals,
                }
            )
        )

    def _store_credentials(self, certificate=b"stored", pin="4321"):
        self.record._get_eric_company().write(
            {
                "l10n_de_eric_store_certificate": True,
                "l10n_de_eric_certificate": base64.b64encode(certificate),
                "l10n_de_eric_pin": pin,
            }
        )
        self.env.user._l10n_de_eric_confirm_privacy_notice()
