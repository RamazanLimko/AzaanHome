import shutil
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from azaan.audio import AudioManager, Sound
from azaan.day_times import CUSTOM_FAJR, JUMUAH, CustomFajrMode
from azaan.service import AzaanService, Paths
from fakes import FakeBackend

TZ = ZoneInfo("Europe/Vienna")
SAMPLE = Path(__file__).resolve().parent.parent / "defaults" / "prayer_times_sample.csv"
DAY = date(2026, 11, 8)  # Sunday. fajr 05:03 sunrise 06:50 dhuhr 11:38 asr 14:02 maghrib 16:26 isha 18:07
FRIDAY = date(2026, 11, 13)  # dhuhr 11:39


def at(h, m, s=0, d=DAY):
    return datetime(d.year, d.month, d.day, h, m, s, tzinfo=TZ)


@pytest.fixture
def root(tmp_path):
    (tmp_path / "data" / "audio").mkdir(parents=True)
    (tmp_path / "data" / "sounds").mkdir(parents=True)
    shutil.copy(SAMPLE, tmp_path / "data" / "prayer_times.csv")
    for name in ("fajr", "dhuhr", "asr", "maghrib", "isha"):
        (tmp_path / "data" / "audio" / f"{name}.mp3").write_bytes(b"x")
    (tmp_path / "data" / "sounds" / "reminder.ogg").write_bytes(b"x")
    return tmp_path


@pytest.fixture
def svc(root):
    return AzaanService(Paths(root), AudioManager(FakeBackend()), TZ)


def run(svc, start, end):
    """Tick every second from start to end; returns the started file names."""
    t = start
    svc.tick(t)
    while t < end:
        t += timedelta(seconds=1)
        svc.tick(t)
    return [s[0] for s in svc.audio.backend.started]


def test_plays_azaan_at_prayer_time(svc):
    assert run(svc, at(5, 2, 50), at(5, 3, 10)) == ["fajr.mp3"]
    assert svc.audio.playing.label == "Fajr"


def test_volume_and_master(svc):
    s = svc.settings
    s.prayers["fajr"].volume = 60
    s.audio.master_volume = 50
    svc.apply_settings(s)
    run(svc, at(5, 2, 50), at(5, 3, 10))
    assert svc.audio.backend.started[0][2] == 30


def test_disabled_azaan_is_silent(svc):
    s = svc.settings
    s.prayers["fajr"].azaan_enabled = False
    svc.apply_settings(s)
    assert run(svc, at(5, 2, 50), at(5, 3, 10)) == []
    # still shown on the screen
    assert "fajr" in [e["key"] for e in svc.snapshot(at(5, 0))["entries"]]


def test_custom_fajr_uses_fajr_file_and_own_switches(svc):
    s = svc.settings
    s.prayers["fajr"].azaan_enabled = False
    s.prayers[CUSTOM_FAJR].azaan_enabled = True
    s.prayers[CUSTOM_FAJR].visible = False
    s.times.custom_fajr.minutes = 30  # 05:33
    svc.apply_settings(s)
    assert run(svc, at(5, 32, 50), at(5, 33, 10)) == ["fajr.mp3"]
    assert CUSTOM_FAJR not in [e["key"] for e in svc.snapshot(at(5, 0))["entries"]]
    s.prayers[CUSTOM_FAJR].visible = True
    svc.apply_settings(s)
    row = next(e for e in svc.snapshot(at(5, 0))["entries"] if e["key"] == CUSTOM_FAJR)
    assert {k: row[k] for k in ("key", "label", "time", "azaan")} == \
        {"key": CUSTOM_FAJR, "label": "Fajr (custom)", "time": "05:33", "azaan": True}


def test_custom_fajr_out_of_range_banner(svc):
    s = svc.settings
    s.prayers[CUSTOM_FAJR].visible = True
    s.times.custom_fajr.mode = CustomFajrMode.BEFORE_SUNRISE
    s.times.custom_fajr.minutes = 120  # gap today is 107 min
    svc.apply_settings(s)
    snap = svc.snapshot(at(5, 0))
    assert CUSTOM_FAJR not in [e["key"] for e in snap["entries"]]
    red = [b for b in snap["banners"] if b["code"] == "custom_fajr"]
    assert red and red[0]["level"] == "error" and "1-106 min" in red[0]["message"]


def _custom_fajr_30(svc, reminder=False):
    s = svc.settings
    s.prayers[CUSTOM_FAJR].visible = True
    s.prayers[CUSTOM_FAJR].azaan_enabled = True
    s.prayers[CUSTOM_FAJR].pre_azan.enabled = reminder
    s.prayers[CUSTOM_FAJR].pre_azan.minutes = 10  # reminder 05:23
    s.prayers["fajr"].azaan_enabled = False
    s.times.custom_fajr.mode = CustomFajrMode.AFTER_FAJR
    s.times.custom_fajr.minutes = 30  # Fajr 05:03 -> Custom Fajr 05:33
    svc.apply_settings(s)


def test_custom_fajr_fixed_mode_plays_and_validates(svc):
    from datetime import time as clock
    s = svc.settings
    s.prayers[CUSTOM_FAJR].visible = s.prayers[CUSTOM_FAJR].azaan_enabled = True
    s.prayers["fajr"].azaan_enabled = False
    s.times.custom_fajr.mode = CustomFajrMode.FIXED
    s.times.custom_fajr.fixed_time = clock(6, 5)
    svc.apply_settings(s)
    assert run(svc, at(6, 4, 50), at(6, 5, 10)) == ["fajr.mp3"]
    s.times.custom_fajr.fixed_time = clock(7, 0)  # after Sunrise (06:50): skipped, red banner
    svc.apply_settings(s)
    snap = svc.snapshot(at(5, 0))
    assert CUSTOM_FAJR not in [e["key"] for e in snap["entries"]]
    assert any(b["code"] == "custom_fajr" and "fixed 07:00" in b["message"] for b in snap["banners"])


def test_play_button_only_between_fajr_and_custom_fajr(svc):
    _custom_fajr_30(svc)
    play = lambda t: next(e for e in svc.snapshot(t)["entries"] if e["key"] == CUSTOM_FAJR)["play"]
    assert play(at(5, 2))["enabled"] is False and "Available from Fajr (05:03)" in play(at(5, 2))["reason"]
    assert play(at(5, 3))["enabled"] is True
    assert play(at(5, 32, 59))["enabled"] is True
    assert play(at(5, 33))["enabled"] is False and "Only before" in play(at(5, 33))["reason"]
    with pytest.raises(ValueError, match="Available from Fajr"):
        svc.play_custom_fajr_now(at(4, 50))
    with pytest.raises(ValueError, match="Only before"):
        svc.play_custom_fajr_now(at(6, 0))
    assert not svc.audio.backend.started
    # the other rows have no play button
    assert all("play" not in e for e in svc.snapshot(at(5, 30))["entries"] if e["key"] != CUSTOM_FAJR)


def test_play_now_replaces_the_scheduled_azaan_and_reminder(svc, root):
    _custom_fajr_30(svc, reminder=True)
    run(svc, at(5, 10), at(5, 10, 1))
    svc.play_custom_fajr_now(at(5, 10, 1))
    assert svc.audio.playing.label == "Fajr (custom)" and [s[0] for s in svc.audio.backend.started] == ["fajr.mp3"]
    svc.stop_audio()
    assert run(svc, at(5, 10, 2), at(5, 40)) == ["fajr.mp3"]  # no reminder at 05:23, no azaan at 05:33
    row = next(e for e in svc.snapshot(at(5, 20))["entries"] if e["key"] == CUSTOM_FAJR)
    assert row["play"]["enabled"] is False and "Already played at 05:10" in row["play"]["reason"]
    with pytest.raises(ValueError, match="Already played"):
        svc.play_custom_fajr_now(at(5, 25))
    # survives a restart: a fresh service still drops today's scheduled azaan
    again = AzaanService(Paths(root), AudioManager(FakeBackend()), TZ)
    assert run(again, at(5, 32, 50), at(5, 33, 10)) == []
    # the next day is normal again (Mon: Fajr 05:04 -> 05:34)
    assert run(again, at(5, 33, 50, d=DAY + timedelta(days=1)), at(5, 34, 10, d=DAY + timedelta(days=1))) == ["fajr.mp3"]


def test_play_now_needs_the_azaan_file(svc, root):
    _custom_fajr_30(svc)
    (root / "data" / "audio" / "fajr.mp3").unlink()
    with pytest.raises(ValueError, match="no azaan file"):
        svc.play_custom_fajr_now(at(5, 30))
    assert svc.played_early == {}  # nothing marked: the scheduled azaan is not dropped


def test_jumuah_on_friday(svc):
    s = svc.settings
    s.prayers[JUMUAH].visible = True
    s.prayers[JUMUAH].azaan_enabled = True
    s.prayers["dhuhr"].azaan_enabled = False
    s.times.jumuah.offset_minutes = 30  # 12:09
    svc.apply_settings(s)
    assert run(svc, at(12, 8, 50, FRIDAY), at(12, 9, 10, FRIDAY)) == ["dhuhr.mp3"]
    keys = [e["key"] for e in svc.snapshot(at(9, 0, d=FRIDAY))["entries"]]
    assert "jumuah" in keys and "dhuhr" in keys
    assert "jumuah" not in [e["key"] for e in svc.snapshot(at(9, 0))["entries"]]
    s.times.jumuah.hide_dhuhr = True
    svc.apply_settings(s)
    assert "dhuhr" not in [e["key"] for e in svc.snapshot(at(9, 0, d=FRIDAY))["entries"]]


def test_pre_azan_reminder(svc):
    s = svc.settings
    s.prayers["dhuhr"].pre_azan.enabled = True
    s.prayers["dhuhr"].pre_azan.minutes = 10
    svc.apply_settings(s)
    files = run(svc, at(11, 27, 50), at(11, 28, 5))
    assert files == ["reminder.ogg"]
    snap = svc.snapshot(at(11, 30))
    assert snap["reminder"]["key"] == "dhuhr" and snap["reminder"]["seconds"] == 8 * 60
    svc.audio.backend.finish_all()
    run(svc, at(11, 37, 55), at(11, 38, 5))
    assert svc.snapshot(at(11, 38, 5))["reminder"] is None


def test_iqama_countdown(svc):
    s = svc.settings
    s.prayers["asr"].iqama.enabled = True
    s.prayers["asr"].iqama.minutes = 15
    svc.apply_settings(s)
    snap = svc.snapshot(at(14, 10))
    assert snap["iqama"] == {"key": "asr", "label": "Asr", "time": "14:17", "seconds": 7 * 60}
    assert svc.snapshot(at(14, 18))["iqama"] is None


def test_snapshot_countdown_and_labels(svc):
    s = svc.settings
    s.prayers["dhuhr"].label = "الظهر"
    s.hijri.month_names[4] = "Jumada I"
    svc.apply_settings(s)
    snap = svc.snapshot(at(11, 0))
    assert snap["next"] == {"key": "dhuhr", "label": "الظهر", "time": "11:38", "seconds": 38 * 60}
    assert snap["current"]["key"] == "sunrise"
    assert snap["hijri"] == "28 Jumada I 1448 AH"  # before Maghrib
    assert svc.snapshot(at(17, 0))["hijri"] == "29 Jumada I 1448 AH"  # after Maghrib
    assert [e["key"] for e in snap["entries"]] == ["fajr", "sunrise", "dhuhr", "asr", "maghrib", "isha"]


def test_after_isha_countdown_to_tomorrow(svc):
    snap = svc.snapshot(at(22, 0))
    assert snap["next"]["key"] == "fajr" and snap["next"]["time"] == "05:04"
    assert snap["current"]["key"] == "isha"


def test_forbidden_time(svc):
    s = svc.settings
    s.times.forbidden.enabled = True
    svc.apply_settings(s)
    assert svc.snapshot(at(6, 55))["forbidden"] == {"key": "after_sunrise", "seconds": 10 * 60}
    assert svc.snapshot(at(7, 10))["forbidden"] is None


def test_alarm_held_banner_during_azaan(svc, root):
    run(svc, at(5, 2, 58), at(5, 3, 1))
    alarm = root / "data" / "sounds" / "alarm.mp3"
    alarm.write_bytes(b"x")
    svc.audio.play(Sound("alarm", alarm, 70, "Wake up", "a1"))
    banners = svc.snapshot(at(5, 3, 5))["banners"]
    assert {"level": "info", "code": "alarm_held", "message": "Alarm 'Wake up' is also ringing"} in banners


def test_missing_audio_file_banner_and_no_crash(svc, root):
    (root / "data" / "audio" / "fajr.mp3").unlink()
    svc.reload()
    banners = svc.snapshot(at(5, 0))["banners"]
    assert any(b["code"] == "audio" and "'fajr'" in b["message"] for b in banners)
    assert run(svc, at(5, 2, 58), at(5, 3, 2)) == []
    assert any("audio file not found" in m for _, m in svc.events)


def test_missing_csv_banner(root):
    (root / "data" / "prayer_times.csv").unlink()
    svc = AzaanService(Paths(root, program=root), AudioManager(FakeBackend()), TZ)  # no sample to fall back to
    snap = svc.snapshot(at(5, 0))
    assert snap["entries"] == [] and snap["banners"][0]["code"] == "csv"
    svc.tick(at(5, 0))  # must not crash


def test_clock_banner(svc):
    svc.clock_synced = False
    assert any(b["code"] == "clock" for b in svc.snapshot(at(5, 0))["banners"])


def test_test_button_and_stop(svc):
    svc.test_azaan("maghrib")
    assert svc.audio.playing.kind == "test"
    svc.stop_audio()
    assert svc.audio.playing is None
