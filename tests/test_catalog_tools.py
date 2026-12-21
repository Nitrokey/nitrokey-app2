"""Regression tests for the build tools, using disposable catalogs."""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from PySide6.QtCore import QTranslator

SCRIPT = Path(__file__).resolve().parents[1] / "ci-scripts" / "update-translations.py"
spec = importlib.util.spec_from_file_location("catalog_tools", SCRIPT)
tools = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tools)


class CatalogToolsTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.path = self.directory / "nitrokey_de.ts"
        self.catalog = ET.parse(tools.DIRECTORY / self.path.name)
        self.message = self.catalog.find(".//message[source='Language']")

    def test_partial_translation_falls_back_to_english_and_strict_mode_fails(self) -> None:
        translation = self.message.find("translation")
        translation.set("type", "unfinished")
        translation.text = "Unreviewed draft"
        self.catalog.write(self.path, encoding="utf-8")
        with patch.object(tools, "DIRECTORY", self.directory):
            tools.check([self.path])
            with self.assertRaisesRegex(SystemExit, "unfinished"):
                tools.check([self.path], strict=True)
            tools.release([self.path])
        translator = QTranslator()
        self.assertTrue(translator.load(str(self.path.with_suffix(".qm"))))
        self.assertEqual(translator.translate("MainWindowActions", "Language"), "")
        self.assertEqual(
            translator.translate("MainWindowActions", "Restart App"), "App neu starten"
        )

    def test_invalid_placeholders_are_rejected(self) -> None:
        for original, translated in (
            ("Version {number}", "Version {name}"),
            ("Version {number}", "Version {number!r}"),
            ("File %1", "Datei %2"),
            ("Size %L1", "Größe %1"),
            ("Retry %n", "Versuche"),
        ):
            with self.subTest(source=original):
                self.message.find("source").text = original
                self.message.find("translation").text = translated
                self.catalog.write(self.path, encoding="utf-8")
                with self.assertRaisesRegex(SystemExit, "placeholder mismatch"):
                    tools.validate(self.path)

    def test_missing_plural_form_is_rejected(self) -> None:
        translation = self.catalog.find(".//message[@numerus='yes']/translation")
        translation.remove(translation.find("numerusform"))
        self.catalog.write(self.path, encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, "plural forms"):
            tools.check([self.path])

    def test_check_leaves_outdated_translations_untouched(self) -> None:
        self.message.find("source").text = "Obsolete language setting"
        self.catalog.write(self.path, encoding="utf-8")
        before = self.path.read_bytes()
        with self.assertRaisesRegex(SystemExit, "out of date"):
            tools.check([self.path])
        self.assertEqual(self.path.read_bytes(), before)
