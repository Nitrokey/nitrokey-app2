"""Non-destructive layout checks; no device access or worker threads."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch


class LayoutTest(unittest.TestCase):
    def setUp(self) -> None:
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PySide6 is not installed")
        self.app = QApplication.instance() or QApplication([])
        self.original_style = self.app.styleSheet()
        self.addCleanup(self.app.setStyleSheet, self.original_style)

    def test_short_language_names(self) -> None:
        from nitrokeyapp.i18n import language_options

        options = language_options()
        self.assertEqual(
            {code: options[code] for code in ("en", "de", "es", "fr", "it", "ru")},
            {
                "en": "English",
                "de": "Deutsch",
                "es": "Español",
                "fr": "Français",
                "it": "Italiano",
                "ru": "Русский",
            },
        )

    def test_combo_box_arrows_are_visible_in_both_themes(self) -> None:
        from PySide6.QtWidgets import QComboBox

        from nitrokeyapp.__main__ import _STYLESHEET_DARK, _STYLESHEET_LIGHT
        from nitrokeyapp.qt_utils_mix_in import QtUtilsMixIn

        QtUtilsMixIn.register_icon_search_path()
        for style in (_STYLESHEET_LIGHT, _STYLESHEET_DARK):
            self.app.setStyleSheet(style)
            combo = QComboBox()
            combo.resize(180, 50)
            combo.show()
            self.app.processEvents()
            image = combo.grab().toImage()
            scale = image.devicePixelRatio()
            y = int(combo.height() / 2 * scale)
            x = int((combo.width() - 13) * scale)
            radius = int(9 * scale)
            colors = [
                image.pixelColor(i, j).lightness()
                for i in range(x - radius, x + radius)
                for j in range(y - radius, y + radius)
            ]
            self.assertGreater(max(colors) - min(colors), 40)
            combo.close()

    def test_password_actions_fit_every_language(self) -> None:
        from PySide6.QtCore import QTranslator

        from nitrokeyapp.__main__ import _STYLESHEET_DARK, _STYLESHEET_LIGHT
        from nitrokeyapp.i18n import CATALOG_DIR
        from nitrokeyapp.qt_utils_mix_in import QtUtilsMixIn
        from nitrokeyapp.secrets_tab import SecretsTab

        for stylesheet in (_STYLESHEET_LIGHT, _STYLESHEET_DARK):
            self.app.setStyleSheet(stylesheet)
            for code in ("en", "de", "es", "fr", "it", "ru"):
                with self.subTest(language=code):
                    translator = QTranslator()
                    if code != "en":
                        self.assertTrue(translator.load(str(CATALOG_DIR / f"nitrokey_{code}.qm")))
                        self.app.installTranslator(translator)
                    try:
                        ui = QtUtilsMixIn.load_ui("secrets_tab.ui")
                        SecretsTab.update_password_action_sizes(SimpleNamespace(ui=ui))
                        ui.resize(940, 600)
                        ui.show()
                        self.app.processEvents()
                        buttons = (ui.btn_refresh, ui.btn_add, ui.btn_backup, ui.btn_restore)
                        self.assertTrue(all(b.width() >= b.sizeHint().width() for b in buttons))
                        widths = [b.width() for b in buttons]
                        heights = [b.height() for b in buttons]
                        self.assertLessEqual(max(widths) - min(widths), 1)
                        self.assertLessEqual(max(heights) - min(heights), 1)
                        self.assertLessEqual(abs(ui.secrets_list.width() - sum(widths[:2]) - 6), 1)
                        ui.close()
                    finally:
                        if code != "en":
                            self.app.removeTranslator(translator)

    def test_pin_visibility_actions_toggle_only_their_own_field(self) -> None:
        from PySide6.QtWidgets import QLineEdit, QWidget

        from nitrokeyapp.qt_utils_mix_in import QtUtilsMixIn
        from nitrokeyapp.settings_tab import SettingsTab

        class PinWidget(QWidget):
            field_btn = SettingsTab.field_btn
            _set_password_visibility = SettingsTab._set_password_visibility
            get_qicon = staticmethod(QtUtilsMixIn.get_qicon)

        widget = PinWidget()
        widget.ui = QtUtilsMixIn.load_ui("settings_tab.ui", widget)
        self.addCleanup(widget.close)
        widget.field_btn()
        fields = (widget.current_password, widget.new_password, widget.repeat_password)
        actions = (
            widget.action_current_password_show,
            widget.action_new_password_show,
            widget.action_repeat_password_show,
        )
        for field in fields:
            field.setEchoMode(QLineEdit.EchoMode.Password)
            field.setText("test-pin")

        for index, action in enumerate(actions):
            with self.subTest(field=index):
                action.setVisible(True)
                action.trigger()
                for other, field in enumerate(fields):
                    expected = (
                        QLineEdit.EchoMode.Normal if other == index else QLineEdit.EchoMode.Password
                    )
                    self.assertEqual(field.echoMode(), expected)
                    self.assertEqual(field.text(), "test-pin")
                action.trigger()
                self.assertTrue(
                    all(field.echoMode() == QLineEdit.EchoMode.Password for field in fields)
                )

    def test_status_wrap_and_original_timeouts(self) -> None:
        from PySide6.QtCore import Qt

        from nitrokeyapp.__main__ import _STYLESHEET_DARK
        from nitrokeyapp.information_box import InfoBox
        from nitrokeyapp.qt_utils_mix_in import QtUtilsMixIn

        self.app.setStyleSheet(_STYLESHEET_DARK)
        window = QtUtilsMixIn.load_ui("mainwindow.ui")
        info = InfoBox(
            window.information_frame,
            window.status_icon,
            window.status,
            window.device_info,
            window.pin_icon,
        )
        self.addCleanup(window.close)
        window.vertical_navigation.setFixedWidth(80)
        window.resize(1020, 660)
        window.show()
        info.set_device("Nitrokey 3: ABCDE")
        message = "Auf diesem Gerät ist keine FIDO2-PIN eingerichtet. " * 5
        info.set_error_status(message)
        self.app.processEvents()
        self.assertEqual(window.status.text(), message)
        self.assertEqual(window.status.textFormat(), Qt.TextFormat.PlainText)
        self.assertTrue(window.status.wordWrap())
        self.assertGreaterEqual(
            window.status.height(), window.status.heightForWidth(window.status.width())
        )
        self.assertGreaterEqual(window.device_info.width(), window.device_info.sizeHint().width())
        self.assertEqual(info.hide_timer.interval(), 12000)
        self.assertTrue(info.hide_timer.isActive())
        info.set_status("Ready")
        self.assertEqual(info.hide_timer.interval(), 7000)
        self.assertTrue(info.hide_timer.isActive())
        info.set_touch_status()
        self.assertEqual(info.hide_timer.interval(), 15000)
        info.hide_timer.stop()
        info.hide_status()
        self.assertEqual(window.status.text(), "")
        self.assertEqual(window.status.toolTip(), "")

    def test_job_message_keeps_diagnostics_in_log(self) -> None:
        from nitrokeyapp.worker import Job

        common = SimpleNamespace(info=SimpleNamespace(error=Mock()))
        job = Job(common)
        with patch("nitrokeyapp.worker.logger") as logger:
            job.trigger_error("Example error")
            common.info.error.emit.assert_called_once_with("Example error")
            logger.error.assert_called_once_with("Job failed: Example error")
        common.info.error.reset_mock()
        with patch("nitrokeyapp.worker.logger") as logger:
            exc = RuntimeError("Example exception")
            job.trigger_exception(exc)
            common.info.error.emit.assert_called_once_with(
                "The operation failed: Example exception"
            )
            logger.error.assert_called_once_with("Job raised: Example exception", exc_info=exc)


if __name__ == "__main__":
    unittest.main()
