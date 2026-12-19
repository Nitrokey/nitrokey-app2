"""One-shot navigation state and process relaunch for language changes."""

import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nitrokeyapp.device_data import DeviceData

RESTART_VIEW_ENV = "NITROKEY_APP_RESTART_VIEW"
LANGUAGE_ENV = "NITROKEY_APP_LANGUAGE"


@dataclass(frozen=True)
class RestartView:
    device: str | None = None
    tab: int = 0
    settings_section: str | None = None


def device_key(device: "DeviceData") -> str | None:
    """Identify the same physical device, not its position in the device list."""
    if not device.is_bootloader:
        try:
            uuid = device.uuid
        except Exception:
            # An old or disconnected device may not provide its UUID.
            return None
        return f"uuid:{uuid}" if uuid is not None else None
    if device.path is not None:
        return f"bootloader:{device.path!r}"
    return None


def take_restart_view() -> RestartView | None:
    """Consume navigation state once; subsequent normal launches start normally."""
    value = os.environ.pop(RESTART_VIEW_ENV, None)
    if value is None:
        return None
    try:
        data = json.loads(value)
        if not isinstance(data, dict):
            return None
        device = data.get("device")
        tab = data.get("tab")
        section = data.get("settings_section")
        if device is not None and not isinstance(device, str):
            return None
        if type(tab) is not int or not 0 <= tab <= 3:
            return None
        if section is not None and not isinstance(section, str):
            return None
        return RestartView(device, tab, section)
    except (ValueError, TypeError):
        return None


def restart_arguments() -> list[str]:
    """Preserve the original script, module (-m), or bundled executable launch."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *sys.argv[1:]]
    return [sys.executable, *sys.orig_argv[1:]]


def relaunch(view: RestartView) -> None:
    # Preserve the current runtime (including Flatpak), working directory and
    # Qt arguments. Only the temporary language override is removed so that
    # the user's newly saved selection takes effect.
    env = os.environ.copy()
    env[RESTART_VIEW_ENV] = json.dumps(asdict(view), ensure_ascii=True)
    env.pop(LANGUAGE_ENV, None)
    frozen = getattr(sys, "frozen", False)
    if frozen:
        # A PyInstaller one-file application needs a fresh unpacking environment.
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"

    argv = restart_arguments()
    if sys.platform != "win32" and (not frozen or "FLATPAK_ID" in env):
        # Replacing the process retains a Flatpak sandbox instead of starting
        # a detached child that could be terminated when the sandbox exits.
        os.execve(sys.executable, argv, env)
    else:
        # For a frozen standalone app, let the old bootloader clean up its
        # extraction directory on exit while the new instance extracts anew.
        subprocess.Popen(argv, env=env)
