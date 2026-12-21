"""Non-destructive checks for restarting the application."""

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from nitrokeyapp.restart import (
    LANGUAGE_ENV,
    RESTART_VIEW_ENV,
    RestartView,
    device_key,
    relaunch,
    restart_arguments,
    take_restart_view,
)

ROOT = Path(__file__).resolve().parents[1]


class RestartTest(unittest.TestCase):
    def test_device_identity(self) -> None:
        self.assertEqual(
            device_key(SimpleNamespace(is_bootloader=False, uuid="ABC", path="/dev/hidraw7")),
            "uuid:ABC",
        )
        self.assertEqual(
            device_key(SimpleNamespace(is_bootloader=False, uuid="ABC", path="/dev/hidraw2")),
            "uuid:ABC",
        )
        self.assertEqual(
            device_key(SimpleNamespace(is_bootloader=True, path="/dev/hidraw3")),
            "bootloader:'/dev/hidraw3'",
        )
        self.assertIsNone(device_key(SimpleNamespace(is_bootloader=False, uuid=None)))

    def test_consume_view_once(self) -> None:
        value = json.dumps({"device": "uuid:abc", "tab": 3, "settings_section": "Device"})
        with patch.dict(os.environ, {RESTART_VIEW_ENV: value}):
            self.assertEqual(take_restart_view(), RestartView("uuid:abc", 3, "Device"))
            self.assertIsNone(take_restart_view())
        for value in ("bad", "[]", '{"tab": true}', '{"tab": 17}', '{"tab": 0, "device": 5}'):
            with self.subTest(value=value), patch.dict(os.environ, {RESTART_VIEW_ENV: value}):
                self.assertIsNone(take_restart_view())
                self.assertIsNone(take_restart_view())

    def test_original_launch_arguments(self) -> None:
        with (
            patch.object(sys, "frozen", False, create=True),
            patch.object(sys, "executable", "/usr/bin/python3"),
            patch.object(
                sys, "orig_argv", ["python3", "-m", "nitrokeyapp", "-platform", "wayland"]
            ),
        ):
            self.assertEqual(
                restart_arguments(),
                ["/usr/bin/python3", "-m", "nitrokeyapp", "-platform", "wayland"],
            )
        with (
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "executable", "/opt/Nitrokey App"),
            patch.object(sys, "argv", ["/opt/Nitrokey App", "-platform", "wayland"]),
        ):
            self.assertEqual(restart_arguments(), ["/opt/Nitrokey App", "-platform", "wayland"])

    def test_flatpak_relaunch_keeps_sandbox_and_consumes_override(self) -> None:
        with (
            patch.dict(
                os.environ, {"FLATPAK_ID": "com.nitrokey.nitrokey-app2", LANGUAGE_ENV: "de"}
            ),
            patch.object(sys, "platform", "linux"),
            patch.object(sys, "frozen", False, create=True),
            patch("nitrokeyapp.restart.os.execve") as execve,
            patch("nitrokeyapp.restart.subprocess.Popen") as popen,
        ):
            relaunch(RestartView("uuid:abc", 3, "Device"))
            executable, argv, env = execve.call_args.args
            self.assertEqual(executable, sys.executable)
            self.assertEqual(argv, restart_arguments())
            self.assertNotIn(LANGUAGE_ENV, env)
            self.assertEqual(env["FLATPAK_ID"], "com.nitrokey.nitrokey-app2")
            with patch.dict(os.environ, env, clear=True):
                self.assertEqual(take_restart_view(), RestartView("uuid:abc", 3, "Device"))
                self.assertIsNone(take_restart_view())
            popen.assert_not_called()

    def test_frozen_executable_relaunch(self) -> None:
        with (
            patch.dict(os.environ, {LANGUAGE_ENV: "fr"}, clear=True),
            patch.object(sys, "platform", "win32"),
            patch.object(sys, "frozen", True, create=True),
            patch("nitrokeyapp.restart.os.execve") as execve,
            patch("nitrokeyapp.restart.subprocess.Popen") as popen,
        ):
            relaunch(RestartView())
            self.assertEqual(popen.call_args.args[0], restart_arguments())
            env = popen.call_args.kwargs["env"]
            self.assertEqual(env["PYINSTALLER_RESET_ENVIRONMENT"], "1")
            self.assertNotIn(LANGUAGE_ENV, env)
            execve.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "process replacement test requires POSIX")
    def test_real_process_replacement(self) -> None:
        # Relaunch a harmless probe with the same mechanism as the actual app.
        # This verifies the module invocation, PID, environment, arguments and
        # one-shot restore state without opening a device or GUI.
        probe = textwrap.dedent(
            """
            import json, os, sys
            from nitrokeyapp.restart import LANGUAGE_ENV, RestartView, relaunch, take_restart_view
            view = take_restart_view()
            if view is None:
                os.environ["RESTART_PROBE_PID"] = str(os.getpid())
                relaunch(RestartView("uuid:probe", 3, "Device"))
                raise AssertionError("exec returned")
            assert view == RestartView("uuid:probe", 3, "Device")
            assert str(os.getpid()) == os.environ["RESTART_PROBE_PID"]
            assert LANGUAGE_ENV not in os.environ
            assert take_restart_view() is None
            assert sys.argv[1:] == ["-platform", "wayland"]
            print("restart OK")
            """
        )
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "restart_probe.py").write_text(probe, encoding="utf-8")
            env = os.environ.copy()
            env.pop(RESTART_VIEW_ENV, None)
            env["FLATPAK_ID"] = "com.nitrokey.nitrokey-app2"
            env[LANGUAGE_ENV] = "ru"
            env["PYTHONPATH"] = os.pathsep.join([str(ROOT), tmp, env.get("PYTHONPATH", "")])
            result = subprocess.run(
                [sys.executable, "-m", "restart_probe", "-platform", "wayland"],
                cwd=ROOT,
                env=env,
                check=True,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(result.stdout.strip(), "restart OK")


class QtRestartTest(unittest.TestCase):
    def setUp(self) -> None:
        try:
            import PySide6  # noqa: F401

            from nitrokeyapp.gui import GUI
        except ModuleNotFoundError as exc:
            if exc.name == "PySide6":
                self.skipTest("PySide6 is not installed")
            # A full Qt test requires the application's normal dependencies.
            if exc.name in {"nitrokey", "fido2", "usbmonitor"}:
                self.skipTest(f"Application dependency {exc.name} is not installed")
            raise
        self.gui = GUI

    def test_idle_only_close_and_capture(self) -> None:
        window = SimpleNamespace(
            is_update_running=Mock(return_value=True),
            info_box=Mock(),
            busy_count=0,
            selected_device=SimpleNamespace(is_bootloader=False, uuid="ABC"),
            tabs=Mock(),
            settings_tab=Mock(),
            close=Mock(return_value=True),
            _pending_restart=None,
        )
        self.gui.request_language_restart(window)
        window.close.assert_not_called()
        window.is_update_running.return_value = False
        window.busy_count = 1
        self.gui.request_language_restart(window)
        window.close.assert_not_called()
        window.busy_count = 0
        window.tabs.currentIndex.return_value = 3
        window.settings_tab.restart_section.return_value = "Device"
        self.gui.request_language_restart(window)
        window.close.assert_called_once_with()
        self.assertEqual(window._pending_restart, RestartView("uuid:ABC", 3, "Device"))
        window.close.return_value = False
        self.gui.request_language_restart(window)
        self.assertIsNone(window._pending_restart)

    def test_restore_same_device_and_section(self) -> None:
        first = SimpleNamespace(is_bootloader=False, uuid="first")
        second = SimpleNamespace(is_bootloader=False, uuid="second")
        window = SimpleNamespace(
            device_manager=[first, second],
            show_device=Mock(),
            hide_device=Mock(),
            tabs=Mock(),
            settings_tab=Mock(),
        )
        window.tabs.currentIndex.return_value = 3
        self.gui.restore_restart_view(window, RestartView("uuid:second", 3, "Fido"))
        window.show_device.assert_called_once_with(second, initial_tab=3)
        window.settings_tab.restore_section.assert_called_once_with("Fido")
        window.hide_device.assert_not_called()
        self.gui.restore_restart_view(window, RestartView("uuid:missing", 3, "Fido"))
        self.gui.restore_restart_view(window, RestartView())
        self.assertEqual(window.hide_device.call_count, 2)

    def test_restart_close_checks_firmware_and_waits_for_workers(self) -> None:
        window = SimpleNamespace(
            is_update_running=Mock(return_value=True),
            info_box=Mock(),
            busy_count=0,
            _pending_restart=RestartView(),
            overview_tab=Mock(),
            settings_tab=Mock(),
            secrets_tab=Mock(),
            fido2_tab=Mock(),
            restart_requested=Mock(),
            _monitor=Mock(),
        )
        event = Mock()
        self.gui.closeEvent(window, event)
        event.ignore.assert_called_once_with()
        window.restart_requested.emit.assert_not_called()
        window.overview_tab.worker_thread.quit.assert_not_called()
        window.is_update_running.return_value = False
        window.busy_count = 1
        self.gui.closeEvent(window, event)
        window.restart_requested.emit.assert_not_called()
        window.busy_count = 0
        self.gui.closeEvent(window, event)
        for tab in (window.overview_tab, window.settings_tab, window.secrets_tab, window.fido2_tab):
            tab.worker_thread.quit.assert_called_once_with()
            tab.worker_thread.wait.assert_called_once_with()
        window.restart_requested.emit.assert_called_once_with(RestartView())
        event.accept.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
