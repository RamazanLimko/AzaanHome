"""Wi-Fi through nmcli (faked), the setup guide state, timetable calculation and default sounds."""

import json
import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from azaan import praycalc
from azaan.audio import AudioManager
from azaan.prayer_csv import load_prayer_csv
from azaan.server import create_app
from azaan.service import AzaanService, Paths, seed_media
from azaan.wifi import WiFi, WifiError, split_terse
from fakes import FakeBackend

TZ = ZoneInfo("Europe/Vienna")
REPO = Path(__file__).resolve().parent.parent


class FakeNmcli:
    """Answers like nmcli 1.4x: terse output, escaped colons."""

    def __init__(self):
        self.calls = []
        self.connected = "Home Net"
        self.saved = ["Home Net", "Old: Office"]
        self.fail_connect = None

    def __call__(self, args, timeout=0):
        self.calls.append(args)
        a = args[1:]
        if a[:4] == ["-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"]:
            state = f"connected:{self.connected}" if self.connected else "disconnected:"
            return 0, f"wlan0:wifi:{state}\nlo:loopback:connected (externally):lo\neth0:ethernet:unavailable:"
        if a[:4] == ["-t", "-f", "NAME,TYPE", "connection"]:
            return 0, "\n".join(f"{n.replace(':', chr(92) + ':')}:802-11-wireless" for n in self.saved) + "\nlo:loopback"
        if "wifi" in a and "list" in a:
            star = lambda n: "*" if n == self.connected else " "
            return 0, "\n".join([f"{star('Home Net')}:Home Net:72:WPA2", " :Home Net:40:WPA2",
                                 r" :Café\: Guests:55:", " ::30:WPA2", " :Neighbour 5G:81:WPA2 WPA3"])
        if a[:2] == ["-g", "IP4.ADDRESS"]:
            return 0, "192.168.1.20/24"
        if "connect" in a:
            if self.fail_connect:
                return 4, self.fail_connect
            self.connected = a[a.index("connect") + 1]
            return 0, "Device 'wlan0' successfully activated"
        if a[:3] == ["connection", "delete", "id"]:
            self.saved.remove(a[3])
            return 0, ""
        if args[:2] == ["sudo", "-n"]:
            return 0, ""
        return 1, f"unexpected: {args}"


@pytest.fixture
def wifi(tmp_path):
    rf = tmp_path / "rfkill" / "rfkill0"
    rf.mkdir(parents=True)
    (rf / "type").write_text("wlan\n")
    (rf / "soft").write_text("0\n")
    return WiFi(run=FakeNmcli(), rfkill=tmp_path / "rfkill"), rf


def test_terse_lines_with_escaped_colons():
    assert split_terse(r" :Café\: Guests:55:") == [" ", "Café: Guests", "55", ""]
    assert split_terse(r"a\\b:c") == ["a\\b", "c"]


def test_status_and_networks(wifi):
    w, rf = wifi
    st = w.status()
    assert st["connected"] and st["network"] == "Home Net" and st["signal"] == 72 and st["address"] == "192.168.1.20"
    assert st["saved"] == ["Home Net", "Old: Office"] and st["blocked"] is False
    nets = w.networks()
    assert [n["ssid"] for n in nets] == ["Home Net", "Neighbour 5G", "Café: Guests"]  # active first, hidden left out
    assert nets[0]["active"] and nets[0]["saved"] and nets[0]["signal"] == 72  # one entry per name
    assert nets[2]["secure"] is False and nets[1]["security"] == "WPA2 WPA3"
    (rf / "soft").write_text("1\n")
    assert w.status()["blocked"] is True


def test_connect_forget_and_errors(wifi):
    w, _ = wifi
    st = w.connect("Neighbour 5G", "correct horse")
    assert st["network"] == "Neighbour 5G"
    connect = next(c for c in w.run.calls if "connect" in c)
    assert connect[-4:] == ["password", "correct horse", "ifname", "wlan0"]
    with pytest.raises(WifiError, match="8 to 63"):
        w.connect("Neighbour 5G", "short")
    w.run.fail_connect = "Error: Connection activation failed: Secrets were required, but not provided."
    with pytest.raises(WifiError, match="password is not right"):
        w.connect("Neighbour 5G", "wrong password")
    w.run.fail_connect = "Error: Not authorized to control networking."
    with pytest.raises(WifiError, match="run the installer again"):
        w.connect("Home Net", "whatever12")
    w.forget("Old: Office")
    assert w.status()["saved"] == ["Home Net"]
    with pytest.raises(WifiError):
        w.forget("Never saved")


def test_country(wifi):
    w, _ = wifi
    w.set_country("at")
    assert ["sudo", "-n", "raspi-config", "nonint", "do_wifi_country", "AT"] in w.run.calls
    with pytest.raises(WifiError, match="Unknown country"):
        w.set_country("XX")


def test_without_networkmanager():
    w = WiFi(run=lambda args, timeout=0: (127, "nmcli not found"))
    assert w.status()["available"] is False


# ---------------------------------------------------------------- calculation


def test_calculation_suggestions_and_standard_time():
    assert praycalc.suggest("tr") == {"method": "diyanet", "hanafi": True}
    assert praycalc.suggest("US")["method"] == "isna" and praycalc.suggest(None) == {"method": "mwl", "hanafi": False}
    summer = praycalc.year_csv(48.2085, 16.3721, "Europe/Vienna", 2026)
    winter = praycalc.year_csv(48.2085, 16.3721, "Europe/Vienna", 2026, standard_time=True)
    row = lambda text, day: next(l for l in text.splitlines() if l.startswith(day + ","))
    assert row(summer, "Jul 1").split(",")[3] == "12:58" and row(winter, "Jul 1").split(",")[3] == "11:58"
    assert row(summer, "Jan 1") == row(winter, "Jan 1")
    assert load_prayer_csv(None, text=winter).ok


@pytest.fixture
def client(tmp_path):
    (tmp_path / "data" / "audio").mkdir(parents=True)
    svc = AzaanService(Paths(tmp_path), AudioManager(FakeBackend()), TZ)
    app = create_app(svc, None, run_loop=False, now=lambda: datetime(2026, 11, 8, 12, 0, tzinfo=TZ))
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        c.svc, c.root = svc, tmp_path
        yield c


def test_calculate_for_a_place(client):
    assert client.get("/api/prayer-times/methods", params={"country": "TR"}).json()["suggested"]["method"] == "diyanet"
    r = client.post("/api/prayer-times/calculate", json={"name": "Istanbul", "latitude": 41.0138,
                    "longitude": 28.9497, "timezone": "Europe/Istanbul", "method": "diyanet", "hanafi": True})
    assert r.status_code == 200
    body = r.json()
    assert body["csv"]["loaded"] and not body["csv"]["sample"] and body["csv"]["days"] == 365
    assert body["csv"]["source"] == {"kind": "calculated", "place": "Istanbul", "method": "Diyanet (Turkey), Hanafi Asr"}
    assert body["timezone_differs"] and body["system_timezone"] == "Europe/Vienna"
    s = client.svc.settings
    assert s.times.dst_enabled and s.weather.name == "Istanbul" and s.location.latitude == 41.0138
    assert (client.root / "data" / "prayer_times.csv").is_file()
    assert client.post("/api/prayer-times/calculate", json={"name": "x", "latitude": 80, "longitude": 0,
                       "timezone": "UTC"}).status_code == 422
    assert client.post("/api/prayer-times/calculate", json={"name": "x", "latitude": 1, "longitude": 1,
                       "timezone": "Nowhere/City"}).status_code == 422


def test_setup_guide_state(client, tmp_path):
    assert client.svc.snapshot(datetime(2026, 11, 8, 12, 0, tzinfo=TZ))["setup_needed"] is True  # fresh install
    assert client.post("/api/setup/done").json() == {"done": True}
    assert client.get("/api/state").json()["setup_needed"] is False
    assert json.loads((client.root / "config" / "setup.json").read_text()) == {"done": True}
    client.post("/api/setup/again")
    assert client.get("/api/setup").json() == {"done": False}
    # an installation that already had settings (an update) is not sent through the guide
    old = tmp_path / "old"
    (old / "config").mkdir(parents=True)
    (old / "config" / "settings.json").write_text("{}")
    svc = AzaanService(Paths(old), AudioManager(FakeBackend()), TZ)
    assert svc.setup.done


def test_default_audio_is_copied_once(tmp_path):
    sounds = json.loads((REPO / "defaults" / "sounds" / "names.json").read_text())
    azaan = json.loads((REPO / "defaults" / "audio" / "names.json").read_text())
    copied = seed_media(Paths(tmp_path))
    assert sorted(copied) == sorted([f"audio/{n}" for n in azaan] + [f"sounds/{n}" for n in sounds])
    labels = json.loads((tmp_path / "config" / "audio_names.json").read_text())
    assert labels["sounds"] == sounds and labels["audio"] == azaan
    (tmp_path / "data" / "sounds" / "alarm.ogg").unlink()  # the user deletes one
    assert seed_media(Paths(tmp_path)) == [] and not (tmp_path / "data" / "sounds" / "alarm.ogg").exists()
    svc = AzaanService(Paths(tmp_path), AudioManager(FakeBackend()), TZ)
    assert svc.alarm_clock.resolve_timer_sound("").endswith("timer.ogg")
    snap = svc.snapshot(datetime(2026, 11, 8, 12, 0, tzinfo=TZ))
    assert not [b for b in snap["banners"] if b["code"] in ("audio", "no_audio")]  # every prayer has its azaan


def test_recordings_already_there_under_another_name_are_not_copied(tmp_path):
    """An existing installation (like one set up before) has the same recordings under their original names."""
    (tmp_path / "data" / "audio").mkdir(parents=True)
    shutil.copy(REPO / "defaults" / "audio" / "fajr.mp3", tmp_path / "data" / "audio" / "sabah-ezani-saba.mp3")
    copied = seed_media(Paths(tmp_path))
    assert "audio/fajr.mp3" not in copied and "audio/dhuhr.mp3" in copied
    assert not (tmp_path / "data" / "audio" / "fajr.mp3").exists()
