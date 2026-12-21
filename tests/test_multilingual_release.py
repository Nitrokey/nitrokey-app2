"""Test language resolution, compiled catalogs and stable error codes without a device."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from fido2.ctap import CtapError
from nitrokey.nk3.secrets_app import SecretsAppException, SecretsAppExceptionID
from nitrokey.trussed.updates import Warning
from PySide6.QtCore import QLocale
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QWidget

from nitrokeyapp.error_messages import localize_error, localize_update_warning
from nitrokeyapp.i18n import CATALOG_DIR, install_translations, resolve_system_language


class ReleaseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.app = QApplication.instance() or QApplication([])
        self.addCleanup(QLocale.setDefault, QLocale())

    def test_system_language_priority_and_fallback(self) -> None:
        available = {"en", "de", "es", "fr", "it", "ru"}
        for preferences, expected in (
            (["en-US", "de-DE"], "en"),
            (["pt-BR", "fr-CA", "en-GB"], "fr"),
            (["es-MX", "it-IT"], "es"),
            (["de-AT"], "de"),
            (["ru-RU"], "ru"),
            (["ja-JP"], "en"),
            ([], "en"),
        ):
            with self.subTest(preferences=preferences):
                self.assertEqual(resolve_system_language(preferences, available), expected)

    def test_all_catalogs_and_error_messages(self) -> None:
        class RenderedDifferently(CtapError):
            def __str__(self):
                return "Changed SDK diagnostic"

        cases = (
            (RenderedDifferently(CtapError.ERR.PIN_INVALID), "The FIDO2 PIN is incorrect."),
            (
                CtapError(CtapError.ERR.UV_BLOCKED),
                "User verification is blocked. Use the FIDO2 PIN if available.",
            ),
            (CtapError(CtapError.ERR.INVALID_OPTION), "The device rejected the selected option."),
            (CtapError(CtapError.ERR.PIN_BLOCKED), "The FIDO2 PIN is blocked."),
            (CtapError(CtapError.ERR.KEY_STORE_FULL), "The FIDO2 credential storage is full."),
            (
                CtapError(CtapError.ERR.INVALID_CHANNEL),
                "The FIDO2 communication channel is invalid. Reconnect the Nitrokey.",
            ),
            (
                SecretsAppException(f"{SecretsAppExceptionID.NotEnoughMemory.value:04x}", ""),
                "There is not enough space left on the device.",
            ),
            (
                SecretsAppException(f"{SecretsAppExceptionID.VerificationFailed.value:04x}", ""),
                "Verification failed. Check the PIN or code.",
            ),
        )
        paths = sorted(CATALOG_DIR.glob("nitrokey_*.ts"))
        self.assertTrue(
            {"de", "es", "fr", "it", "ru"}
            <= {path.stem.removeprefix("nitrokey_") for path in paths}
        )
        for path in paths:
            code = path.stem.removeprefix("nitrokey_")
            with self.subTest(language=code):
                with patch.dict(os.environ, {"NITROKEY_APP_LANGUAGE": code}):
                    translators = install_translations(self.app)
                if code not in {"de", "es", "fr", "it", "ru"}:
                    for translator in translators:
                        self.app.removeTranslator(translator)
                    continue
                self.assertTrue(translators)
                try:
                    catalog = ElementTree.parse(path)
                    for context in catalog.findall("context"):
                        for message in context.findall("message"):
                            source = message.findtext("source", "")
                            if message.get("numerus") == "yes":
                                continue
                            translation = message.find("translation")
                            expected = (
                                source
                                if translation.get("type") == "unfinished"
                                else translation.text
                            )
                            self.assertEqual(
                                self.app.translate(
                                    context.findtext("name", ""),
                                    source,
                                    message.findtext("comment"),
                                ),
                                expected,
                                source,
                            )
                    messages = {
                        message.findtext("source"): message.findtext("translation")
                        for message in catalog.findall("./context[name='DeviceErrors']/message")
                    }
                    with self.assertLogs("nitrokeyapp.error_messages", level="WARNING") as logs:
                        for error, english in cases:
                            self.assertEqual(localize_error(error), messages[english])
                            self.assertNotEqual(localize_error(error), english)
                        self.assertEqual(
                            localize_error(RuntimeError("Wrong channel")), "Wrong channel"
                        )
                        self.assertEqual(
                            localize_error(RuntimeError()), messages["The operation failed."]
                        )
                        self.assertEqual(
                            localize_error(RuntimeError("Wrong channel"), standalone=True),
                            messages["The operation failed: {detail}"].format(
                                detail="Wrong channel"
                            ),
                        )
                        unknown = CtapError(0xFF)
                        self.assertEqual(localize_error(unknown), str(unknown))
                        self.assertEqual(
                            localize_error(SecretsAppException("ffff", "")),
                            str(SecretsAppException("ffff", "")),
                        )
                        for warning in Warning:
                            self.assertNotEqual(localize_update_warning(warning), warning.message)
                        self.assertIn("v1.8.2", localize_update_warning(Warning.IFS_MIGRATION_V2))
                        self.assertIn("v1.3.1", localize_update_warning(Warning.MISSING_STATUS))
                        self.assertIn(
                            "https://github.com/Nitrokey/nitrokey-3-firmware/releases",
                            localize_update_warning(Warning.UPDATE_FROM_BOOTLOADER),
                        )
                    self.assertTrue(any("Changed SDK diagnostic" in log for log in logs.output))
                finally:
                    for translator in translators:
                        self.app.removeTranslator(translator)

    def test_bundled_qt_dialogs_and_regional_formats(self) -> None:
        for code, cancel in (
            ("de", "Abbrechen"),
            ("fr", "Annuler"),
            ("es", "Cancelar"),
            ("it", "Annulla"),
            ("ru", "Отмена"),
            ("en", "Cancel"),
        ):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as empty:
                with (
                    patch("nitrokeyapp.i18n.QLibraryInfo") as qt_info,
                    patch.dict(os.environ, {"NITROKEY_APP_LANGUAGE": code}),
                ):
                    qt_info.path.return_value = empty
                    translators = install_translations(self.app)
                try:
                    self.assertEqual(QLocale().language(), QLocale(code).language())
                    key = QDialogButtonBox.StandardButton.Cancel
                    box = QDialogButtonBox(key)
                    self.assertEqual(box.button(key).text().replace("&", ""), cancel)
                    box.close()
                finally:
                    for translator in reversed(translators):
                        self.app.removeTranslator(translator)

    def test_explicit_region_and_system_formatting(self) -> None:
        for code in ("fr-CA", "de-CH", "system"):
            with patch.dict(os.environ, {"NITROKEY_APP_LANGUAGE": code}):
                translators = install_translations(self.app)
            try:
                expected = QLocale.system() if code == "system" else QLocale(code)
                self.assertEqual(QLocale().name(), expected.name())
                self.assertEqual(QLocale().toString(1234.5), expected.toString(1234.5))
                self.assertEqual(QLocale().dateFormat(), expected.dateFormat())
            finally:
                for translator in reversed(translators):
                    self.app.removeTranslator(translator)

    def test_actual_pin_dialog_plural_forms(self) -> None:
        from nitrokeyapp.fido2_tab.ui import Fido2PinUi
        from nitrokeyapp.secrets_tab.ui import PinUi

        parent = QWidget()
        pin, fido = PinUi(parent), Fido2PinUi(parent)
        for code, words in {
            "de": ("Versuch", "Versuche", "Versuche"),
            "es": ("intento", "intentos", "intentos"),
            "fr": ("tentative", "tentatives", "tentatives"),
            "it": ("tentativo", "tentativi", "tentativi"),
            "ru": ("попытка", "попытки", "попыток"),
        }.items():
            with patch.dict(os.environ, {"NITROKEY_APP_LANGUAGE": code}):
                translators = install_translations(self.app)
            try:
                for n, word in zip((1, 2, 5), words, strict=True):
                    with (
                        self.subTest(code=code, count=n),
                        patch(
                            "PySide6.QtWidgets.QInputDialog.getText", return_value=("", False)
                        ) as dialog,
                    ):
                        for query in (pin.query, fido._query):
                            query(n)
                            message = dialog.call_args.args[2]
                            self.assertRegex(message, rf"{n} {word}\b")
                            self.assertNotIn("%n", message)
                            if query == pin.query and n <= 2:
                                self.assertIn("\n\n", message)
            finally:
                for translator in reversed(translators):
                    self.app.removeTranslator(translator)
        parent.close()

    def test_corrupt_catalog_not_offered(self) -> None:
        from nitrokeyapp.i18n import language_options

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / "nitrokey_de.qm").write_bytes(b"invalid")
            with patch("nitrokeyapp.i18n.CATALOG_DIR", directory):
                self.assertEqual(set(language_options()), {"system", "en"})


if __name__ == "__main__":
    unittest.main()
