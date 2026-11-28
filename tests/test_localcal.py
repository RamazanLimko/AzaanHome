"""Calendars on this device: events, repetition, reminders ringing like alarms, alarms shown in the calendar."""

import shutil
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from azaan.audio import AudioManager
from azaan.localcal import LocalCalendar, LocalCalendarError
from azaan.server import create_app
from azaan.service import AzaanService, Paths
from fakes import FakeBackend

TZ = ZoneInfo("Europe/Vienna")
REPO = Path(__file__).resolve().parent.parent


def at(d, h, m=0):
    return datetime(d.year, d.month, d.day, h, m, tzinfo=TZ)


def titles(lc, start, end):
    return [(e["start"], e["title"]) for e in sorted(lc.events_between(start, end, []), key=lambda e: e["start"])]


def test_default_calendar_and_management(tmp_path):
    lc = LocalCalendar(tmp_path, TZ)
    assert [c["name"] for c in lc.calendar_list([])] == ["My calendar"]
    fam = lc.add_calendar("Family", "#E67C73")
    assert fam["color"] == "#e67c73"
    lc.update_calendar("local|" + fam["id"], "Family & friends", "#0b8043")
    lc.create({"calendar_key": "local|" + fam["id"], "title": "Visit", "start": "2026-11-29T15:00", "end": "2026-11-29T17:00"})
    again = LocalCalendar(tmp_path, TZ)  # stored
    assert [c["name"] for c in again.calendar_list([])] == ["My calendar", "Family & friends"]
    assert again.calendar_list(["local|" + fam["id"]])[1]["hidden"]
    with pytest.raises(LocalCalendarError, match="colour"):
        lc.add_calendar("Bad", "red")
    lc.delete_calendar("local|" + fam["id"])  # with its events
    assert lc.events == []
    with pytest.raises(LocalCalendarError, match="last calendar"):
        lc.delete_calendar("local|personal")


def test_single_and_all_day_events(tmp_path):
    lc = LocalCalendar(tmp_path, TZ)
    ev = lc.create({"title": "  Dentist ", "start": "2026-11-30T10:30", "end": "2026-11-30T11:15", "location": "Wien"})
    assert ev["title"] == "Dentist" and ev["start"] == "2026-11-30T10:30:00+01:00" and ev["calendar_key"] == "local|personal"
    assert ev["editable"] and not ev["recurring"] and ev["account"] == "This device"
    trip = lc.create({"title": "Trip", "all_day": True, "start": "2026-12-04", "end": "2026-12-06"})
    assert trip["start"] == "2026-12-04" and trip["end"] == "2026-12-07"  # end exclusive, like Google
    assert [t for _, t in titles(lc, at(date(2026, 12, 5), 0), at(date(2026, 12, 6), 0))] == ["Trip"]
    with pytest.raises(LocalCalendarError, match="after the start"):
        lc.create({"title": "x", "start": "2026-11-30T10:00", "end": "2026-11-30T09:00"})
    with pytest.raises(LocalCalendarError, match="title"):
        lc.create({"title": " ", "start": "2026-11-30T10:00", "end": "2026-11-30T11:00"})


def test_repetitions(tmp_path):
    lc = LocalCalendar(tmp_path, TZ)
    lc.create({"title": "Daily", "start": "2026-11-28T07:00", "end": "2026-11-28T07:30", "repeat": "daily",
               "repeat_until": "2026-12-01"})
    lc.create({"title": "Halaqa", "start": "2026-11-27T19:00", "end": "2026-11-27T20:00", "repeat": "weekly"})
    lc.create({"title": "Rent", "all_day": True, "start": "2026-01-31", "end": "2026-01-31", "repeat": "monthly"})
    lc.create({"title": "Leap", "all_day": True, "start": "2024-02-29", "end": "2024-02-29", "repeat": "yearly"})
    got = lc.events_between(at(date(2026, 11, 1), 0), at(date(2027, 4, 1), 0), [])
    days = lambda t: sorted(e["start"][:10] for e in got if e["title"] == t)
    assert days("Daily") == ["2026-11-28", "2026-11-29", "2026-11-30", "2026-12-01"]
    assert days("Halaqa")[:3] == ["2026-11-27", "2026-12-04", "2026-12-11"] and len(days("Halaqa")) == 18
    assert days("Rent") == ["2026-12-31", "2027-01-31", "2027-03-31"]  # no 31 Nov, Feb
    assert days("Leap") == []  # 2027 has no 29 Feb
    assert [e["start"][:10] for e in lc.events_between(at(date(2028, 2, 1), 0), at(date(2028, 3, 1), 0), [])
            if e["title"] == "Leap"] == ["2028-02-29"]
    halaqa = next(e for e in got if e["title"] == "Halaqa" and e["start"].startswith("2026-12-04"))
    assert halaqa["id"].endswith("~20261204") and halaqa["recurring"] and halaqa["repeat"] == "weekly"


def test_change_series_and_delete_one_or_all(tmp_path):
    lc = LocalCalendar(tmp_path, TZ)
    lc.create({"title": "Halaqa", "start": "2026-11-27T19:00", "end": "2026-11-27T20:00", "repeat": "weekly"})
    occ = next(e for e in lc.events_between(at(date(2026, 12, 4), 0), at(date(2026, 12, 5), 0), []))
    lc.delete(occ["id"], only_this=True)
    left = [e["start"][:10] for e in lc.events_between(at(date(2026, 11, 27), 0), at(date(2026, 12, 19), 0), [])]
    assert left == ["2026-11-27", "2026-12-11", "2026-12-18"]
    lc.update(occ["id"], {"title": "Halaqa (new room)", "start": "2026-11-27T19:30", "end": "2026-11-27T20:30",
                          "repeat": "weekly"})  # changes the whole series, keeps the left-out day
    evs = lc.events_between(at(date(2026, 11, 27), 0), at(date(2026, 12, 19), 0), [])
    assert {e["title"] for e in evs} == {"Halaqa (new room)"} and len(evs) == 3 and evs[0]["start"].endswith("19:30:00+01:00")
    lc.delete(occ["id"], only_this=False)
    assert lc.events == []


def test_next_event_and_hidden(tmp_path):
    lc = LocalCalendar(tmp_path, TZ)
    lc.create({"title": "Later", "start": "2026-11-28T18:00", "end": "2026-11-28T19:00"})
    lc.create({"title": "Now", "start": "2026-11-28T11:30", "end": "2026-11-28T12:30"})
    n = lc.next_event([], at(date(2026, 11, 28), 12))
    assert n["title"] == "Now" and n["running"]
    assert lc.next_event(["local|personal"], at(date(2026, 11, 28), 12)) is None


# ---------------------------------------------------------------- in the app


@pytest.fixture
def svc(tmp_path):
    (tmp_path / "data" / "sounds").mkdir(parents=True)
    shutil.copy(REPO / "defaults" / "prayer_times_sample.csv", tmp_path / "data" / "prayer_times.csv")
    (tmp_path / "data" / "sounds" / "reminder.ogg").write_bytes(b"x")
    return AzaanService(Paths(tmp_path), AudioManager(FakeBackend()), TZ)


def run(svc, start, end):
    t = start
    while t <= end:
        svc.tick(t)
        t += timedelta(seconds=1)


def test_reminder_rings_like_an_alarm(svc):
    d = date(2026, 11, 28)
    svc.localcal.create({"title": "Dentist", "start": "2026-11-28T10:30", "end": "2026-11-28T11:00", "reminder": 15})
    svc.alarm_clock._changed()
    run(svc, at(d, 10, 14) + timedelta(seconds=58), at(d, 10, 15, ) + timedelta(seconds=2))
    snap = svc.snapshot(at(d, 10, 15) + timedelta(seconds=3))
    ringing = snap["alarms"]["ringing"]
    assert len(ringing) == 1 and ringing[0]["label"] == "Dentist · 10:30" and ringing[0]["id"].startswith("rem:")
    assert svc.audio.backend.started[-1][0] == "reminder.ogg"
    svc.alarm_clock.snooze(ringing[0]["id"], at(d, 10, 15, ) + timedelta(seconds=5))  # snooze works as for alarms
    assert svc.snapshot(at(d, 10, 16))["alarms"]["snoozed"][0]["label"] == "Dentist · 10:30"


def test_next_event_on_the_home_screen_without_google(svc):
    svc.localcal.create({"title": "Family dinner", "start": "2026-11-28T18:30", "end": "2026-11-28T20:00"})
    cal = svc.snapshot(at(date(2026, 11, 28), 12))["calendar"]
    assert cal["connected"] and cal["next"]["title"] == "Family dinner" and cal["next"]["when"] == "Today · 18:30"


def test_api_local_calendar_and_alarms(svc):
    app = create_app(svc, None, run_loop=False, now=lambda: at(date(2026, 11, 28), 12))
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        st = c.get("/api/calendar/status").json()
        assert not st["connected"] and st["default_calendar"] == "local|personal"
        assert [x["name"] for x in st["calendars"]] == ["My calendar"] and st["calendars"][0]["writable"]
        st = c.post("/api/calendar/local", json={"name": "Mosque", "color": "#0b8043"}).json()
        mosque = next(x["key"] for x in st["local_calendars"] if x["name"] == "Mosque")
        ev = c.post("/api/calendar/events", json={"calendar_key": mosque, "title": "Halaqa", "start": "2026-11-28T19:00",
                                                    "end": "2026-11-28T20:00", "repeat": "weekly", "reminder": 30}).json()
        assert ev["color"] == "#0b8043" and ev["reminder"] == 30 and ev["recurring"]
        r = c.get("/api/calendar/events", params={"start": "2026-11-23T00:00:00+01:00", "end": "2026-12-07T00:00:00+01:00"}).json()
        assert [e["title"] for e in r["events"]] == ["Halaqa", "Halaqa"] and r["connected"] is False
        assert c.delete(f"/api/calendar/events/{mosque}/{ev['id']}", params={"scope": "this"}).status_code == 200
        r = c.get("/api/calendar/events", params={"start": "2026-11-23T00:00:00+01:00", "end": "2026-12-07T00:00:00+01:00"}).json()
        assert [e["start"][:10] for e in r["events"]] == ["2026-12-05"]
        assert c.post("/api/calendar/events", json={"title": "", "start": "2026-11-28T19:00"}).status_code == 422
        # alarms appear in the calendar
        c.post("/api/alarms", json={"label": "Wake up", "kind": "clock", "time": "06:30", "repeat": "days",
                                    "days": [0, 1, 2, 3, 4, 5, 6], "sound": "reminder.ogg"})
        alarms = c.get("/api/calendar/alarms", params={"start": "2026-11-28T00:00:00+01:00", "end": "2026-12-01T00:00:00+01:00"}).json()
        assert [(a["label"], a["time"]) for a in alarms] == [("Wake up", "06:30")] * 3
        assert c.delete(f"/api/calendar/local/{mosque}").json()["local_calendars"][0]["name"] == "My calendar"
    with TestClient(app, client=("192.168.1.50", 5000)) as remote:
        assert remote.get("/api/calendar/alarms", params={"start": "2026-11-28T00:00:00+01:00",
                                                           "end": "2026-12-01T00:00:00+01:00"}).status_code == 401


def test_backup_contains_the_local_calendars(svc):
    import io
    import zipfile
    app = create_app(svc, None, run_loop=False, now=lambda: at(date(2026, 11, 28), 12))
    with TestClient(app, client=("127.0.0.1", 5000)) as c:
        c.post("/api/calendar/events", json={"title": "Keep me", "start": "2026-12-01T10:00", "end": "2026-12-01T11:00"})
        raw = c.get("/api/backup").content
        assert "local_calendar.json" in zipfile.ZipFile(io.BytesIO(raw)).namelist()
        c.delete(f"/api/calendar/events/local|personal/{svc.localcal.events[0]['id']}", params={"scope": "all"})
        assert svc.localcal.events == []
        assert c.post("/api/backup", content=raw).status_code == 200
        assert [e["title"] for e in svc.localcal.events] == ["Keep me"]
