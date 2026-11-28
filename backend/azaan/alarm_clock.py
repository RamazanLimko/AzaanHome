"""Alarm clock at runtime: produces alarm events for the scheduler and handles ringing, snooze and stop.

Rules:
- an alarm rings in a loop (with optional gradual volume increase) until it is stopped, snoozed, or the
  auto-stop time is reached;
- the azaan has priority: an alarm that starts during an azaan (or is interrupted by one) is held by the
  audio manager and continues afterwards; the home screen shows "Alarm ... is also ringing";
- if the alarm sound is missing the alarm still "rings" on screen;
- a once-alarm switches itself off after ringing; "skip next" skips exactly one occurrence.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from .alarms import Alarm, AlarmStore, Repeat, new_id, next_occurrences, occurrence_on, resolve_once_date
from .audio import AudioError, Sound, resolve_audio_file
from .day_times import CUSTOM_FAJR, JUMUAH, day_schedule
from .scheduler import ALARM, Event

if TYPE_CHECKING:
    from .service import AzaanService


TIMER_ID = "timer"
REMINDER = "rem:"  # alarm ids of calendar reminders


class AlarmError(ValueError):
    pass


@dataclass
class Ringing:
    alarm_id: str
    label: str
    started: datetime
    snooze_minutes: int
    auto_stop: timedelta


class AlarmClock:
    def __init__(self, service: AzaanService):
        self.s = service
        self.store = AlarmStore(service.paths.config / "alarms.json")
        self.alarms: list[Alarm] = []
        self.ringing: dict[str, Ringing] = {}
        self.snoozed: dict[str, datetime] = {}
        self._next_cache: tuple[str, dict | None] | None = None
        self.timer: dict | None = None  # {"ends": datetime, "total": seconds, "label": str}
        self._timer_alarm: Alarm | None = None
        self._reminders: dict[str, Alarm] = {}  # calendar reminders ring as alarms: "rem:<event id>" -> Alarm

    # ------------------------------------------------------------------ data

    def load(self) -> None:
        self.alarms = self.store.load()
        for w in self.store.warnings:
            self.s.log_event(f"alarms: {w}")
        self._changed()

    def get(self, alarm_id: str) -> Alarm | None:
        if alarm_id == TIMER_ID:
            return self._timer_alarm
        if alarm_id.startswith(REMINDER):
            return self._reminders.get(alarm_id)
        return next((a for a in self.alarms if a.id == alarm_id), None)

    # ------------------------------------------------------------------ kitchen timer

    def start_timer(self, seconds: int, now: datetime, label: str = "Timer") -> None:
        if not 1 <= seconds <= 24 * 3600:
            raise AlarmError("Timer must be between 1 second and 24 hours")
        self.dismiss(TIMER_ID, reason=None)
        cfg = self.s.settings.timer
        self._timer_alarm = Alarm(id=TIMER_ID, label=label[:60] or "Timer", sound=self.resolve_timer_sound(cfg.sound),
                                  volume=cfg.volume,
                                  fade_in_seconds=0, snooze_minutes=1, auto_stop_minutes=cfg.auto_stop_minutes)
        self.timer = {"ends": now + timedelta(seconds=seconds), "total": seconds, "label": self._timer_alarm.label}
        self.s.log_event(f"timer started ({seconds // 60} min {seconds % 60} s)")

    def cancel_timer(self) -> None:
        self.timer = None
        self.dismiss(TIMER_ID, reason=None)

    def resolve_timer_sound(self, name: str) -> str:
        """The chosen timer sound if it exists, otherwise the automatic choice (also used by the Test button)."""
        if name and resolve_audio_file(self.s.paths.sounds, name):
            return name
        return self._default_sound()

    def _default_sound(self) -> str:
        folder = self.s.paths.sounds
        names = sorted(p.name for p in folder.iterdir() if p.is_file()) if folder.exists() else []
        for word in ("timer", "alarm"):
            match = next((n for n in names if word in n.lower()), None)
            if match:
                return match
        return names[0] if names else ""

    def _changed(self) -> None:
        self._next_cache = None
        self.s.scheduler.invalidate()

    def _persist(self) -> None:
        self.store.save(self.alarms)
        self._changed()

    def save(self, alarm: Alarm, now: datetime) -> Alarm:
        errors = alarm.validate()
        if errors:
            raise AlarmError("; ".join(errors))
        if not alarm.id:
            alarm.id = new_id()
        resolve_once_date(alarm, now, self.s.tz, self.prayer_times)
        existing = self.get(alarm.id)
        if existing is None:
            self.alarms.append(alarm)
        else:
            self.alarms[self.alarms.index(existing)] = alarm
        self.snoozed.pop(alarm.id, None)
        self._persist()
        self.s.reload_audio_check()
        self.s.log_event(f"alarm '{alarm.label}' saved")
        return alarm

    def delete(self, alarm_id: str) -> None:
        alarm = self.get(alarm_id)
        if alarm is None:
            raise AlarmError("Alarm not found")
        self.dismiss(alarm_id, reason=None)
        self.alarms.remove(alarm)
        self._persist()
        self.s.reload_audio_check()
        self.s.log_event(f"alarm '{alarm.label}' deleted")

    # ------------------------------------------------------------------ times

    def prayer_times(self, d: date) -> dict[str, datetime]:
        """All anchors of a day, incl. custom Fajr and Jumu'ah even when they are hidden on the screen."""
        if self.s.table is None:
            return {}
        ts = self.s.settings.times_settings()
        ts.custom_fajr.enabled = True
        ts.jumuah.enabled = True
        sched = day_schedule(self.s.table, d, self.s.tz, ts)
        times = dict(sched.times)
        if sched.custom_fajr and sched.custom_fajr.valid:
            times[CUSTOM_FAJR] = sched.custom_fajr.time
        if sched.jumuah:
            times[JUMUAH] = sched.jumuah
        times.update(self.s.extra_times(d))  # imsak, duha, midnight, last third
        return times

    def events_for_day(self, d: date) -> list[Event]:
        out = []
        for a in self.alarms:
            if a.enabled and a.runs_on(d):
                when = occurrence_on(a, d, self.s.tz, self.prayer_times)
                if when:
                    # the ring time is part of the key, so an edited alarm can ring again the same day
                    out.append(Event(when, ALARM, f"{a.id}@{when:%Y%m%dT%H%M}", d, ref=a.id))
        # reminders of events in this device's calendars ring like an alarm (screen + reminder sound)
        for when, occ in self.s.localcal.reminders_on(d, self.s.settings.calendar.hidden):
            ref = REMINDER + occ["id"]
            start = (occ["start"][:10] if occ["all_day"] else self.s.format_time(datetime.fromisoformat(occ["start"])))
            self._reminders[ref] = Alarm(id=ref, label=f"{occ['title']} · {start}"[:60], sound=self._reminder_sound(),
                                         volume=70, fade_in_seconds=0, snooze_minutes=5, auto_stop_minutes=2,
                                         repeat=Repeat.DAYS, days=list(range(7)))
            out.append(Event(when, ALARM, f"{ref}@{when:%Y%m%dT%H%M}", d, ref=ref))
        return out

    def _reminder_sound(self) -> str:
        return "reminder" if resolve_audio_file(self.s.paths.sounds, "reminder") else self._default_sound()

    def next_info(self, alarm: Alarm, now: datetime) -> list[dict]:
        out = []
        for i, (_, when) in enumerate(next_occurrences(alarm, now, self.s.tz, self.prayer_times)):
            out.append({"at": when.isoformat(), "time": self.s.format_time(when), "day": self._day_label(when, now),
                        "skipped": bool(alarm.skip_next and i == 0 and alarm.repeat is Repeat.DAYS)})
        return out

    def _day_label(self, when: datetime, now: datetime) -> str:
        delta = (when.date() - now.date()).days
        return "Today" if delta == 0 else "Tomorrow" if delta == 1 else when.strftime("%a %d %b")

    # ------------------------------------------------------------------ ringing

    def handle(self, e: Event) -> None:
        alarm = self.get(e.ref)
        if alarm is None or not alarm.enabled:
            return
        if alarm.skip_next and alarm.repeat is Repeat.DAYS:
            alarm.skip_next = False
            self._persist()
            self.s.log_event(f"alarm '{alarm.label}' skipped once")
            return
        if alarm.repeat is Repeat.ONCE:
            alarm.enabled = False
            self._persist()
        self._ring(alarm, e.at)

    def _ring(self, alarm: Alarm, now: datetime) -> None:
        self.snoozed.pop(alarm.id, None)
        self.ringing[alarm.id] = Ringing(alarm.id, alarm.label, now, alarm.snooze_minutes,
                                         timedelta(minutes=alarm.auto_stop_minutes))
        file = resolve_audio_file(self.s.paths.sounds, alarm.sound)
        if file is None:
            self.s.log_event(f"alarm '{alarm.label}': sound '{self.s.display_name('sounds', alarm.sound)}' not found (screen only)")
            return
        try:
            status = self.s.audio.play(Sound("alarm", file, alarm.volume, alarm.label, alarm.id,
                                             loop=True, fade_in=alarm.fade_in_seconds))
            self.s.log_event(f"alarm '{alarm.label}': {status}")
        except AudioError as exc:
            self.s.log_event(f"alarm '{alarm.label}': {exc}")

    def tick(self, now: datetime) -> None:
        if self.timer and now >= self.timer["ends"]:
            self.timer = None
            self._ring(self._timer_alarm, now)
        for alarm_id, at in list(self.snoozed.items()):
            if now >= at:
                alarm = self.get(alarm_id)
                self.snoozed.pop(alarm_id)
                if alarm:
                    self._ring(alarm, now)
        for alarm_id, r in list(self.ringing.items()):
            if now - r.started >= r.auto_stop:
                self.dismiss(alarm_id, reason="stopped automatically")

    def snooze(self, alarm_id: str, now: datetime) -> datetime:
        r = self.ringing.get(alarm_id)
        if r is None:
            raise AlarmError("This alarm is not ringing")
        self.s.audio.stop_ref("alarm", alarm_id)
        del self.ringing[alarm_id]
        at = now + timedelta(minutes=r.snooze_minutes)
        self.snoozed[alarm_id] = at
        self.s.log_event(f"alarm '{r.label}' snoozed until {at:%H:%M}")
        return at

    def dismiss(self, alarm_id: str, reason: str | None = "stopped") -> None:
        r = self.ringing.pop(alarm_id, None)
        was_snoozed = self.snoozed.pop(alarm_id, None) is not None
        self.s.audio.stop_ref("alarm", alarm_id)
        if reason and (r or was_snoozed):
            label = r.label if r else (self.get(alarm_id).label if self.get(alarm_id) else alarm_id)
            self.s.log_event(f"alarm '{label}' {reason}")

    # ------------------------------------------------------------------ state for the UI

    def snapshot(self, now: datetime) -> dict:
        held = {s.ref for s in self.s.audio.held if s.kind == "alarm"}
        return {
            "ringing": [{"id": r.alarm_id, "label": r.label, "held": r.alarm_id in held,
                         "snooze_minutes": r.snooze_minutes,
                         "seconds": int((now - r.started).total_seconds())} for r in self.ringing.values()],
            "snoozed": [{"id": i, "label": (self.get(i).label if self.get(i) else ""), "time": self.s.format_time(at)}
                        for i, at in self.snoozed.items()],
            "next": self._next_alarm(now),
            "timer": ({"label": self.timer["label"], "total": self.timer["total"], "ends": self.s.format_time(self.timer["ends"]),
                       "seconds_left": max(0, int((self.timer["ends"] - now).total_seconds() + 0.999))}
                      if self.timer else None),
        }

    def _next_alarm(self, now: datetime) -> dict | None:
        key = now.strftime("%Y%m%d%H%M")
        if self._next_cache and self._next_cache[0] == key:
            return self._next_cache[1]
        best = None
        for a in self.alarms:
            if not a.enabled:
                continue
            occ = next_occurrences(a, now, self.s.tz, self.prayer_times)
            if a.skip_next and a.repeat is Repeat.DAYS:
                occ = occ[1:]
            if occ and (best is None or occ[0][1] < best[1]):
                best = (a, occ[0][1])
        info = None
        if best:
            info = {"id": best[0].id, "label": best[0].label, "time": self.s.format_time(best[1]),
                    "day": self._day_label(best[1], now)}
        self._next_cache = (key, info)
        return info
