"""Alarm clock: alarm model, occurrence calculation and JSON storage (``config/alarms.json``).

Two kinds of alarm:
- clock alarm: a fixed time of day;
- prayer alarm: X minutes before or after a prayer (recomputed every day from that day's times).

Repeat: once (on a date), or on selected weekdays (all seven = every day). For prayer alarms the weekday
and date refer to the day of the *prayer*, so "90 min after Isha on Monday" may ring after midnight.
"""

from __future__ import annotations

import json
import os
import secrets
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from datetime import time as dt_time
from enum import Enum
from pathlib import Path
from typing import Callable

from .day_times import ENTRY_ORDER
from .extras import EXTRA_KEYS
from .settings import _from_dict, to_dict

MAX_OFFSET = 720
ALARM_ANCHORS = (*ENTRY_ORDER, *EXTRA_KEYS)
WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


class AlarmKind(str, Enum):
    CLOCK = "clock"
    PRAYER = "prayer"


class Repeat(str, Enum):
    ONCE = "once"
    DAYS = "days"


class Direction(str, Enum):
    BEFORE = "before"
    AFTER = "after"


@dataclass
class Alarm:
    id: str = ""
    label: str = "Alarm"
    enabled: bool = True
    kind: AlarmKind = AlarmKind.CLOCK
    time: dt_time = dt_time(6, 0)  # clock alarms (field named 'time', type aliased to avoid shadowing)
    anchor: str = "fajr"  # prayer alarms
    direction: Direction = Direction.BEFORE
    minutes: int = 0
    repeat: Repeat = Repeat.ONCE
    days: list[int] = field(default_factory=list)  # 0 = Monday ... 6 = Sunday
    date: str | None = None  # once: ISO date of the (prayer) day; None = next occurrence (resolved on save)
    sound: str = "alarm"
    volume: int = 80
    fade_in_seconds: int = 20  # gradual volume increase, 0 = off
    snooze_minutes: int = 9
    auto_stop_minutes: int = 10
    skip_next: bool = False

    def validate(self) -> list[str]:
        errs = []
        if not self.label.strip() or len(self.label) > 60:
            errs.append("Label must be 1-60 characters")
        if self.kind is AlarmKind.PRAYER:
            if self.anchor not in ALARM_ANCHORS:
                errs.append(f"Unknown prayer '{self.anchor}'")
            if not 0 <= self.minutes <= MAX_OFFSET:
                errs.append(f"Minutes must be between 0 and {MAX_OFFSET}")
        if self.repeat is Repeat.DAYS:
            if not self.days or any(d not in range(7) for d in self.days) or len(set(self.days)) != len(self.days):
                errs.append("Choose at least one weekday")
        if self.date is not None:
            try:
                date.fromisoformat(self.date)
            except ValueError:
                errs.append("Invalid date")
        for name, value, lo, hi in (("Volume", self.volume, 0, 100), ("Gradual increase", self.fade_in_seconds, 0, 300),
                                    ("Snooze", self.snooze_minutes, 1, 60), ("Auto stop", self.auto_stop_minutes, 1, 120)):
            if not lo <= value <= hi:
                errs.append(f"{name} must be between {lo} and {hi}")
        return errs

    def offset(self) -> timedelta:
        sign = -1 if self.direction is Direction.BEFORE else 1
        return timedelta(minutes=sign * self.minutes)

    def runs_on(self, d: date) -> bool:
        """Whether the alarm belongs to (prayer) day ``d``."""
        if self.repeat is Repeat.ONCE:
            return self.date == d.isoformat()
        return d.weekday() in self.days

    def describe_repeat(self) -> str:
        if self.repeat is Repeat.ONCE:
            return "Once" + (f" · {date.fromisoformat(self.date):%a %d %b}" if self.date else "")
        days = sorted(self.days)
        if days == list(range(7)):
            return "Every day"
        if days == list(range(5)):
            return "Mon–Fri"
        if days == [5, 6]:
            return "Weekend"
        return " ".join(WEEKDAY_NAMES[d] for d in days)


# --------------------------------------------------------------------------- occurrences

PrayerTimes = Callable[[date], dict[str, datetime]]  # all entries of a day incl. custom Fajr and Jumu'ah


def occurrence_on(alarm: Alarm, d: date, tz: tzinfo, prayer_times: PrayerTimes) -> datetime | None:
    """When the alarm rings for (prayer) day ``d``, ignoring enabled/runs_on. None if it cannot ring that day
    (e.g. anchored to Jumu'ah on a weekday, or to an invalid custom Fajr)."""
    if alarm.kind is AlarmKind.CLOCK:
        return datetime.combine(d, alarm.time, tzinfo=tz)
    when = prayer_times(d).get(alarm.anchor)
    return when + alarm.offset() if when else None


def occurrences_between(alarm: Alarm, start: datetime, end: datetime, tz: tzinfo,
                        prayer_times: PrayerTimes) -> list[tuple[date, datetime]]:
    """(prayer day, ring time) pairs with start < ring time <= end."""
    out = []
    d = start.date() - timedelta(days=1)
    while d <= end.date() + timedelta(days=1):
        if alarm.runs_on(d):
            when = occurrence_on(alarm, d, tz, prayer_times)
            if when and start < when <= end:
                out.append((d, when))
        d += timedelta(days=1)
    return out


def next_occurrences(alarm: Alarm, now: datetime, tz: tzinfo, prayer_times: PrayerTimes,
                     count: int = 2, horizon_days: int = 8) -> list[tuple[date, datetime]]:
    """The next ``count`` ring times after ``now`` (a once-alarm with a date far ahead is checked directly)."""
    if alarm.repeat is Repeat.ONCE and alarm.date:
        d = date.fromisoformat(alarm.date)
        when = occurrence_on(alarm, d, tz, prayer_times)
        return [(d, when)] if when and when > now else []
    probe = Alarm(**{**alarm.__dict__, "repeat": Repeat.DAYS, "days": list(range(7))}) \
        if alarm.repeat is Repeat.ONCE else alarm
    found = occurrences_between(probe, now, now + timedelta(days=horizon_days), tz, prayer_times)
    return found[:count]


def resolve_once_date(alarm: Alarm, now: datetime, tz: tzinfo, prayer_times: PrayerTimes) -> Alarm:
    """A once-alarm without a date gets the date of its next occurrence."""
    if alarm.repeat is Repeat.ONCE and not alarm.date:
        nxt = next_occurrences(alarm, now, tz, prayer_times, count=1)
        if nxt:
            alarm.date = nxt[0][0].isoformat()
    return alarm


# --------------------------------------------------------------------------- storage

def alarm_from_dict(data: dict) -> tuple[Alarm, list[str]]:
    warnings: list[str] = []
    a = _from_dict(Alarm, data, "", warnings)
    return a, warnings


class AlarmStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.warnings: list[str] = []

    def load(self) -> list[Alarm]:
        self.warnings = []
        if not self.path.exists():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            items = raw.get("alarms", []) if isinstance(raw, dict) else []
        except (OSError, ValueError) as exc:
            self.warnings.append(f"alarms.json unreadable ({exc}); no alarms loaded")
            return []
        alarms = []
        for item in items:
            try:
                a, w = alarm_from_dict(item)
            except ValueError as exc:
                self.warnings.append(f"alarm skipped: {exc}")
                continue
            self.warnings.extend(w)
            if not a.id:
                a.id = new_id()
            alarms.append(a)
        return alarms

    def save(self, alarms: list[Alarm]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"schema_version": 1, "alarms": [to_dict(a) for a in alarms]}, indent=2, ensure_ascii=False)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".alarms-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def new_id() -> str:
    return secrets.token_hex(4)
