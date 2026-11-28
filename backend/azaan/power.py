"""Restart the app, restart or shut down the device (Settings → Access & backup → Device).

The app runs as a systemd user service. On Raspberry Pi OS that service may reboot and power off the device
through logind without a password (logind answers CanReboot = "yes"); elsewhere the sudoers rule installed by
deploy/install.sh allows "systemctl reboot" and "systemctl poweroff". The action runs a moment after the API has
answered, so the screen can still show "Restarting…".
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
import time
from typing import Callable

log = logging.getLogger(__name__)

ACTIONS = {"reboot": "CanReboot", "poweroff": "CanPowerOff"}


class PowerError(RuntimeError):
    pass


def _run(args: list[str], timeout: float = 15) -> tuple[int, str]:
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)


class Power:
    def __init__(self, run: Callable[..., tuple[int, str]] = _run, delay: float = 1.5,
                 later: Callable[[float, Callable[[], None]], None] | None = None):
        self.run = run
        self.delay = delay
        self.later = later or (lambda s, fn: threading.Thread(target=lambda: (time.sleep(s), fn()), daemon=True).start())

    def as_service(self) -> bool:
        """Is this process the main process of the "azaan" user service? (Only then can it restart itself.)"""
        code, out = self.run(["systemctl", "--user", "show", "azaan", "-p", "MainPID", "--value"])
        return code == 0 and out.strip() == str(os.getpid())

    def device_command(self, action: str) -> list[str]:
        """How this device can do ``action`` (reboot/poweroff); PowerError if it may not."""
        if action not in ACTIONS:
            raise PowerError("Unknown action")
        if shutil.which("busctl"):
            code, out = self.run(["busctl", "call", "org.freedesktop.login1", "/org/freedesktop/login1",
                                  "org.freedesktop.login1.Manager", ACTIONS[action]])
            if code == 0 and '"yes"' in out:
                return ["systemctl", action]
        code, _ = self.run(["sudo", "-n", "-l", "/usr/bin/systemctl", action])
        if code == 0:
            return ["sudo", "-n", "/usr/bin/systemctl", action]
        raise PowerError("This device does not allow it yet – run the installer again (it adds the permission).")

    def device(self, action: str) -> None:
        cmd = self.device_command(action)  # checked now, so the screen can say when it is not allowed

        def go():
            code, out = self.run(cmd)
            if code != 0:
                log.warning("%s failed: %s", action, out)
        self.later(self.delay, go)

    def restart_app(self) -> None:
        if not self.as_service():
            raise PowerError("AzaanHome is not running as a service here – restart it by hand.")
        self.later(self.delay, lambda: self.run(["systemctl", "--user", "restart", "azaan"]))
