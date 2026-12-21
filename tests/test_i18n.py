"""Non-destructive checks for the German translations and language preference."""

import ast
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1] / "nitrokeyapp"
CATALOG = ROOT / "ui" / "i18n" / "nitrokey_de.ts"


class CatalogTest(unittest.TestCase):
    def test_contexts_and_source_references(self) -> None:
        tree = ElementTree.parse(CATALOG)
        contexts = {
            ctx.findtext("name")
            for ctx in tree.findall("context")
            if ctx.find("message[source='Passwords']") is not None
        }
        self.assertTrue({"Passwords", "Settings"} <= contexts)
        for message in tree.findall("./context/message"):
            self.assertTrue(message.findall("location"), message.findtext("source"))
            for location in message.findall("location"):
                self.assertTrue((CATALOG.parent / location.get("filename")).is_file())

    def test_loaded_ui_messages_are_catalogued(self) -> None:
        catalog = ElementTree.parse(CATALOG)
        for name in (
            "error_dialog",
            "mainwindow",
            "overview_tab",
            "secrets_tab",
            "settings_tab",
            "welcome_tab",
        ):
            ui = ElementTree.parse(ROOT / "ui" / f"{name}.ui")
            context = ui.findtext("class")
            translations = {
                message.findtext("source")
                for message in catalog.findall(f"./context[name='{context}']/message")
            }
            sources = {
                text.text for text in ui.iter("string") if text.get("notr") != "true" and text.text
            }
            self.assertEqual(sources, translations, name)

    def test_protocol_names_are_not_translatable(self) -> None:
        ui = ElementTree.parse(ROOT / "ui" / "secrets_tab.ui")
        combo = ui.find(".//widget[@name='select_algorithm']")
        self.assertIsNotNone(combo)
        for text in combo.iter("string"):
            self.assertEqual(text.get("notr"), "true")

    def test_password_widget_names_do_not_shadow_methods(self) -> None:
        source = ROOT / "secrets_tab" / "__init__.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        tab = next(
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name == "SecretsTab"
        )
        methods = {
            node.name
            for node in tab.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        ui = ElementTree.parse(ROOT / "ui" / "secrets_tab.ui")
        widget_names = {widget.get("name") for widget in ui.iter("widget")}
        self.assertFalse(methods & widget_names)


class QtTranslationTest(unittest.TestCase):
    def test_german_catalog_language_preference_and_selector(self) -> None:
        try:
            from PySide6.QtCore import QLocale, QSettings
            from PySide6.QtWidgets import QApplication, QComboBox, QMainWindow, QPushButton, QWidget
        except ImportError:
            self.skipTest("PySide6 is not installed")
        from nitrokeyapp.i18n import (
            install_translations,
            preferred_language,
            save_language,
            translate,
        )
        from nitrokeyapp.qt_utils_mix_in import QtUtilsMixIn

        app = QApplication.instance() or QApplication([])
        self.addCleanup(QLocale.setDefault, QLocale())
        with tempfile.TemporaryDirectory() as tmp:
            settings = QSettings(str(Path(tmp) / "settings.ini"), QSettings.Format.IniFormat)
            self.assertEqual(preferred_language(settings), "system")
            self.assertTrue(save_language("de", settings))
            self.assertEqual(preferred_language(settings), "de")
            self.assertFalse(save_language("unknown-language", settings))
            with patch("nitrokeyapp.i18n.language_settings", return_value=settings):
                with patch.dict("os.environ", {"NITROKEY_APP_LANGUAGE": ""}):
                    translators = install_translations(app)
                self.assertTrue(translators, "German catalog could not be loaded")
                try:
                    self.assertEqual(translate("MainWindowActions", "Language"), "Sprache")
                    self.assertEqual(translate("Passwords", "Passwords"), "Passwörter")
                    self.assertEqual(translate("Unknown", "Language"), "Language")

                    # Use the same UI loader and bound methods as SecretsTab,
                    # without starting device workers or accessing a real Nitrokey.
                    from nitrokeyapp.secrets_tab import SecretsTab

                    class SelectorWidget(QWidget):
                        setup_algorithm_selector = SecretsTab.setup_algorithm_selector
                        _select_algorithm_by_id = SecretsTab._select_algorithm_by_id

                    selector = SelectorWidget()
                    selector.ui = QtUtilsMixIn.load_ui("secrets_tab.ui", selector)
                    self.assertIs(selector.ui, selector)
                    self.assertEqual(
                        selector.findChild(QPushButton, "btn_save").text(), "Speichern"
                    )
                    combo = selector.findChild(QComboBox, "select_algorithm")
                    self.assertEqual(combo.itemText(0), "Password only")
                    self.assertTrue(callable(selector._select_algorithm_by_id))
                    selector.setup_algorithm_selector()
                    self.assertEqual(combo.itemText(0), "Nur Passwort")
                    self.assertEqual(combo.itemData(0), "Password only")
                    selector._select_algorithm_by_id("TOTP")
                    self.assertEqual(combo.currentData(), "TOTP")
                    combo.setMaxCount(3)
                    combo.setMaxCount(4)
                    combo.addItem("HMAC", "HMAC")
                    selector._select_algorithm_by_id("HMAC")
                    self.assertEqual(combo.currentData(), "HMAC")
                    selector._select_algorithm_by_id("Password only")
                    self.assertEqual(combo.currentData(), "Password only")

                    # Exercise the menu without starting USB monitoring or device workers.
                    from nitrokeyapp.gui import GUI

                    class MenuWindow(QMainWindow):
                        setup_language_menu = GUI.setup_language_menu
                        change_language = GUI.change_language

                    window = MenuWindow()
                    window.request_language_restart = Mock()
                    window.setup_language_menu()
                    self.assertEqual(window.language_menu.title(), "Sprache")
                    actions = {
                        action.data(): action for action in window.language_actions.actions()
                    }
                    self.assertTrue(actions["de"].isChecked())
                    with patch("nitrokeyapp.gui.QtWidgets.QMessageBox") as message:
                        dialog = message.return_value
                        restart_button = dialog.addButton.return_value
                        dialog.clickedButton.return_value = None
                        actions["en"].trigger()
                        dialog.addButton.assert_called_once_with(
                            "App neu starten", message.ButtonRole.AcceptRole
                        )
                        window.request_language_restart.assert_not_called()
                        self.assertEqual(preferred_language(settings), "en")
                        # The pending language can be selected again to restart.
                        dialog.clickedButton.return_value = restart_button
                        actions["en"].trigger()
                        window.request_language_restart.assert_called_once_with()
                    self.assertEqual(preferred_language(settings), "en")
                    self.assertTrue(actions["en"].isChecked())
                    self.assertEqual(
                        translate("MainWindowActions", "Language"), "Sprache"
                    )  # restart is required
                finally:
                    for translator in translators:
                        app.removeTranslator(translator)
                self.assertTrue(save_language("de", settings))
                with patch.dict("os.environ", {"NITROKEY_APP_LANGUAGE": "en"}):
                    self.assertEqual(install_translations(app), [])
                self.assertTrue(save_language("en", settings))
                self.assertEqual(preferred_language(settings), "en")
                self.assertEqual(translate("Passwords", "Passwords"), "Passwords")


if __name__ == "__main__":
    unittest.main()
