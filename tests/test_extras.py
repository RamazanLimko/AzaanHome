import json
import shutil
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from azaan.alarms import Alarm, AlarmKind, Direction, Repeat
from azaan.audio import AudioManager
from azaan.backlight import Backlight
from azaan.extras import (compass_point, islamic_days, night_times, night_window, qibla_bearing,
                          ramadan_active)
from azaan.hijri import HijriDate, HijriMethod, from_hijri
from azaan.server import create_app
from azaan.service import AzaanService, Paths
from fakes import FakeBackend

TZ = ZoneInfo("Europe/Vienna")
SAMPLE = Path(__file__).resolve().parent.parent / "defaults" / "prayer_times_sample.csv"
SUN = date(2026, 11, 8)  # fajr 05:03 sunrise 06:50 dhuhr 11:38 asr 14:02 maghrib 16:26 isha 18:07; Mon fajr 05:04


def at(d, hh, mm, ss=0):
    return datetime(d.year, d.month, d.day, hh, mm, ss, tzinfo=TZ)


def hd(m, d, y=1447):
    return HijriDate(y, m, d, HijriMethod.UMM_AL_QURA)


# ---------------------------------------------------------------- pure calculations


@pytest.mark.parametrize("lat,lon,expected,point", [
    (48.2082, 16.3738, 136.7, "SE"),  # Vienna
    (51.5074, -0.1278, 119.0, "ESE"),  # London
    (40.7128, -74.0060, 58.5, "ENE"),  # New York
    (-6.2088, 106.8456, 295.1, "WNW"),  # Jakarta
])
def test_qibla(lat, lon, expected, point):
    b = qibla_bearing(lat, lon)
    assert abs(b - expected) < 0.2
    assert compass_point(b) == point


def test_night_times():
    t = night_times(at(SUN, 16, 28), at(SUN + timedelta(days=1), 5, 23))
    assert t["midnight"] == at(SUN, 22, 55, 30)
    assert t["last_third"] == at(SUN + timedelta(days=1), 1, 4, 40)


def test_islamic_days():
    assert islamic_days(hd(1, 10), 0) == ["Day of Ashura"]
    assert islamic_days(hd(9, 1), 0) == ["Ramadan · day 1"]
    assert islamic_days(hd(9, 27), 2) == ["Ramadan · day 27", "Last ten nights of Ramadan"]
    assert islamic_days(hd(10, 1), 0) == ["Eid al-Fitr"]
    assert islamic_days(hd(12, 9), 0) == ["Day of Arafah"]
    assert islamic_days(hd(12, 13), 0) == ["Days of Tashriq"]
    assert islamic_days(hd(5, 14), 4) == ["White Days (fasting)", "Friday · Surah Al-Kahf"]
    assert islamic_days(hd(5, 14), 4, friday_kahf=False) == ["White Days (fasting)"]
    assert islamic_days(hd(5, 2), 1) == []


def test_ramadan_modes():
    assert ramadan_active(hd(9, 3), "auto") and not ramadan_active(hd(8, 29), "auto")
    assert ramadan_active(hd(8, 29), "on") and not ramadan_active(hd(9, 3), "off")


def test_night_window_modes():
    fixed = night_window(SUN, "fixed", start=time(22, 0), end=time(5, 0), isha=None, next_fajr=None,
                         after_isha=0, before_fajr=0, tz=TZ)
    assert fixed == (at(SUN, 22, 0), at(SUN + timedelta(days=1), 5, 0))
    prayers = night_window(SUN, "prayers", start=time(0), end=time(0), isha=at(SUN, 18, 1),
                           next_fajr=at(SUN + timedelta(days=1), 5, 23), after_isha=60, before_fajr=30, tz=TZ)
    assert prayers == (at(SUN, 19, 1), at(SUN + timedelta(days=1), 4, 53))


def test_backlight(tmp_path):
    dev = tmp_path / "rpi_backlight"
    dev.mkdir()
    (dev / "max_brightness").write_text("255\n")
    (dev / "brightness").write_text("255\n")
    bl = Backlight(tmp_path)
    assert bl.available
    assert bl.set_percent(20) and (dev / "brightness").read_text() == "51"
    assert bl.set_percent(0) and (dev / "brightness").read_text() == "1"  # never fully off
    assert not Backlight(tmp_path / "none").available


# ---------------------------------------------------------------- service


class FakeBacklight:
    def __init__(self):
        self.values = []

    available = True

    def set_percent(self, p):
        if not self.values or self.values[-1] != p:
            self.values.append(p)
        return True


@pytest.fixture
def root(tmp_path):
    for sub in ("audio", "sounds"):
        (tmp_path / "data" / sub).mkdir(parents=True)
    shutil.copy(SAMPLE, tmp_path / "data" / "prayer_times.csv")
    for n in ("fajr", "dhuhr", "asr", "maghrib", "isha"):
        (tmp_path / "data" / "audio" / f"{n}.mp3").write_bytes(b"x")
    (tmp_path / "data" / "sounds" / "alarm.mp3").write_bytes(b"x")
    return tmp_path


@pytest.fixture
def bl():
    return FakeBacklight()


@pytest.fixture
def svc(root, bl):
    return AzaanService(Paths(root), AudioManager(FakeBackend()), TZ, backlight=bl)


def run(svc, start, end):
    t = start
    svc.tick(t)
    while t < end:
        t += timedelta(seconds=1)
        svc.tick(t)


def test_extra_rows(svc):
    s = svc.settings
    s.extras.show_duha = s.extras.show_midnight = s.extras.show_last_third = s.extras.show_imsak = True
    svc.apply_settings(s)
    rows = [(e["key"], e["time"]) for e in svc.snapshot(at(SUN, 12, 0))["entries"]]
    assert rows == [("imsak", "04:53"), ("fajr", "05:03"), ("sunrise", "06:50"), ("duha", "07:10"),
                    ("dhuhr", "11:38"), ("asr", "14:02"), ("maghrib", "16:26"), ("isha", "18:07"),
                    ("midnight", "22:45"), ("last_third", "00:51")]
    # extras never become the "next prayer" of the countdown
    assert svc.snapshot(at(SUN, 18, 30))["next"]["key"] == "fajr"


def test_ramadan_countdown_and_imsak(svc):
    first = from_hijri(1447, 9, 1)
    d = first + timedelta(days=2)
    snap = svc.snapshot(at(d, 12, 0))
    assert snap["ramadan"]["active"] and snap["ramadan"]["countdown"]["kind"] == "iftar"
    assert "imsak" in [e["key"] for e in snap["entries"]]  # always shown in Ramadan
    assert any(n.startswith("Ramadan · day 3") for n in snap["islamic_days"])
    late = svc.snapshot(at(d, 20, 0))["ramadan"]["countdown"]
    assert late["kind"] == "imsak"
    early = svc.snapshot(at(d, 1, 0))["ramadan"]["countdown"]
    assert early["kind"] == "imsak" and early["seconds"] > 0
    assert svc.snapshot(at(SUN, 12, 0))["ramadan"] == {"active": False, "countdown": None}


def test_ramadan_starts_at_maghrib_before_first_day(svc):
    eve = from_hijri(1447, 9, 1) - timedelta(days=1)
    assert not svc.snapshot(at(eve, 12, 0))["ramadan"]["active"]
    evening = svc.snapshot(at(eve, 21, 0))["ramadan"]  # after Maghrib the Hijri date is 1 Ramadan
    assert evening["active"] and evening["countdown"]["kind"] == "imsak"


def test_dua_shown_while_azaan_plays(svc):
    run(svc, at(SUN, 11, 37, 58), at(SUN, 11, 38, 1))
    dua = svc.snapshot(at(SUN, 11, 38, 2))["dua"]
    assert dua and dua.startswith("اللَّهُمَّ")
    s = svc.settings
    s.extras.dua_after_azaan = False
    svc.apply_settings(s)
    assert svc.snapshot(at(SUN, 11, 38, 3))["dua"] is None


def test_qibla_on_home(svc):
    assert svc.snapshot(at(SUN, 12, 0))["qibla"] is None
    s = svc.settings
    s.extras.qibla_on_home = True
    s.location.latitude, s.location.longitude = 48.2082, 16.3738
    svc.apply_settings(s)
    q = svc.snapshot(at(SUN, 12, 0))["qibla"]
    assert q["point"] == "SE" and abs(q["bearing"] - 136.7) < 0.2


def test_location_validation(svc):
    s = svc.settings
    s.location.latitude = 48.2
    assert "location: enter both latitude and longitude" in s.validate()
    s.location.longitude = 200.0
    assert "longitude must be between -180 and 180" in s.validate()


def test_mute_skips_azaan_and_persists(svc, root, bl):
    svc.mute(at(SUN, 12, 0))
    run(svc, at(SUN, 11, 37, 58), at(SUN, 11, 38, 2))
    assert svc.audio.playing is None
    assert any("azaan Dhuhr muted" in m for _, m in svc.events)
    assert svc.snapshot(at(SUN, 11, 50))["mute"] == {"until": "12:00", "day": "Today"}
    again = AzaanService(Paths(root), AudioManager(FakeBackend()), TZ, backlight=bl)
    assert again.mute_until == at(SUN, 12, 0)
    run(svc, at(SUN, 11, 59, 59), at(SUN, 12, 0, 1))
    assert svc.mute_until is None and svc.snapshot(at(SUN, 12, 1))["mute"] is None


def test_mute_does_not_silence_alarms(svc):
    svc.mute(at(SUN, 23, 0))
    svc.alarm_clock.save(Alarm(label="Wake", time=time(12, 0), repeat=Repeat.DAYS, days=[6]), at(SUN, 11, 0))
    run(svc, at(SUN, 11, 59, 58), at(SUN, 12, 0, 1))
    assert svc.audio.playing.kind == "alarm"


def test_night_mode_dims_and_wakes(svc, bl):
    s = svc.settings
    s.night.enabled = True  # prayers mode: Isha 18:01 + 60 = 19:01 until Mon Fajr 05:23 - 30 = 04:53
    s.night.brightness = 20
    svc.apply_settings(s)
    assert svc.night_state(at(SUN, 18, 0))["dim"] is False
    n = svc.night_state(at(SUN, 22, 0))
    assert n["active"] and n["dim"]
    assert svc.night_state(at(SUN + timedelta(days=1), 4, 0))["dim"]  # window started the day before
    assert not svc.night_state(at(SUN + timedelta(days=1), 5, 0))["active"]
    svc.tick(at(SUN, 22, 0))
    assert bl.values[-1] == 20
    svc.wake(at(SUN, 22, 0))
    assert not svc.night_state(at(SUN, 22, 0, 10))["dim"]
    svc.tick(at(SUN, 22, 0, 10))
    assert bl.values[-1] == 100
    assert svc.night_state(at(SUN, 22, 0, 31))["dim"]


def test_night_mode_bright_while_alarm_rings(svc):
    s = svc.settings
    s.night.enabled = True
    svc.apply_settings(s)
    svc.alarm_clock.save(Alarm(label="Wake", time=time(23, 0), repeat=Repeat.DAYS, days=[6]), at(SUN, 22, 0))
    run(svc, at(SUN, 22, 59, 58), at(SUN, 23, 0, 1))
    assert svc.night_state(at(SUN, 23, 0, 2))["dim"] is False


def test_alarm_anchored_to_extras(svc):
    for anchor, expected in (("last_third", at(SUN + timedelta(days=1), 0, 41, 20)),
                             ("imsak", at(SUN, 4, 43)), ("midnight", at(SUN, 22, 35))):
        a = svc.alarm_clock.save(Alarm(label=anchor, kind=AlarmKind.PRAYER, anchor=anchor,
                                       direction=Direction.BEFORE, minutes=10, repeat=Repeat.DAYS, days=[6]),
                                 at(SUN, 0, 0))
        nxt = svc.alarm_clock.next_info(a, at(SUN, 0, 0))
        assert nxt[0]["at"] == expected.isoformat(), anchor


def test_timer_rings_and_cancels(svc):
    svc.alarm_clock.start_timer(90, at(SUN, 12, 0), "Tea")
    snap = svc.snapshot(at(SUN, 12, 0, 30))["alarms"]["timer"]
    assert snap["seconds_left"] == 60 and snap["label"] == "Tea"
    run(svc, at(SUN, 12, 1, 28), at(SUN, 12, 1, 31))
    assert "timer" in svc.alarm_clock.ringing and svc.audio.playing.label == "Tea"
    svc.alarm_clock.snooze("timer", at(SUN, 12, 1, 35))
    run(svc, at(SUN, 12, 2, 33), at(SUN, 12, 2, 36))
    assert "timer" in svc.alarm_clock.ringing  # snooze works for the timer too
    svc.stop_audio()
    assert not svc.alarm_clock.ringing
    svc.alarm_clock.start_timer(60, at(SUN, 13, 0))
    svc.alarm_clock.cancel_timer()
    run(svc, at(SUN, 13, 0, 58), at(SUN, 13, 1, 2))
    assert not svc.alarm_clock.ringing


def _ring_timer(svc, seconds=60):
    svc.alarm_clock.start_timer(seconds, at(SUN, 12, 0))
    run(svc, at(SUN, 12, 0, seconds - 2), at(SUN, 12, 0, 0) + timedelta(seconds=seconds + 2))
    return svc.audio.playing


def test_timer_defaults_are_automatic(svc):
    t = svc.settings.timer
    assert (t.sound, t.volume, t.auto_stop_minutes) == ("", 80, 5)
    assert _ring_timer(svc).file.name == "alarm.mp3"  # the only file; chosen automatically


def test_timer_uses_the_chosen_sound_volume_and_auto_stop(svc, root):
    (root / "data" / "sounds" / "bell.mp3").write_bytes(b"x")
    s = svc.settings
    s.timer.sound, s.timer.volume, s.timer.auto_stop_minutes = "bell.mp3", 35, 2
    svc.apply_settings(s)
    playing = _ring_timer(svc)
    assert playing.file.name == "bell.mp3" and playing.volume == 35
    run(svc, at(SUN, 12, 1, 3), at(SUN, 12, 3, 5))  # rang at 12:01:00, auto stop after 2 min
    assert "timer" not in svc.alarm_clock.ringing


def test_timer_missing_sound_falls_back_and_warns(svc):
    s = svc.settings
    s.timer.sound = "gone.mp3"
    svc.apply_settings(s)
    assert _ring_timer(svc).file.name == "alarm.mp3"
    assert any("gone.mp3" in b["message"] for b in svc.snapshot(at(SUN, 12, 5))["banners"])


def test_timer_settings_validation_and_persistence(svc, root):
    s = svc.settings
    s.timer.volume = 101
    assert any("timer volume" in e for e in s.validate())
    s.timer.volume, s.timer.auto_stop_minutes = 80, 0
    assert any("timer auto stop" in e for e in s.validate())
    s.timer.sound, s.timer.volume, s.timer.auto_stop_minutes = "alarm.mp3", 55, 7
    svc.apply_settings(s)
    again = AzaanService(Paths(root), AudioManager(FakeBackend()), TZ)  # a fresh start reads the saved file
    assert (again.settings.timer.sound, again.settings.timer.volume, again.settings.timer.auto_stop_minutes) == ("alarm.mp3", 55, 7)


# ---------------------------------------------------------------- API


@pytest.fixture
def client(svc):
    clock = {"now": at(SUN, 12, 0)}
    app = create_app(svc, None, run_loop=False, now=lambda: clock["now"])
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        c.clock = clock
        yield c


def test_static_files_are_revalidated(client):
    r = client.get("/static/settings.js")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    assert client.get("/static/settings.js", headers={"If-None-Match": r.headers["etag"]}).status_code == 304
    assert client.get("/").headers["cache-control"] == "no-cache"


def test_api_custom_fajr_play(client, svc):
    st = svc.settings
    st.prayers["custom_fajr"].visible = True
    st.times.custom_fajr.minutes = 30  # 05:33 on SUN
    svc.apply_settings(st)
    client.clock["now"] = at(SUN, 5, 0)
    r = client.post("/api/custom_fajr/play")
    assert r.status_code == 409 and "Available from Fajr" in r.json()["detail"]
    client.clock["now"] = at(SUN, 5, 20)
    state = client.post("/api/custom_fajr/play").json()
    row = next(e for e in state["entries"] if e["key"] == "custom_fajr")
    assert row["play"]["enabled"] is False and svc.audio.playing.label == "Fajr (custom)"
    remote = TestClient(client.app, client=("192.168.1.50", 5000))
    assert remote.post("/api/custom_fajr/play").status_code == 401


def test_api_mute(client, svc):
    assert client.post("/api/mute", json={"minutes": 60}).json()["mute"] == {"until": "13:00", "day": "Today"}
    assert client.post("/api/mute", json={"until": "midnight"}).json()["mute"] == {"until": "00:00", "day": "Tomorrow"}
    assert client.post("/api/mute", json={}).status_code == 422
    assert client.delete("/api/mute").json()["mute"] is None


def test_api_timer_sound_test_button_and_settings(client, svc, root):
    # "Automatic" (empty file) previews the same sound the real timer would use
    assert client.post("/api/audio/test", json={"kind": "timer", "file": "", "volume": 40}).status_code == 200
    assert svc.audio.playing.file.name == "alarm.mp3" and svc.audio.playing.volume == 40
    (root / "data" / "sounds" / "bell.mp3").write_bytes(b"x")
    assert client.post("/api/audio/test", json={"kind": "timer", "file": "bell.mp3", "volume": 90}).status_code == 200
    assert svc.audio.playing.file.name == "bell.mp3"
    # a plain reminder test with no file is still an error
    assert client.post("/api/audio/test", json={"kind": "sound", "file": ""}).status_code == 404
    # the timer settings travel through the normal settings API
    cfg = client.get("/api/settings").json()
    assert cfg["timer"] == {"sound": "", "volume": 80, "auto_stop_minutes": 5}
    cfg["timer"] = {"sound": "bell.mp3", "volume": 60, "auto_stop_minutes": 3}
    assert client.put("/api/settings", json=cfg).status_code == 200
    assert svc.settings.timer.sound == "bell.mp3"


def test_api_timer_and_wake(client, svc):
    assert client.post("/api/timer", json={"seconds": 300}).json()["alarms"]["timer"]["seconds_left"] == 300
    assert client.post("/api/timer", json={"seconds": 0}).status_code == 422
    assert client.delete("/api/timer").json()["alarms"]["timer"] is None
    assert client.post("/api/display/wake").status_code == 200
    assert svc.awake_until is not None


def test_api_meta_and_qibla(client):
    meta = client.get("/api/meta").json()
    keys = [a["key"] for a in meta["alarm_anchors"]]
    assert keys[-4:] == ["imsak", "duha", "midnight", "last_third"] and "fajr" in keys
    q = client.get("/api/qibla", params={"lat": 51.5074, "lon": -0.1278}).json()
    assert q["point"] == "ESE"
    assert client.get("/api/qibla", params={"lat": 100, "lon": 0}).status_code == 422


def test_remote_mute_needs_pin_but_wake_is_open(svc):
    app = create_app(svc, None, run_loop=False, now=lambda: at(SUN, 12, 0))
    with TestClient(app, client=("192.168.1.20", 5000)) as remote:
        assert remote.post("/api/mute", json={"minutes": 10}).status_code == 401
        assert remote.post("/api/timer", json={"seconds": 10}).status_code == 401
        assert remote.post("/api/display/wake").status_code == 200


def test_old_settings_file_gets_new_sections(root):
    (root / "config").mkdir(exist_ok=True)
    (root / "config" / "settings.json").write_text(json.dumps({"prayers": {"fajr": {"label": "Subh"}}}))
    svc = AzaanService(Paths(root), AudioManager(FakeBackend()), TZ, backlight=FakeBacklight())
    assert svc.settings.prayers["fajr"].label == "Subh"
    assert svc.settings.night.enabled is False and svc.settings.extras.dua_after_azaan is True
    assert svc.store.warnings == []
