"""Calendars on this device: any number of calendars with a name and colour, events with repetition and an optional
reminder – everything stored locally in ``config/local_calendar.json``, no account needed.

Events come out in the same shape as Google Calendar events (``gcal.normalize_event``), so the calendar screen, the
day panel and the home screen's "next event" treat both the same. Keys are "local|<calendar id>". A repeating
event's occurrences have the id "<event id>~<YYYYMMDD>"; changing one changes the whole series, deleting one only
leaves that day out (``exdates``).

A reminder rings like an alarm (see AlarmClock): ``reminders_on(day)`` lists them for the scheduler.
"""

from __future__ import annotations

import calendar as _cal
import json
import logging
import os
import re
import secrets
import tempfile
from datetime import date, datetime, time, timedelta, tzinfo
from pathlib import Path

log = logging.getLogger(__name__)

PREFIX = "local|"
ACCOUNT = "This device"
REPEATS = ("none", "daily", "weekly", "monthly", "yearly")
COLORS = ("#3a7bd5", "#0b8043", "#e67c73", "#f6bf26", "#8e24aa", "#039be5", "#f4511e", "#33b679",
          "#d50000", "#7986cb", "#616161", "#c0a060")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_REMINDER = 7 * 24 * 60


class LocalCalendarError(ValueError):
    pass


def _new_id() -> str:
    return secrets.token_hex(4)


def _add_months(d: date, months: int) -> date | None:
    """Same day ``months`` later; None when that month has no such day (31st, 29 Feb)."""
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, d.day) if d.day <= _cal.monthrange(y, m)[1] else None


class LocalCalendar:
    def __init__(self, config_dir: Path, tz: tzinfo):
        self.path = Path(config_dir) / "local_calendar.json"
        self.tz = tz
        self.calendars: list[dict] = []
        self.events: list[dict] = []
        self._load()

    # ------------------------------------------------------------------ storage

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.calendars = [c for c in data.get("calendars", []) if isinstance(c, dict) and c.get("id")]
            self.events = [e for e in data.get("events", []) if isinstance(e, dict) and e.get("id")]
        except (OSError, ValueError, AttributeError):
            self.calendars, self.events = [], []
        if not self.calendars:  # always at least one calendar to put events into
            self.calendars = [{"id": "personal", "name": "My calendar", "color": COLORS[0]}]

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".local_calendar.", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"calendars": self.calendars, "events": self.events}, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    # ------------------------------------------------------------------ calendars

    def calendar_list(self, hidden: list[str]) -> list[dict]:
        """In the shape of Google calendars (Settings → Calendar, the editor's calendar choice)."""
        return [{"key": PREFIX + c["id"], "id": c["id"], "account": ACCOUNT, "name": c["name"], "color": c["color"],
                 "writable": True, "primary": i == 0, "local": True, "hidden": PREFIX + c["id"] in hidden}
                for i, c in enumerate(self.calendars)]

    def _calendar(self, key_or_id: str) -> dict:
        cid = key_or_id[len(PREFIX):] if key_or_id.startswith(PREFIX) else key_or_id
        cal = next((c for c in self.calendars if c["id"] == cid), None)
        if cal is None:
            raise LocalCalendarError("Calendar not found")
        return cal

    @staticmethod
    def _clean_calendar(name: str, color: str) -> tuple[str, str]:
        name = " ".join(str(name or "").split())
        if not 1 <= len(name) <= 60:
            raise LocalCalendarError("A calendar name has 1 to 60 characters")
        if not COLOR_RE.match(str(color or "")):
            raise LocalCalendarError("Invalid colour")
        return name, color.lower()

    def add_calendar(self, name: str, color: str = "") -> dict:
        name, color = self._clean_calendar(name, color or COLORS[len(self.calendars) % len(COLORS)])
        cal = {"id": _new_id(), "name": name, "color": color}
        self.calendars.append(cal)
        self._save()
        return cal

    def update_calendar(self, key: str, name: str, color: str) -> dict:
        cal = self._calendar(key)
        cal["name"], cal["color"] = self._clean_calendar(name, color)
        self._save()
        return cal

    def delete_calendar(self, key: str) -> None:
        cal = self._calendar(key)
        if len(self.calendars) == 1:
            raise LocalCalendarError("The last calendar cannot be deleted")
        self.calendars.remove(cal)
        self.events = [e for e in self.events if e["calendar_id"] != cal["id"]]
        self._save()

    # ------------------------------------------------------------------ events: input

    def _clean(self, ev: dict, old: dict | None = None) -> dict:
        title = " ".join(str(ev.get("title") or "").split())
        if not title:
            raise LocalCalendarError("The event needs a title")
        cal = self._calendar(str(ev.get("calendar_key") or (PREFIX + self.calendars[0]["id"])))
        all_day = bool(ev.get("all_day"))
        try:
            if all_day:
                s = date.fromisoformat(str(ev["start"])[:10])
                e = date.fromisoformat(str(ev.get("end") or ev["start"])[:10])
                if e < s:
                    raise LocalCalendarError("The end is before the start")
                start, end = s.isoformat(), e.isoformat()  # inclusive last day
            else:
                s = datetime.fromisoformat(str(ev["start"])[:16])
                e = datetime.fromisoformat(str(ev.get("end") or ev["start"])[:16])
                if e <= s:
                    raise LocalCalendarError("The end must be after the start")
                start, end = s.isoformat(timespec="minutes"), e.isoformat(timespec="minutes")
        except (KeyError, ValueError) as exc:
            if isinstance(exc, LocalCalendarError):
                raise
            raise LocalCalendarError("Invalid date or time") from exc
        repeat = str(ev.get("repeat") or "none")
        if repeat not in REPEATS:
            raise LocalCalendarError("Unknown repetition")
        until = str(ev.get("repeat_until") or "")
        if until:
            try:
                if date.fromisoformat(until) < date.fromisoformat(start[:10]):
                    raise LocalCalendarError("“Repeat until” is before the start")
            except ValueError as exc:
                raise LocalCalendarError("Invalid “repeat until” date") from exc
        reminder = ev.get("reminder")
        if reminder in ("", None):
            reminder = None
        else:
            try:
                reminder = int(reminder)
            except (TypeError, ValueError) as exc:
                raise LocalCalendarError("Invalid reminder") from exc
            if not 0 <= reminder <= MAX_REMINDER:
                raise LocalCalendarError("A reminder can be up to 7 days before")
        return {"id": old["id"] if old else _new_id(), "calendar_id": cal["id"], "title": title[:300],
                "start": start, "end": end, "all_day": all_day,
                "location": str(ev.get("location") or "")[:500], "description": str(ev.get("description") or "")[:4000],
                "repeat": repeat, "repeat_until": until if repeat != "none" else "",
                "exdates": (old or {}).get("exdates", []) if repeat != "none" else [], "reminder": reminder}

    @staticmethod
    def series_id(event_id: str) -> str:
        return event_id.split("~", 1)[0]

    def _event(self, event_id: str) -> dict:
        ev = next((e for e in self.events if e["id"] == self.series_id(event_id)), None)
        if ev is None:
            raise LocalCalendarError("Event not found")
        return ev

    def create(self, ev: dict) -> dict:
        new = self._clean(ev)
        self.events.append(new)
        self._save()
        return self._occurrence(new, self._first_day(new))

    def update(self, event_id: str, ev: dict) -> dict:
        old = self._event(event_id)
        new = self._clean(ev, old)
        self.events[self.events.index(old)] = new
        self._save()
        return self._occurrence(new, self._first_day(new))

    def delete(self, event_id: str, only_this: bool = False) -> None:
        ev = self._event(event_id)
        if only_this and "~" in event_id and ev["repeat"] != "none":
            day = datetime.strptime(event_id.split("~", 1)[1], "%Y%m%d").date().isoformat()
            if day not in ev["exdates"]:
                ev["exdates"].append(day)
        else:
            self.events.remove(ev)
        self._save()

    def raw(self, event_id: str) -> dict:
        """The stored event (for the editor: repetition and reminder)."""
        return dict(self._event(event_id))

    # ------------------------------------------------------------------ events: occurrences

    @staticmethod
    def _first_day(ev: dict) -> date:
        return date.fromisoformat(ev["start"][:10])

    def _duration(self, ev: dict) -> timedelta:
        if ev["all_day"]:
            return date.fromisoformat(ev["end"]) - date.fromisoformat(ev["start"]) + timedelta(days=1)
        return datetime.fromisoformat(ev["end"]) - datetime.fromisoformat(ev["start"])

    def _days(self, ev: dict, first: date, last: date):
        """Start days of the event's occurrences between first and last (inclusive)."""
        d0 = self._first_day(ev)
        rep = ev["repeat"]
        until = date.fromisoformat(ev["repeat_until"]) if ev.get("repeat_until") else None
        ex = set(ev.get("exdates") or [])
        if rep == "none":
            if first <= d0 <= last:
                yield d0
            return
        if rep in ("daily", "weekly"):
            step = 1 if rep == "daily" else 7
            n = max(0, (first - d0).days // step)
            d = d0 + timedelta(days=n * step)
            while d <= last and (until is None or d <= until):
                if d >= first and d >= d0 and d.isoformat() not in ex:
                    yield d
                d += timedelta(days=step)
            return
        months = 1 if rep == "monthly" else 12
        k = max(0, ((first.year - d0.year) * 12 + first.month - d0.month) // months - 1)
        while True:
            d = _add_months(d0, k * months)
            k += 1
            if d is None:
                if k > 2400:
                    return
                continue
            if d > last or (until is not None and d > until):
                return
            if d >= first and d.isoformat() not in ex:
                yield d

    def _occurrence(self, ev: dict, day: date) -> dict:
        cal = self._calendar(ev["calendar_id"])
        dur = self._duration(ev)
        if ev["all_day"]:
            start, end = day.isoformat(), (day + dur).isoformat()  # end exclusive, like Google
        else:
            t = datetime.fromisoformat(ev["start"]).time()
            s = datetime.combine(day, t, tzinfo=self.tz)
            start, end = s.isoformat(), (s + dur).isoformat()
        recurring = ev["repeat"] != "none"
        return {"id": f"{ev['id']}~{day:%Y%m%d}" if recurring else ev["id"], "calendar_key": PREFIX + cal["id"],
                "calendar_id": cal["id"], "account": ACCOUNT, "calendar_name": cal["name"], "color": cal["color"],
                "title": ev["title"], "start": start, "end": end, "all_day": ev["all_day"],
                "location": ev["location"], "description": ev["description"], "recurring": recurring,
                "editable": True, "link": "", "local": True, "repeat": ev["repeat"], "reminder": ev.get("reminder"),
                "repeat_until": ev.get("repeat_until") or "", "series_start": ev["start"], "series_end": ev["end"]}

    def events_between(self, start: datetime, end: datetime, hidden: list[str]) -> list[dict]:
        out = []
        hidden_ids = {k[len(PREFIX):] for k in hidden if k.startswith(PREFIX)}
        for ev in self.events:
            if ev["calendar_id"] in hidden_ids:
                continue
            span = self._duration(ev).days + 1
            first = (start.astimezone(self.tz).date() - timedelta(days=span))
            for day in self._days(ev, first, end.astimezone(self.tz).date()):
                occ = self._occurrence(ev, day)
                s, en = self._bounds(occ)
                if s < end and en > start:
                    out.append(occ)
        return out

    def _bounds(self, occ: dict) -> tuple[datetime, datetime]:
        if occ["all_day"]:
            return (datetime.combine(date.fromisoformat(occ["start"]), time(), tzinfo=self.tz),
                    datetime.combine(date.fromisoformat(occ["end"]), time(), tzinfo=self.tz))
        return datetime.fromisoformat(occ["start"]), datetime.fromisoformat(occ["end"])

    def next_event(self, hidden: list[str], now: datetime) -> dict | None:
        """Running or upcoming within 60 days; all-day events only on their day (like Google's next event)."""
        best = None
        for occ in self.events_between(now - timedelta(days=1), now + timedelta(days=60), hidden):
            s, en = self._bounds(occ)
            if en <= now or (occ["all_day"] and s.date() > now.astimezone(self.tz).date()):
                continue
            key = s if not occ["all_day"] else datetime.combine(s.date(), time.max, tzinfo=self.tz)
            if best is None or key < best[0]:
                best = (key, occ, s, en)
        if best is None:
            return None
        _, occ, s, en = best
        return {"title": occ["title"], "start": occ["start"], "all_day": occ["all_day"], "running": s <= now < en,
                "color": occ["color"], "location": occ["location"]}

    # ------------------------------------------------------------------ reminders (ring like alarms)

    def reminders_on(self, day: date, hidden: list[str]) -> list[tuple[datetime, dict]]:
        """(ring time, occurrence) of every reminder that rings on ``day``."""
        out = []
        lo = datetime.combine(day, time(), tzinfo=self.tz)
        hi = lo + timedelta(days=1)
        for occ in self.events_between(lo - timedelta(days=1), hi + timedelta(minutes=MAX_REMINDER), hidden):
            if occ.get("reminder") is None:
                continue
            s, _ = self._bounds(occ)
            if occ["all_day"]:
                s = s.replace(hour=9)  # all-day events remind at 09:00 of their day (minus the reminder)
            at = s - timedelta(minutes=occ["reminder"])
            if lo <= at < hi:
                out.append((at, occ))
        return out
