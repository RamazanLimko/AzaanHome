"""Event scheduler: decides which azaan / pre-azan / iqama events are due.

Driven by ``tick(now)`` (about once per second). Guarantees:
- every event fires at most once (keyed by date, entry and kind);
- clock jumps are safe: a jump backwards fires nothing again, a jump forwards larger than
  ``max_gap`` (NTP correction after boot, manual time change, suspend) skips the events in between
  instead of playing them all at once - they are reported as *skipped*;
- optional boot catch-up: on the first tick, events up to ``catchup`` in the past still fire.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable

AZAAN = "azaan"
PRE_AZAN = "pre_azan"
IQAMA = "iqama"
ALARM = "alarm"


@dataclass(frozen=True, order=True)
class Event:
    at: datetime
    kind: str  # AZAAN, PRE_AZAN, IQAMA, ALARM
    key: str  # prayer key, e.g. "fajr" (alarms: unique per ring time)
    day: date  # date of the prayer the event belongs to
    ref: str = ""  # alarms: the alarm id

    @property
    def id(self) -> tuple[date, str, str]:
        return self.day, self.key, self.kind


@dataclass
class TickResult:
    due: list[Event] = field(default_factory=list)
    skipped: list[Event] = field(default_factory=list)


EventProvider = Callable[[date], list[Event]]


class Scheduler:
    def __init__(self, provider: EventProvider, *, catchup: timedelta = timedelta(0),
                 max_gap: timedelta = timedelta(minutes=2)):
        self._provider = provider
        self._catchup = catchup
        self._max_gap = max_gap
        self._last: datetime | None = None
        self._fired: set[tuple[date, str, str]] = set()
        self._cache: dict[date, list[Event]] = {}

    def invalidate(self) -> None:
        """Call after settings or the CSV changed: events are recomputed."""
        self._cache.clear()

    def events_for(self, d: date) -> list[Event]:
        if d not in self._cache:
            self._cache[d] = sorted(self._provider(d))
            if len(self._cache) > 8:
                for old in sorted(self._cache)[:-8]:
                    del self._cache[old]
        return self._cache[d]

    def _window(self, start: datetime, end: datetime) -> list[Event]:
        """Events with start < at <= end (events of a day may fall on neighbouring dates)."""
        out = []
        d = start.date() - timedelta(days=1)
        while d <= end.date() + timedelta(days=1):
            out.extend(e for e in self.events_for(d) if start < e.at <= end)
            d += timedelta(days=1)
        return sorted(out)

    def tick(self, now: datetime) -> TickResult:
        result = TickResult()
        if self._last is None:
            start = now - self._catchup if self._catchup else now
            result.due = [e for e in self._window(start, now) if e.id not in self._fired]
        elif now <= self._last:
            pass  # clock went backwards (or same second): nothing new; fired events stay fired
        else:
            events = [e for e in self._window(self._last, now) if e.id not in self._fired]
            if now - self._last > self._max_gap:
                # big forward jump: only what is due within max_gap of now still fires
                cutoff = now - self._max_gap
                result.skipped = [e for e in events if e.at <= cutoff]
                result.due = [e for e in events if e.at > cutoff]
            else:
                result.due = events
        for e in result.due + result.skipped:
            self._fired.add(e.id)
        self._last = now
        self._prune(now)
        return result

    def _prune(self, now: datetime) -> None:
        oldest = now.date() - timedelta(days=3)
        if len(self._fired) > 200:
            self._fired = {i for i in self._fired if i[0] >= oldest}
