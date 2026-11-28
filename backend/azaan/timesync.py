"""System clock and time zone: status, NTP sync, manual time setting, system time zone.

All changes happen on the system level through ``timedatectl``/``systemctl``, run with
``sudo -n`` (see ``deploy/sudoers.d/azaan`` for the exact commands the app may run).
A ``runner`` can be injected for tests.
"""

from __future__ import annotations

import os
import subprocess
import zoneinfo
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Sequence

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess]


def _default_runner(cmd: Sequence[str]) -> subprocess.CompletedProcess:
    return subprocess.run(list(cmd), capture_output=True, text=True, timeout=30, check=False)


class TimeSyncError(RuntimeError):
    pass


@dataclass(frozen=True)
class TimeStatus:
    timezone: str
    ntp_enabled: bool
    ntp_synchronized: bool

    @property
    def needs_attention(self) -> bool:
        """True when the "clock not synchronised" banner should be shown."""
        return not self.ntp_synchronized


def _parse_show(output: str) -> dict[str, str]:
    out = {}
    for line in output.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def timezone_from_localtime(path: str = "/etc/localtime") -> str | None:
    """Time zone name from the /etc/localtime symlink (fallback when timedatectl is unavailable)."""
    try:
        target = os.path.realpath(path)
    except OSError:
        return None
    marker = "zoneinfo/"
    return target.split(marker, 1)[1] if marker in target else None


class SystemClock:
    def __init__(self, runner: Runner = _default_runner, use_sudo: bool = True):
        self._run_raw = runner
        self._sudo = ["sudo", "-n"] if use_sudo else []

    def _run(self, cmd: Sequence[str], privileged: bool = False) -> str:
        full = [*self._sudo, *cmd] if privileged else list(cmd)
        try:
            res = self._run_raw(full)
        except (OSError, subprocess.SubprocessError) as exc:
            raise TimeSyncError(f"{' '.join(full)} failed: {exc}") from exc
        if res.returncode != 0:
            msg = (res.stderr or res.stdout or "").strip() or f"exit code {res.returncode}"
            raise TimeSyncError(f"{' '.join(full)} failed: {msg}")
        return res.stdout or ""

    # ---- status

    def status(self) -> TimeStatus:
        try:
            info = _parse_show(self._run(["timedatectl", "show"]))
        except TimeSyncError:
            return TimeStatus(timezone_from_localtime() or "UTC", False, False)
        return TimeStatus(
            timezone=info.get("Timezone") or timezone_from_localtime() or "UTC",
            ntp_enabled=info.get("NTP") == "yes",
            ntp_synchronized=info.get("NTPSynchronized") == "yes",
        )

    def system_timezone(self) -> zoneinfo.ZoneInfo:
        return zoneinfo.ZoneInfo(self.status().timezone)

    # ---- time zone

    def list_timezones(self) -> list[str]:
        try:
            zones = [z for z in self._run(["timedatectl", "list-timezones"]).splitlines() if z.strip()]
            if zones:
                return zones
        except TimeSyncError:
            pass
        return sorted(zoneinfo.available_timezones())

    def set_timezone(self, name: str) -> None:
        if name not in set(self.list_timezones()):
            raise TimeSyncError(f"unknown time zone '{name}'")
        self._run(["timedatectl", "set-timezone", name], privileged=True)

    # ---- synchronisation

    def sync_now(self) -> TimeStatus:
        """Make sure NTP is on and restart the time-sync service to force a new sync attempt."""
        self._run(["timedatectl", "set-ntp", "true"], privileged=True)
        self._run(["systemctl", "restart", "systemd-timesyncd"], privileged=True)
        return self.status()

    def set_time(self, local: datetime) -> None:
        """Set the clock manually (local wall-clock time of the system time zone).

        NTP must be off while setting the time; it is switched back on afterwards so the clock is
        corrected automatically as soon as the internet is back.
        """
        stamp = local.strftime("%Y-%m-%d %H:%M:%S")
        self._run(["timedatectl", "set-ntp", "false"], privileged=True)
        try:
            self._run(["timedatectl", "set-time", stamp], privileged=True)
        finally:
            self._run(["timedatectl", "set-ntp", "true"], privileged=True)
