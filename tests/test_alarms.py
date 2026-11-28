import json
import shutil
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from azaan.alarm_clock import AlarmError
from azaan.alarms import Alarm, AlarmKind, AlarmStore, Direction, Repeat, alarm_from_dict, next_occurrences
from azaan.audio import AudioManager
from azaan.day_times import CUSTOM_FAJR, JUMUAH
from azaan.server import create_app
from azaan.service import AzaanService, Paths
from fakes import FakeBackend

TZ = ZoneInfo("Europe/Vienna")
SAMPLE = Path(__file__).resolve().parent.parent / "defaults" / "prayer_times_sample.csv"
SUN = date(2026, 11, 8)  # Sunday: fajr 05:03 sunrise 06:50 dhuhr 11:38 asr 14:02 maghrib 16:26 isha 18:07
MON = date(2026, 11, 9)  # fajr 05:04 sunrise 06:52 isha 18:06
FRI = date(2026, 11, 13)  # dhuhr 11:39


def at(d, hh, mm, ss=0):
    return datetime(d.year, d.month, d.day, hh, mm, ss, tzinfo=TZ)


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
def svc(root):
    return AzaanService(Paths(root), AudioManager(FakeBackend()), TZ)


def run(svc, start, end):
    t = start
    svc.tick(t)
    while t < end:
        t += timedelta(seconds=1)
        svc.tick(t)


def clock_alarm(**kw):
    return Alarm(**{"label": "Wake up", "time": time(6, 30), **kw})


def prayer_alarm(anchor, direction, minutes, **kw):
    return Alarm(**{"label": f"{anchor}", "kind": AlarmKind.PRAYER, "anchor": anchor,
                    "direction": Direction(direction), "minutes": minutes, **kw})


# ---------------------------------------------------------------- model


def test_validation():
    assert clock_alarm().validate() == []
    assert "Choose at least one weekday" in clock_alarm(repeat=Repeat.DAYS, days=[]).validate()
    assert "Minutes must be between 0 and 720" in prayer_alarm("fajr", "before", 800).validate()
    assert "Unknown prayer 'lunch'" in prayer_alarm("lunch", "before", 5).validate()
    assert "Label must be 1-60 characters" in clock_alarm(label=" ").validate()
    assert "Snooze must be between 1 and 60" in clock_alarm(snooze_minutes=0).validate()


def test_describe_repeat():
    assert clock_alarm(repeat=Repeat.DAYS, days=list(range(7))).describe_repeat() == "Every day"
    assert clock_alarm(repeat=Repeat.DAYS, days=[0, 1, 2, 3, 4]).describe_repeat() == "Mon–Fri"
    assert clock_alarm(repeat=Repeat.DAYS, days=[0, 3]).describe_repeat() == "Mon Thu"
    assert clock_alarm(date="2026-11-10").describe_repeat() == "Once · Tue 10 Nov"


def test_store_roundtrip(tmp_path):
    store = AlarmStore(tmp_path / "alarms.json")
    a = prayer_alarm("isha", "after", 90, id="a1", repeat=Repeat.DAYS, days=[0, 2], label="قيام")
    store.save([a])
    assert store.load() == [a]
    raw = json.loads((tmp_path / "alarms.json").read_text())
    assert raw["alarms"][0]["time"] == "06:00" and raw["alarms"][0]["direction"] == "after"


def test_from_dict_reports_bad_values():
    a, warnings = alarm_from_dict({"label": "x", "kind": "sometimes", "minutes": "five"})
    assert a.kind is AlarmKind.CLOCK and any("kind" in w for w in warnings) and any("minutes" in w for w in warnings)


# ---------------------------------------------------------------- occurrences (via the service's prayer times)


def test_prayer_alarm_times(svc):
    pt = svc.alarm_clock.prayer_times
    every = dict(repeat=Repeat.DAYS, days=list(range(7)))
    nxt = next_occurrences(prayer_alarm("sunrise", "before", 15, **every), at(SUN, 0, 0), TZ, pt)
    assert [w for _, w in nxt] == [at(SUN, 6, 35), at(MON, 6, 37)]
    nxt = next_occurrences(prayer_alarm("dhuhr", "after", 20, **every), at(SUN, 11, 0), TZ, pt)
    assert nxt[0][1] == at(SUN, 11, 58)


def test_prayer_alarm_after_midnight_belongs_to_prayer_day(svc):
    pt = svc.alarm_clock.prayer_times
    a = prayer_alarm("isha", "after", 400, repeat=Repeat.DAYS, days=[6])  # Sunday's Isha 18:07 + 6h40
    nxt = next_occurrences(a, at(SUN, 12, 0), TZ, pt, count=1)
    assert nxt == [(SUN, at(MON, 0, 47))]


def test_jumuah_anchor_only_fridays_even_when_hidden(svc):
    a = prayer_alarm(JUMUAH, "before", 30, repeat=Repeat.DAYS, days=list(range(7)))
    nxt = next_occurrences(a, at(SUN, 0, 0), TZ, svc.alarm_clock.prayer_times)
    assert nxt[0] == (FRI, at(FRI, 11, 9))  # Jumu'ah = Dhuhr + 0 by default
    assert not svc.settings.prayers[JUMUAH].visible


def test_custom_fajr_anchor_even_when_hidden(svc):
    a = prayer_alarm(CUSTOM_FAJR, "before", 5, repeat=Repeat.DAYS, days=list(range(7)))
    assert next_occurrences(a, at(SUN, 0, 0), TZ, svc.alarm_clock.prayer_times)[0][1] == at(SUN, 5, 28)


def test_once_without_date_gets_next_occurrence(svc):
    a = svc.alarm_clock.save(clock_alarm(), at(SUN, 7, 0))  # 06:30 already passed today
    assert a.date == "2026-11-09"
    b = svc.alarm_clock.save(clock_alarm(time=time(8, 0)), at(SUN, 7, 0))
    assert b.date == "2026-11-08"


# ---------------------------------------------------------------- ringing


def test_clock_alarm_rings_loops_and_fades(svc):
    svc.alarm_clock.save(clock_alarm(repeat=Repeat.DAYS, days=[6], fade_in_seconds=30), at(SUN, 6, 0))
    run(svc, at(SUN, 6, 29, 55), at(SUN, 6, 30, 5))
    assert svc.audio.playing.kind == "alarm"
    assert svc.audio.backend.options[-1] == {"loop": True, "fade_in": 30}
    snap = svc.snapshot(at(SUN, 6, 30, 5))["alarms"]
    assert snap["ringing"][0]["label"] == "Wake up" and not snap["ringing"][0]["held"]


def test_once_alarm_disables_itself(svc):
    a = svc.alarm_clock.save(clock_alarm(date="2026-11-08"), at(SUN, 6, 0))
    run(svc, at(SUN, 6, 29, 58), at(SUN, 6, 30, 2))
    assert a.id in svc.alarm_clock.ringing and not svc.alarm_clock.get(a.id).enabled
    saved = json.loads((svc.paths.config / "alarms.json").read_text())
    assert saved["alarms"][0]["enabled"] is False


def test_weekdays_only(svc):
    svc.alarm_clock.save(clock_alarm(repeat=Repeat.DAYS, days=[0]), at(SUN, 6, 0))  # Mondays
    run(svc, at(SUN, 6, 29, 58), at(SUN, 6, 30, 2))
    assert not svc.alarm_clock.ringing
    run(svc, at(MON, 6, 29, 58), at(MON, 6, 30, 2))
    assert svc.alarm_clock.ringing


def test_snooze_and_ring_again(svc):
    a = svc.alarm_clock.save(clock_alarm(repeat=Repeat.DAYS, days=[6], snooze_minutes=5), at(SUN, 6, 0))
    run(svc, at(SUN, 6, 29, 58), at(SUN, 6, 30, 2))
    until = svc.alarm_clock.snooze(a.id, at(SUN, 6, 31))
    assert until == at(SUN, 6, 36) and svc.audio.playing is None
    assert svc.snapshot(at(SUN, 6, 32))["alarms"]["snoozed"] == [{"id": a.id, "label": "Wake up", "time": "06:36"}]
    run(svc, at(SUN, 6, 35, 58), at(SUN, 6, 36, 1))
    assert a.id in svc.alarm_clock.ringing and svc.audio.playing.kind == "alarm"
    with pytest.raises(AlarmError):
        svc.alarm_clock.snooze("nope", at(SUN, 6, 37))


def test_stop_button_dismisses_alarm(svc):
    a = svc.alarm_clock.save(clock_alarm(repeat=Repeat.DAYS, days=[6]), at(SUN, 6, 0))
    run(svc, at(SUN, 6, 29, 58), at(SUN, 6, 30, 2))
    svc.stop_audio()
    assert a.id not in svc.alarm_clock.ringing and svc.audio.playing is None


def test_auto_stop(svc):
    a = svc.alarm_clock.save(clock_alarm(repeat=Repeat.DAYS, days=[6], auto_stop_minutes=2), at(SUN, 6, 0))
    run(svc, at(SUN, 6, 29, 58), at(SUN, 6, 32, 1))
    assert a.id not in svc.alarm_clock.ringing and svc.audio.playing is None
    assert any("stopped automatically" in m for _, m in svc.events)


def test_skip_next_skips_exactly_once(svc):
    a = svc.alarm_clock.save(clock_alarm(repeat=Repeat.DAYS, days=[6, 0], skip_next=True), at(SUN, 6, 0))
    assert svc.snapshot(at(SUN, 6, 0))["alarms"]["next"]["day"] == "Tomorrow"
    run(svc, at(SUN, 6, 29, 58), at(SUN, 6, 30, 2))
    assert not svc.alarm_clock.ringing and not svc.alarm_clock.get(a.id).skip_next
    run(svc, at(MON, 6, 29, 58), at(MON, 6, 30, 2))
    assert svc.alarm_clock.ringing


def test_azaan_has_priority_over_alarm(svc):
    # alarm at Fajr time: azaan plays, alarm is held, banner shows, alarm continues after the azaan
    a = svc.alarm_clock.save(prayer_alarm("fajr", "after", 0, repeat=Repeat.DAYS, days=[6]), at(SUN, 5, 0))
    run(svc, at(SUN, 5, 2, 58), at(SUN, 5, 3, 2))
    assert svc.audio.playing.kind == "azaan"
    snap = svc.snapshot(at(SUN, 5, 3, 2))
    assert snap["alarms"]["ringing"][0]["held"] is True
    assert any(b["code"] == "alarm_held" for b in snap["banners"])
    svc.audio.backend.finish_all()
    svc.tick(at(SUN, 5, 6))
    assert svc.audio.playing.kind == "alarm" and svc.audio.playing.ref == a.id


def test_missing_sound_rings_on_screen_and_warns(svc, root):
    (root / "data" / "sounds" / "alarm.mp3").unlink()
    a = svc.alarm_clock.save(clock_alarm(repeat=Repeat.DAYS, days=[6]), at(SUN, 6, 0))
    assert any(b["code"] == "audio" and "Wake up" in b["message"] for b in svc.snapshot(at(SUN, 6, 0))["banners"])
    run(svc, at(SUN, 6, 29, 58), at(SUN, 6, 30, 2))
    assert a.id in svc.alarm_clock.ringing and svc.audio.playing is None


def test_edited_alarm_can_ring_again_same_day(svc):
    a = svc.alarm_clock.save(clock_alarm(repeat=Repeat.DAYS, days=[6]), at(SUN, 6, 0))
    run(svc, at(SUN, 6, 29, 58), at(SUN, 6, 30, 2))
    svc.alarm_clock.dismiss(a.id)
    a.time = time(7, 0)
    svc.alarm_clock.save(a, at(SUN, 6, 31))
    run(svc, at(SUN, 6, 59, 58), at(SUN, 7, 0, 2))
    assert a.id in svc.alarm_clock.ringing


def test_clock_alarms_work_without_prayer_times(root):
    (root / "data" / "prayer_times.csv").unlink()
    svc = AzaanService(Paths(root), AudioManager(FakeBackend()), TZ)
    svc.alarm_clock.save(clock_alarm(repeat=Repeat.DAYS, days=[6]), at(SUN, 6, 0))
    run(svc, at(SUN, 6, 29, 58), at(SUN, 6, 30, 2))
    assert svc.alarm_clock.ringing


def test_alarms_survive_restart(root, svc):
    svc.alarm_clock.save(clock_alarm(repeat=Repeat.DAYS, days=[1, 3]), at(SUN, 6, 0))
    again = AzaanService(Paths(root), AudioManager(FakeBackend()), TZ)
    assert [a.days for a in again.alarm_clock.alarms] == [[1, 3]]


# ---------------------------------------------------------------- API


@pytest.fixture
def client(svc):
    clock = {"now": at(SUN, 6, 0)}
    app = create_app(svc, None, run_loop=False, now=lambda: clock["now"])
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        c.clock = clock
        yield c


def test_api_crud_and_preview(client, svc):
    body = {"label": "Tahajjud", "kind": "prayer", "anchor": "fajr", "direction": "before", "minutes": 60,
            "repeat": "days", "days": [0, 1, 2, 3, 4, 5, 6], "sound": "alarm.mp3"}
    p = client.post("/api/alarms/preview", json=body).json()
    assert p["errors"] == [] and p["next"][0]["time"] == "04:04" and p["next"][0]["day"] == "Tomorrow"
    created = client.post("/api/alarms", json=body).json()
    assert created["id"] and created["summary"] == "Every day"
    lst = client.get("/api/alarms").json()
    assert len(lst) == 1 and lst[0]["next"][0]["time"] == "04:04"
    created["minutes"] = 30
    assert client.put(f"/api/alarms/{created['id']}", json=created).json()["next"][0]["time"] == "04:34"
    assert client.get("/api/state").json()["alarms"]["next"] == {"id": created["id"], "label": "Tahajjud",
                                                                 "time": "04:34", "day": "Tomorrow"}
    assert client.delete(f"/api/alarms/{created['id']}").status_code == 200
    assert client.get("/api/alarms").json() == []


def test_api_rejects_invalid_alarm(client):
    r = client.post("/api/alarms", json={"label": "x", "repeat": "days", "days": []})
    assert r.status_code == 422 and "Choose at least one weekday" in r.json()["detail"]["errors"]
    assert client.post("/api/alarms", json={"label": "x", "volume": "loud"}).status_code == 422
    assert client.put("/api/alarms/nope", json={"label": "x"}).status_code == 404


def test_api_snooze_and_dismiss_are_open_to_lan(svc):
    a = svc.alarm_clock.save(clock_alarm(repeat=Repeat.DAYS, days=[6]), at(SUN, 6, 0))
    run(svc, at(SUN, 6, 29, 58), at(SUN, 6, 30, 2))
    app = create_app(svc, None, run_loop=False, now=lambda: at(SUN, 6, 31))
    with TestClient(app, client=("192.168.1.9", 5000)) as remote:
        assert remote.get("/api/alarms").status_code == 401  # editing needs the PIN
        state = remote.post(f"/api/alarms/{a.id}/snooze").json()
        assert state["alarms"]["snoozed"][0]["time"] == "06:40"
        assert remote.post(f"/api/alarms/{a.id}/snooze").status_code == 409
        state = remote.post(f"/api/alarms/{a.id}/dismiss").json()
        assert state["alarms"]["snoozed"] == [] and state["alarms"]["ringing"] == []
