"""Exercise a full Qt language change and relaunch without touching hardware."""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def run_probe(directory: Path) -> None:
    from PySide6.QtCore import QSettings, QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox

    from nitrokeyapp import __main__ as main
    from nitrokeyapp.gui import GUI
    from nitrokeyapp.restart import LANGUAGE_ENV

    settings = QSettings(str(directory / "settings.ini"), QSettings.Format.IniFormat)
    first = LANGUAGE_ENV in os.environ

    class Window(GUI):
        def showEvent(self, event):
            super().showEvent(event)
            if not getattr(self, "_probe_started", False):
                self._probe_started = True
                QTimer.singleShot(0, self.exercise)

        title = ""

        def exercise(self):
            Window.title = self.language_menu.title()
            if first and self.language_menu.title() == "Sprache":
                QTimer.singleShot(0, self.accept_restart)
                action = next(a for a in self.language_actions.actions() if a.data() == "fr")
                action.trigger()
            else:
                self.close()

        def accept_restart(self):
            dialog = QApplication.activeModalWidget()
            if (
                isinstance(dialog, QMessageBox)
                and dialog.defaultButton().text().replace("&", "") == "App neu starten"
            ):
                dialog.defaultButton().click()
            elif dialog:
                dialog.reject()
                self.close()

    with (
        patch.object(main, "GUI", Window),
        patch("nitrokeyapp.gui.USBMonitor"),
        patch("nitrokeyapp.gui.DeviceManager.add", return_value=[]),
        patch("nitrokeyapp.gui.sleep"),
        patch("nitrokeyapp.gui.check_ccid_config"),
        patch("nitrokeyapp.i18n.language_settings", return_value=settings),
    ):
        main.run_gui([sys.argv[0]])
        # Publish only after Qt has shut down, including on Windows.
        if not first:
            report = directory / "report.tmp"
            report.write_text(Window.title, encoding="utf-8")
            report.replace(directory / "result")


class LanguageSwitchTest(unittest.TestCase):
    def test_restart_from_german_to_french(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            env = os.environ.copy()
            env.pop("NITROKEY_APP_RESTART_VIEW", None)
            env.update(
                PYTHONPATH=os.pathsep.join([str(ROOT), env.get("PYTHONPATH", "")]),
                NITROKEY_APP_LANGUAGE="de",
                QT_QPA_PLATFORM="offscreen",
                XDG_CONFIG_HOME=tmp,
                XDG_CACHE_HOME=tmp,
            )
            subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), tmp],
                cwd=directory,
                env=env,
                check=True,
                timeout=30,
            )
            # On Windows the relaunched process is a separate child.
            result = directory / "result"
            deadline = time.monotonic() + 15
            while not result.is_file() and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertTrue(result.is_file(), "Relaunched app did not report a language")
            self.assertEqual(result.read_text(encoding="utf-8"), "Langue")


if __name__ == "__main__":
    if len(sys.argv) == 2 and Path(sys.argv[1]).is_dir():
        run_probe(Path(sys.argv[1]))
    else:
        unittest.main()
