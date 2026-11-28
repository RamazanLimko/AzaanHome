from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from azaan.scheduler import AZAAN, Event, Scheduler

TZ = ZoneInfo("Europe/Vienna")


def at(h, m, s=0, d=date(2026, 11, 8)):
    return datetime(d.year, d.month, d.day, h, m, s, tzinfo=TZ)


def provider(d):
    base = datetime(d.year, d.month, d.day, tzinfo=TZ)
    return [Event(base + timedelta(hours=5, minutes=22), AZAAN, "fajr", d),
            Event(base + timedelta(hours=11, minutes=43), AZAAN, "dhuhr", d)]


def keys(events):
    return [(e.day.day, e.key) for e in events]


def test_fires_once_on_time():
    s = Scheduler(provider)
    assert s.tick(at(5, 21, 59)).due == []
    assert keys(s.tick(at(5, 22, 0)).due) == [(8, "fajr")]
    assert s.tick(at(5, 22, 1)).due == []


def test_no_catchup_at_start_by_default():
    s = Scheduler(provider)
    assert s.tick(at(5, 25)).due == []


def test_boot_catchup():
    s = Scheduler(provider, catchup=timedelta(minutes=5))
    assert keys(s.tick(at(5, 25)).due) == [(8, "fajr")]
    s = Scheduler(provider, catchup=timedelta(minutes=2))
    assert s.tick(at(5, 25)).due == []


def test_small_gap_still_fires():
    s = Scheduler(provider)
    s.tick(at(5, 21, 30))
    assert keys(s.tick(at(5, 22, 40)).due) == [(8, "fajr")]  # e.g. a slow tick


def test_big_forward_jump_skips():
    s = Scheduler(provider)
    s.tick(at(4, 0))
    r = s.tick(at(12, 0))  # e.g. NTP correction after boot
    assert r.due == [] and keys(r.skipped) == [(8, "fajr"), (8, "dhuhr")]


def test_forward_jump_keeps_events_just_before_now():
    s = Scheduler(provider)
    s.tick(at(4, 0))
    r = s.tick(at(11, 44))
    assert keys(r.due) == [(8, "dhuhr")] and keys(r.skipped) == [(8, "fajr")]


def test_backward_jump_never_refires():
    s = Scheduler(provider)
    s.tick(at(5, 21, 59))
    s.tick(at(5, 22))
    s.tick(at(5, 0))  # clock set back
    fired = []
    t = at(5, 0)
    while t < at(5, 30):
        t += timedelta(seconds=1)
        fired += s.tick(t).due
    assert fired == []


def test_midnight_rollover():
    s = Scheduler(provider)
    s.tick(at(23, 59, 59))
    nxt = date(2026, 11, 9)
    fired = []
    t = at(23, 59, 59)
    while t < at(5, 23, d=nxt):
        t += timedelta(seconds=1)
        fired += s.tick(t).due
    assert keys(fired) == [(9, "fajr")]


def test_invalidate_recomputes():
    events = {"time": timedelta(hours=6)}

    def prov(d):
        return [Event(datetime(d.year, d.month, d.day, tzinfo=TZ) + events["time"], AZAAN, "fajr", d)]

    s = Scheduler(prov)
    s.tick(at(5, 0))
    events["time"] = timedelta(hours=5, minutes=30)
    s.invalidate()
    assert keys(s.tick(at(5, 30)).due) == [(8, "fajr")]
