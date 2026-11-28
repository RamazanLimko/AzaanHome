import subprocess
from datetime import datetime

import pytest

from azaan.timesync import SystemClock, TimeSyncError


class FakeRunner:
    def __init__(self, responses=None, fail=()):
        self.calls = []
        self.responses = responses or {}
        self.fail = set(fail)

    def __call__(self, cmd):
        cmd = list(cmd)
        self.calls.append(cmd)
        key = " ".join(c for c in cmd if c not in ("sudo", "-n"))
        if key in self.fail:
            return subprocess.CompletedProcess(cmd, 1, "", "Access denied")
        return subprocess.CompletedProcess(cmd, 0, self.responses.get(key, ""), "")


SHOW = "Timezone=Europe/Vienna\nLocalRTC=no\nCanNTP=yes\nNTP=yes\nNTPSynchronized=no\n"
ZONES = "Europe/Berlin\nEurope/Vienna\nUTC\n"


def test_status_parsing():
    clock = SystemClock(FakeRunner({"timedatectl show": SHOW}))
    st = clock.status()
    assert (st.timezone, st.ntp_enabled, st.ntp_synchronized) == ("Europe/Vienna", True, False)
    assert st.needs_attention
    assert str(clock.system_timezone()) == "Europe/Vienna"


def test_status_when_timedatectl_fails():
    st = SystemClock(FakeRunner(fail={"timedatectl show"})).status()
    assert not st.ntp_synchronized and st.timezone


def test_set_timezone_is_system_level_with_sudo():
    runner = FakeRunner({"timedatectl list-timezones": ZONES})
    SystemClock(runner).set_timezone("Europe/Berlin")
    assert runner.calls[-1] == ["sudo", "-n", "timedatectl", "set-timezone", "Europe/Berlin"]


def test_set_timezone_rejects_unknown():
    runner = FakeRunner({"timedatectl list-timezones": ZONES})
    with pytest.raises(TimeSyncError):
        SystemClock(runner).set_timezone("Mars/Base")
    assert all("set-timezone" not in c for c in runner.calls)


def test_sync_now():
    runner = FakeRunner({"timedatectl show": SHOW.replace("NTPSynchronized=no", "NTPSynchronized=yes")})
    st = SystemClock(runner).sync_now()
    assert st.ntp_synchronized
    assert ["sudo", "-n", "systemctl", "restart", "systemd-timesyncd"] in runner.calls


def test_set_time_turns_ntp_back_on_even_on_failure():
    runner = FakeRunner(fail={"timedatectl set-time 2026-11-08 10:15:00"})
    with pytest.raises(TimeSyncError, match="Access denied"):
        SystemClock(runner).set_time(datetime(2026, 11, 8, 10, 15))
    tail = [c[2:] for c in runner.calls]
    assert tail == [["timedatectl", "set-ntp", "false"],
                    ["timedatectl", "set-time", "2026-11-08 10:15:00"],
                    ["timedatectl", "set-ntp", "true"]]
