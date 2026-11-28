"""The running application core: settings + prayer table + scheduler + audio.

``AzaanService.tick(now)`` is called about once per second. It fires due events (azaan, pre-azan
reminder, iqama, alarms) and keeps the state that the screen and the web page show (``snapshot``).
The UI layers only call methods of this class (alarms: ``service.alarm_clock``).
"""

from __future__ import annotations

import json
import logging
import shutil
import threading
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from pathlib import Path

from .alarm_clock import AlarmClock
from .audio import AUDIO_EXTENSIONS, AudioError, AudioManager, Sound, resolve_audio_file
from .audio_names import AudioNames
from .gcal import GoogleCalendar
from .localcal import LocalCalendar
from .weather import Weather
from . import __version__
from .updater import HEALTHY_AFTER, UpdateError, Updater
from .backlight import Backlight
from .day_times import CUSTOM_FAJR, ENTRY_ORDER, DaySchedule, custom_fajr_year_limit, day_schedule
from .extras import (EXTRA_NAMES, compass_point, duha, imsak, islamic_days, night_times, night_window,
                     qibla_bearing, ramadan_active)
from .hijri import hijri_for_moment, to_hijri
from .prayer_csv import PrayerTable, load_prayer_csv
from .scheduler import ALARM, AZAAN, IQAMA, PRE_AZAN, Event, Scheduler
from .settings import AppSettings, SettingsStore

log = logging.getLogger("azaan")

# order of rows on the home screen (prayers and the optional extra times)
DISPLAY_ORDER = ("imsak", "fajr", "custom_fajr", "sunrise", "duha", "dhuhr", "jumuah", "asr", "maghrib", "isha",
                 "midnight", "last_third")


@dataclass
class Banner:
    level: str  # "error" (red), "warning" (amber), "info" (blue)
    code: str
    message: str


PROGRAM = Path(__file__).resolve().parent.parent.parent  # the installed program (backend/, frontend/, defaults/)
SAMPLE_CSV = "prayer_times_sample.csv"  # in defaults/: shown until the user's own timetable is uploaded
DEFAULT_CSV = "data/prayer_times.csv"


@dataclass
class Paths:
    """``root``: the user's data (config/, data/ with audio, sounds and the timetable) – kept across updates.
    ``program``: the installed program; its ``defaults/`` holds what a fresh install starts with."""
    root: Path
    program: Path = PROGRAM

    @property
    def config(self) -> Path:
        return self.root / "config"

    @property
    def audio(self) -> Path:
        return self.root / "data" / "audio"

    @property
    def sounds(self) -> Path:
        return self.root / "data" / "sounds"  # reminder chimes, alarm sounds

    @property
    def defaults(self) -> Path:
        return self.program / "defaults"  # settings a fresh install starts with (committed in the repository)

    @property
    def sample_csv(self) -> Path:
        return self.defaults / SAMPLE_CSV

    def resolve(self, relative: str) -> Path:
        p = Path(relative)
        return p if p.is_absolute() else self.root / p


DEFAULT_FILES = ("settings.json", "alarms.json", "audio_names.json")


def seed_defaults(paths: Paths) -> list[str]:
    """Fresh install: copy the files from ``defaults/`` into ``config/`` - only those that do not exist yet.

    A configured device keeps its own settings (an update never overwrites them). Returns the copied names.
    """
    copied = []
    for name in DEFAULT_FILES:
        src, dst = paths.defaults / name, paths.config / name
        if src.is_file() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            copied.append(name)
    if copied:
        log.info("fresh install: default %s copied to %s", ", ".join(copied), paths.config)
    return copied


def _digest(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def seed_media(paths: Paths) -> list[str]:
    """Copy the program's default azaan recordings (defaults/audio/) and sounds (defaults/sounds/) into the data
    folder, each one only once (config/seeded.json): a file the user deletes does not come back, and files added
    by a later version arrive with the update. A recording that is already there under another name (same
    content) is not copied again."""
    record = paths.config / "seeded.json"
    try:
        seeded = json.loads(record.read_text(encoding="utf-8"))
        seeded = {k: set(v) for k, v in seeded.items() if isinstance(v, list)}
    except (OSError, ValueError, AttributeError):
        seeded = {}
    names = AudioNames(paths.config / "audio_names.json")
    copied = []
    for kind, target_dir in (("audio", paths.audio), ("sounds", paths.sounds)):
        src = paths.defaults / kind
        if not src.is_dir():
            continue
        try:
            labels = json.loads((src / "names.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            labels = {}
        done = seeded.setdefault(kind, set())
        existing = None  # digests of the files already there, computed only when needed
        for f in sorted(src.iterdir()):
            if f.suffix.lower() not in AUDIO_EXTENSIONS or f.name in done:
                continue
            done.add(f.name)
            target = target_dir / f.name
            if target.exists():
                continue
            if existing is None:
                existing = {_digest(x) for x in target_dir.iterdir() if x.is_file()} if target_dir.is_dir() else set()
            if _digest(f) in existing:
                continue  # the same recording is already there
            target_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, target)
            if labels.get(f.name):
                names.set(kind, f.name, labels[f.name])
            copied.append(f"{kind}/{f.name}")
    try:
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps({k: sorted(v) for k, v in seeded.items()}, indent=2), encoding="utf-8")
    except OSError as exc:
        log.warning("seeded.json not written: %s", exc)
    if copied:
        log.info("default audio copied: %s", ", ".join(copied))
    return copied


seed_sounds = seed_media  # older name


class SetupState:
    """Whether the setup guide still has to be shown (config/setup.json). A fresh install starts with it; an
    existing installation (settings already there when this version first starts) is marked as set up."""

    def __init__(self, path: Path, fresh: bool):
        self.path = path
        try:
            self.done = bool(json.loads(path.read_text(encoding="utf-8")).get("done"))
        except (OSError, ValueError, AttributeError):
            self.done = not fresh
            self._save()

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"done": self.done}), encoding="utf-8")
        except OSError as exc:
            log.warning("setup state not saved: %s", exc)

    def set(self, done: bool) -> None:
        self.done = done
        self._save()


class AzaanService:
    def __init__(self, paths: Paths, audio: AudioManager, tz: tzinfo, *,
                 store: SettingsStore | None = None, clock_synced: bool = True, backlight: Backlight | None = None):
        self.paths = paths
        fresh = not (paths.config / "settings.json").exists()
        seed_defaults(paths)
        self.setup = SetupState(paths.config / "setup.json", fresh)
        self.backlight = backlight if backlight is not None else Backlight()
        self.backlight_hw = self.backlight.available
        self.mute_until: datetime | None = None
        # azaans played early by hand (Custom Fajr ▶): {(prayer day, key): when}; their scheduled azaan is dropped
        self.played_early: dict[tuple[date, str], datetime] = {}
        self.awake_until: datetime | None = None
        self.audio = audio
        self.tz = tz
        self.store = store or SettingsStore(paths.config)
        self.clock_synced = clock_synced
        self.events: deque[tuple[datetime, str]] = deque(maxlen=500)  # event log for the UI
        self.settings: AppSettings = AppSettings()
        self.table: PrayerTable | None = None
        self.csv_problems: list[str] = []
        self.csv_result = None
        self.audio_problems: dict[str, str] = {}
        self.audio_names = AudioNames(paths.config / "audio_names.json")  # display names of the audio files
        self.weather = Weather(paths.config / "weather.json")  # fetched in the background (server loop)
        self.gcal = GoogleCalendar(paths.config, tz)  # Google Calendar; synced in the background (server loop)
        self.localcal = LocalCalendar(paths.config, tz)  # calendars on this device
        self.updater = Updater(paths.program, paths.config / "update.json")  # checked in the background
        self._started_at: datetime | None = None
        self._update_pending = self.updater.pending() is not None  # just switched to this version?
        self.reminder: tuple[str, datetime] | None = None  # (prayer key, prayer time) of an active reminder
        self.scheduler = Scheduler(self._events_for_day)
        self.alarm_clock = AlarmClock(self)
        self._load_state()
        self.reload()

    # ------------------------------------------------------------------ loading

    def reload(self) -> None:
        """(Re)load settings and the CSV, then recompute all events."""
        self.settings = self.store.load()
        for w in self.store.warnings:
            self._log(f"settings: {w}")
        self.audio.device = self.settings.audio.device
        self.audio.master_volume = self.settings.audio.master_volume
        self._load_csv()
        self.scheduler = Scheduler(self._events_for_day,
                                   catchup=timedelta(minutes=self.settings.general.boot_catchup_minutes))
        self.alarm_clock.load()
        self._check_audio_files()

    def reload_alarms(self) -> None:
        self.alarm_clock.load()
        self._check_audio_files()

    def apply_settings(self, settings: AppSettings) -> None:
        """Validate, save and activate new settings (raises SettingsError when invalid)."""
        self.store.save(settings)
        old_csv = self.settings.times.prayer_csv
        self.settings = settings
        self.audio.device = settings.audio.device
        self.audio.master_volume = settings.audio.master_volume
        if settings.times.prayer_csv != old_csv:
            self._load_csv()
        self.scheduler.invalidate()
        self._check_audio_files()
        self._log("settings saved")

    def set_timezone(self, tz: tzinfo) -> None:
        """Switch to a new system time zone without restarting (events are recomputed)."""
        self.tz = tz
        self.localcal.tz = tz
        self.scheduler = Scheduler(self._events_for_day)
        self._log(f"time zone changed to {tz}")

    def reload_csv(self) -> None:
        self._load_csv()

    def set_csv_source(self, source: dict) -> None:
        """Where the timetable came from (uploaded / calculated for a place), shown on the Prayer times page."""
        try:
            (self.paths.config / "prayer_source.json").write_text(json.dumps(source), encoding="utf-8")
        except OSError as exc:
            log.warning("prayer_source.json not written: %s", exc)

    def csv_source(self) -> dict | None:
        try:
            return json.loads((self.paths.config / "prayer_source.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def csv_info(self) -> dict:
        """State of the prayer-times file for the settings page."""
        r = self.csv_result
        info = {"path": self.settings.times.prayer_csv, "loaded": self.table is not None,
                "problems": self.csv_problems, "sample": bool(getattr(self, "using_sample", False)),
                "source": None if getattr(self, "using_sample", False) else self.csv_source()}
        if r is not None:
            info.update({
                "days": len(r.table.rows) if r.table else 0,
                "has_feb29": bool(r.table and r.table.has_feb29),
                "warnings": [str(w) for w in r.warnings],
                "dst_shifts": len(r.dst_shifts),
                "custom_fajr_year_limit": (custom_fajr_year_limit(r.table, self.settings.times.custom_fajr.margin_minutes)
                                           if r.table else None),
            })
        return info

    def custom_fajr_today(self, now: datetime) -> dict | None:
        """Fajr, Sunrise and the gap between them today, for live validation in the settings."""
        sched = self.schedule(now.astimezone(self.tz).date())
        if sched is None:
            return None
        fajr, sunrise = sched.times["fajr"], sched.times["sunrise"]
        return {"fajr": self._fmt(fajr), "sunrise": self._fmt(sunrise),
                "gap": int((sunrise - fajr).total_seconds() // 60),
                "fajr_minutes": fajr.hour * 60 + fajr.minute, "sunrise_minutes": sunrise.hour * 60 + sunrise.minute}

    def _load_csv(self) -> None:
        path = self.paths.resolve(self.settings.times.prayer_csv)
        self.csv_result = None
        # no timetable uploaded yet: the sample, so the screen works, with a warning that it is only a sample
        self.using_sample = (not path.exists() and self.settings.times.prayer_csv == DEFAULT_CSV
                             and self.paths.sample_csv.is_file())
        if self.using_sample:
            path = self.paths.sample_csv
        if not path.exists():
            self.table, self.csv_problems = None, [f"prayer times file not found: {path}"]
        else:
            result = load_prayer_csv(path)
            self.csv_result = result
            self.table = result.table
            self.csv_problems = [str(e) for e in result.errors]
        for p in self.csv_problems:
            self._log(p)
        self.scheduler.invalidate()

    def display_name(self, kind: str, ref: str) -> str:
        """What the app shows for a file reference ("fajr", "fajr.mp3", an upload id …): its display name.

        ``kind`` is "audio" (azaan files) or "sounds". Works for missing files too (the last known name).
        """
        if not ref:
            return ""
        folder = self.paths.audio if kind == "audio" else self.paths.sounds
        found = resolve_audio_file(folder, ref)
        return self.audio_names.label(kind, found.name) if found else self.audio_names.label_for_ref(kind, ref)

    def _check_audio_files(self) -> None:
        self.audio_problems = {}
        # a fresh install has no azaan recordings yet: one hint instead of a warning per prayer
        folder = self.paths.audio
        self.no_azaan_audio = not (folder.is_dir() and any(
            f.suffix.lower() in AUDIO_EXTENSIONS for f in folder.iterdir() if f.is_file()))
        for key, p in self.settings.prayers.items():
            if self.no_azaan_audio:
                pass
            elif p.azaan_enabled and resolve_audio_file(self.paths.audio, p.audio_file) is None:
                self.audio_problems[key] = f"azaan file '{self.display_name('audio', p.audio_file)}' for {p.label} not found"
            if p.pre_azan.enabled and resolve_audio_file(self.paths.sounds, p.pre_azan.sound) is None:
                self.audio_problems[f"{key}.pre_azan"] = \
                    f"reminder sound '{self.display_name('sounds', p.pre_azan.sound)}' for {p.label} not found"
        t = self.settings.timer
        if t.sound and resolve_audio_file(self.paths.sounds, t.sound) is None:
            self.audio_problems["timer"] = \
                f"timer sound '{self.display_name('sounds', t.sound)}' not found (another sound is used instead)"
        for a in self.alarm_clock.alarms:
            if a.enabled and resolve_audio_file(self.paths.sounds, a.sound) is None:
                self.audio_problems[f"alarm.{a.id}"] = \
                    f"alarm sound '{self.display_name('sounds', a.sound)}' for '{a.label}' not found"

    # ------------------------------------------------------------------ events

    def schedule(self, d: date) -> DaySchedule | None:
        if self.table is None:
            return None
        return day_schedule(self.table, d, self.tz, self.settings.times_settings())

    def _events_for_day(self, d: date) -> list[Event]:
        out = self.alarm_clock.events_for_day(d)  # clock alarms work even without prayer times
        sched = self.schedule(d)
        if sched is None:
            return out
        for key, when in sched.entries():
            p = self.settings.prayers[key]
            early = (d, key) in self.played_early
            if p.azaan_enabled and not early:
                out.append(Event(when, AZAAN, key, d))
            if p.pre_azan.enabled and not early:
                out.append(Event(when - timedelta(minutes=p.pre_azan.minutes), PRE_AZAN, key, d))
            if p.iqama.enabled:
                out.append(Event(when + timedelta(minutes=p.iqama.minutes), IQAMA, key, d))
        return out

    # ------------------------------------------------------------------ runtime state (mute), persisted

    @property
    def _state_path(self) -> Path:
        return self.paths.config / "state.json"

    def _load_state(self) -> None:
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
            self.mute_until = datetime.fromisoformat(data["mute_until"]) if data.get("mute_until") else None
        except (OSError, ValueError, KeyError, TypeError):
            self.mute_until = None
            data = {}
        self.played_early = {}
        for item in data.get("played_early") or []:
            try:
                self.played_early[(date.fromisoformat(item["day"]), item["key"])] = datetime.fromisoformat(item["at"])
            except (ValueError, KeyError, TypeError):
                continue

    def _save_state(self) -> None:
        self.paths.config.mkdir(parents=True, exist_ok=True)
        tmp = self._state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "mute_until": self.mute_until.isoformat() if self.mute_until else None,
            "played_early": [{"day": d.isoformat(), "key": k, "at": t.isoformat()}
                             for (d, k), t in sorted(self.played_early.items())],
        }))
        tmp.replace(self._state_path)

    def mute(self, until: datetime) -> None:
        """Quick mute: no azaan and no reminders until ``until`` (alarms still ring)."""
        self.mute_until = until
        self._save_state()
        self._log(f"azaan muted until {until:%a %H:%M}")

    def unmute(self) -> None:
        if self.mute_until:
            self.mute_until = None
            self._save_state()
            self._log("azaan unmuted")

    def muted(self, at: datetime) -> bool:
        return self.mute_until is not None and at < self.mute_until

    # ------------------------------------------------------------------ Custom Fajr: play now (▶ on the home screen)

    def early_play_info(self, now: datetime) -> dict | None:
        """Whether the Custom Fajr azaan may be played by hand now: only between today's Fajr and Custom Fajr."""
        now = now.astimezone(self.tz)
        sched = self.schedule(now.date())
        cf = sched.custom_fajr if sched else None
        if not cf or not cf.valid:
            return None
        fajr, target = sched.times["fajr"], cf.time
        done = self.played_early.get((now.date(), CUSTOM_FAJR))
        if done:
            return {"enabled": False, "reason": f"Already played at {self._fmt(done)}; it will not play at {self._fmt(target)}."}
        if now < fajr:
            return {"enabled": False, "reason": f"Available from Fajr ({self._fmt(fajr)}) until {self._fmt(target)}."}
        if now >= target:
            return {"enabled": False, "reason": f"Only before Custom Fajr ({self._fmt(target)})."}
        return {"enabled": True, "reason": f"Play the azaan now instead of at {self._fmt(target)}."}

    def play_custom_fajr_now(self, now: datetime) -> None:
        """Play the Custom Fajr azaan now; today's scheduled one (and its reminder) is dropped. Raises ValueError."""
        now = now.astimezone(self.tz)
        info = self.early_play_info(now)
        if info is None:
            raise ValueError("Custom Fajr is not shown today.")
        if not info["enabled"]:
            raise ValueError(info["reason"])
        p = self.settings.prayers[CUSTOM_FAJR]
        file = resolve_audio_file(self.paths.audio, p.audio_file)
        if file is None:
            raise ValueError(f"There is no azaan file for {p.label} ('{self.display_name('audio', p.audio_file)}' not found).")
        status = self.audio.play(Sound("azaan", file, p.volume, p.label, CUSTOM_FAJR))  # AudioError propagates
        self.played_early[(now.date(), CUSTOM_FAJR)] = now
        self.played_early = {k: v for k, v in self.played_early.items() if k[0] >= now.date() - timedelta(days=2)}
        self._save_state()
        self.scheduler.invalidate()
        if self.reminder and self.reminder[0] == CUSTOM_FAJR:
            self.reminder = None
        self._log(f"azaan {p.label} played early by hand: {status} (scheduled one dropped)")

    # ------------------------------------------------------------------ extra times and night mode

    def extra_times(self, d: date) -> dict[str, datetime]:
        """Imsak, Duha, Islamic midnight and last third of the night for (prayer) day ``d``."""
        sched = self.schedule(d)
        if sched is None:
            return {}
        out = {"imsak": imsak(sched.times["fajr"], self.settings.ramadan.imsak_minutes),
               "duha": duha(sched.times["sunrise"], self.settings.extras.duha_minutes)}
        nxt = self.schedule(d + timedelta(days=1))
        if nxt is not None:
            out.update(night_times(sched.times["maghrib"], nxt.times["fajr"]))
        return out

    def wake(self, now: datetime) -> None:
        """A tap during night mode brightens the screen for a while."""
        self.awake_until = now + timedelta(seconds=self.settings.night.wake_seconds)

    def night_state(self, now: datetime) -> dict:
        n = self.settings.night
        active = False
        if n.enabled:
            for d in (now.date() - timedelta(days=1), now.date()):
                sched, nxt = self.schedule(d), self.schedule(d + timedelta(days=1))
                w = night_window(d, n.mode, start=n.start, end=n.end,
                                 isha=sched.times["isha"] if sched else None,
                                 next_fajr=nxt.times["fajr"] if nxt else None,
                                 after_isha=n.after_isha_minutes, before_fajr=n.before_fajr_minutes, tz=self.tz)
                if w and w[0] <= now < w[1]:
                    active = True
        busy = self.audio.playing is not None or any(
            r.alarm_id not in {x.ref for x in self.audio.held} for r in self.alarm_clock.ringing.values())
        awake = self.awake_until is not None and now < self.awake_until
        return {"enabled": n.enabled, "active": active, "dim": active and not busy and not awake,
                "brightness": n.brightness, "hardware": self.backlight_hw}

    def tick(self, now: datetime) -> list[Event]:
        now = now.astimezone(self.tz)
        self._confirm_update(now)
        result = self.scheduler.tick(now)
        for e in result.skipped:
            self._log(f"skipped {e.kind} {e.key} at {e.at:%H:%M} (clock jumped)")
        for e in result.due:
            self._handle(e)
        self.alarm_clock.tick(now)
        self.audio.poll()
        if self.reminder and now >= self.reminder[1]:
            self.reminder = None
        if self.mute_until and now >= self.mute_until:
            self.unmute()
        if self.backlight_hw:
            night = self.night_state(now)
            self.backlight.set_percent(night["brightness"] if night["dim"] else 100)
        return result.due

    def _handle(self, e: Event) -> None:
        if e.kind == ALARM:
            self.alarm_clock.handle(e)
            return
        p = self.settings.prayers[e.key]
        if e.kind in (AZAAN, PRE_AZAN) and self.muted(e.at):
            self._log(f"{e.kind.replace('_', '-')} {p.label} muted")
            return
        if e.kind == AZAAN:
            self.reminder = None
            self._play(Sound("azaan", resolve_audio_file(self.paths.audio, p.audio_file), p.volume, p.label, e.key),
                       f"azaan {p.label}")
        elif e.kind == PRE_AZAN:
            if p.pre_azan.show:
                self.reminder = (e.key, e.at + timedelta(minutes=p.pre_azan.minutes))
            self._play(Sound("reminder", resolve_audio_file(self.paths.sounds, p.pre_azan.sound),
                             p.pre_azan.volume, p.label, e.key), f"reminder {p.label}")
        elif e.kind == IQAMA:
            self._log(f"iqama {p.label}")

    def _play(self, sound: Sound, what: str) -> None:
        try:
            status = self.audio.play(sound)
            self._log(f"{what}: {status}")
        except AudioError as exc:
            self._log(f"{what}: {exc}")

    # ------------------------------------------------------------------ actions

    def stop_audio(self) -> None:
        """The Stop button: stops the azaan/test, or stops (dismisses) a ringing alarm."""
        playing = self.audio.playing
        if playing and playing.kind == "alarm":
            self.alarm_clock.dismiss(playing.ref)
            return
        stopped = self.audio.stop()
        if stopped:
            self._log(f"stopped {stopped.kind} {stopped.label}")

    def test_azaan(self, key: str) -> str:
        """Play a prayer's azaan file at its configured volume (Test button)."""
        p = self.settings.prayers[key]
        file = resolve_audio_file(self.paths.audio, p.audio_file)
        if file is None:
            raise AudioError(f"azaan file '{self.display_name('audio', p.audio_file)}' not found")
        return self.audio.play(Sound("test", file, p.volume, p.label, key))

    # ------------------------------------------------------------------ state for the UI

    def banners(self, now: datetime) -> list[Banner]:
        out = []
        for p in self.csv_problems[:3]:
            out.append(Banner("error", "csv", p))
        if getattr(self, "using_sample", False):
            out.append(Banner("warning", "sample_csv",
                              "Sample prayer times (Vienna) – upload yours in Settings → Prayer times."))
        rb = self.updater.rolled_back()
        if rb:
            out.append(Banner("error", "update", f"The update to AzaanHome {rb['failed']} did not start and was "
                              f"undone – {rb['running']} is running. Details in Settings → Updates."))
        if getattr(self, "no_azaan_audio", False):
            out.append(Banner("info", "no_audio", "No azaan recordings. Add them in Settings → Audio."))
        sched = self.schedule(now.astimezone(self.tz).date())
        if sched and sched.custom_fajr and not sched.custom_fajr.valid:
            out.append(Banner("error", "custom_fajr", sched.custom_fajr.message))
        if not self.clock_synced:
            out.append(Banner("warning", "clock", "Clock not synchronised"))
        for msg in self.audio_problems.values():
            out.append(Banner("warning", "audio", msg))
        playing = self.audio.playing
        if playing and playing.kind == "azaan":
            for held in self.audio.held:
                if held.kind == "alarm":
                    out.append(Banner("info", "alarm_held", f"Alarm '{held.label}' is also ringing"))
        return out

    def hijri_days(self, first: date, last: date) -> list[dict]:
        """Hijri date of each day first <= day < last, with the same method, adjustment and month names as the
        home screen. A day cell shows the date of the daytime; with "change at Maghrib" the next Hijri day starts
        at that day's Maghrib (``from_maghrib``), exactly when the home screen switches."""
        h = self.settings.hijri
        names = h.month_names

        def parts(d: date) -> dict:
            x = to_hijri(d, h.method, h.adjust_days)
            return {"day": x.day, "month": x.month, "month_name": x.month_name(names), "year": x.year,
                    "text": x.format(names)}

        out, d = [], first
        while d < last:
            item = {"date": d.isoformat(), **parts(d), "from_maghrib": None}
            if h.change_at_maghrib:
                sched = self.schedule(d)
                if sched is not None:
                    item["from_maghrib"] = {"time": self.format_time(sched.times["maghrib"]),
                                            "at": sched.times["maghrib"].isoformat(), **parts(d + timedelta(days=1))}
            out.append(item)
            d += timedelta(days=1)
        return out

    def snapshot(self, now: datetime) -> dict:
        """Everything the home screen shows, as plain data."""
        now = now.astimezone(self.tz)
        s = self.settings
        sched = self.schedule(now.date())
        entries, upcoming, past = [], None, None
        maghrib = sched.times["maghrib"] if sched else None
        h = hijri_for_moment(now, maghrib=maghrib, method=s.hijri.method, adjust_days=s.hijri.adjust_days,
                             change_at_maghrib=s.hijri.change_at_maghrib)
        ramadan = ramadan_active(h, s.ramadan.mode)
        extras = self.extra_times(now.date()) if sched else {}
        if sched:
            # entries() leaves out an invalid custom Fajr (the banner explains why)
            all_entries = dict(sched.entries())
            show_extra = {"imsak": ramadan or s.extras.show_imsak, "duha": s.extras.show_duha,
                          "midnight": s.extras.show_midnight, "last_third": s.extras.show_last_third}
            for key in DISPLAY_ORDER:
                if key in show_extra:
                    if show_extra[key] and key in extras:
                        entries.append({"key": key, "label": EXTRA_NAMES[key], "time": self._fmt(extras[key]),
                                        "azaan": False, "extra": True})
                    continue
                if key not in all_entries or not s.prayers[key].visible:
                    continue
                entry = {"key": key, "label": s.prayers[key].label,
                         "time": self._fmt(all_entries[key]),
                         "azaan": s.prayers[key].azaan_enabled}
                if key == CUSTOM_FAJR:
                    entry["play"] = self.early_play_info(now)
                entries.append(entry)
            upcoming = self._neighbour(now, forward=True)
            past = self._neighbour(now, forward=False)
        playing = self.audio.playing
        forbidden = next((p for p in (sched.forbidden if sched else []) if p.contains(now)), None)
        iqama = self._iqama(now)
        return {
            "now": now.isoformat(),
            "time": now.strftime("%H:%M:%S" if s.general.clock_24h else "%I:%M:%S %p"),
            "clock": {"hm": now.strftime("%H:%M") if s.general.clock_24h else now.strftime("%I:%M").lstrip("0"),
                      "s": now.strftime("%S"),
                      "ampm": "" if s.general.clock_24h else now.strftime("%p")},
            "weekday": now.strftime("%A"),
            "date": now.strftime("%A, %d %B %Y"),
            "date_short": now.strftime("%d %B %Y"),
            "hijri": h.format(s.hijri.month_names),
            "hijri_parts": {"day": h.day, "month": h.month_name(s.hijri.month_names), "year": h.year},
            "entries": entries,
            "next": self._entry_info(upcoming, now),
            "current": self._entry_info(past, now),
            "iqama": iqama,
            "reminder": ({"key": self.reminder[0], "label": s.prayers[self.reminder[0]].label,
                          "seconds": int((self.reminder[1] - now).total_seconds())} if self.reminder else None),
            "forbidden": ({"key": forbidden.key, "seconds": int((forbidden.end - now).total_seconds())}
                          if forbidden else None),
            "playing": {"kind": playing.kind, "label": playing.label} if playing else None,
            "alarms": self.alarm_clock.snapshot(now),
            "ramadan": self._ramadan_info(now, ramadan, extras) if sched else None,
            "islamic_days": islamic_days(h, now.weekday(), friday_kahf=s.extras.friday_kahf) if s.extras.islamic_days else [],
            "dua": s.extras.dua_text if (s.extras.dua_after_azaan and playing and playing.kind == "azaan") else None,
            "weather": self.weather.summary(s.weather, now, self._fmt),
            "version": __version__,
            "setup_needed": not self.setup.done,
            "update_available": self.updater.available(),
            "calendar": self.calendar_summary(now),
            "qibla": self._qibla() if s.extras.qibla_on_home else None,
            "night": self.night_state(now),
            "mute": ({"until": self._fmt(self.mute_until), "day": self._day_label(self.mute_until, now)}
                     if self.muted(now) else None),
            "display": {"theme": s.display.theme, "pattern": s.display.pattern},
            "banners": [vars(b) for b in self.banners(now)],
        }

    def _ramadan_info(self, now: datetime, active: bool, extras: dict) -> dict:
        info = {"active": active, "countdown": None}
        if not (active and self.settings.ramadan.show_countdown and extras):
            return info
        sched = self.schedule(now.date())
        if now < extras["imsak"]:
            kind, target = "imsak", extras["imsak"]
        elif now < sched.times["maghrib"]:
            kind, target = "iftar", sched.times["maghrib"]
        else:
            tomorrow = self.extra_times(now.date() + timedelta(days=1))
            if "imsak" not in tomorrow:
                return info
            kind, target = "imsak", tomorrow["imsak"]
        info["countdown"] = {"kind": kind, "time": self._fmt(target), "seconds": int((target - now).total_seconds())}
        return info

    def _qibla(self) -> dict | None:
        loc = self.settings.location
        if loc.latitude is None or loc.longitude is None:
            return None
        b = qibla_bearing(loc.latitude, loc.longitude)
        return {"bearing": round(b, 1), "point": compass_point(b)}

    def _day_label(self, when: datetime, now: datetime) -> str:
        delta = (when.date() - now.date()).days
        return "Today" if delta == 0 else "Tomorrow" if delta == 1 else when.strftime("%a %d %b")

    def _visible_entries(self, d: date) -> list[tuple[str, datetime]]:
        sched = self.schedule(d)
        if not sched:
            return []
        return [(k, t) for k, t in sched.entries() if self.settings.prayers[k].visible]

    def _neighbour(self, now: datetime, forward: bool) -> tuple[str, datetime] | None:
        days = range(0, 3)
        for off in days:
            d = now.date() + timedelta(days=off if forward else -off)
            items = self._visible_entries(d)
            if forward:
                for k, t in items:
                    if t > now:
                        return k, t
            else:
                for k, t in reversed(items):
                    if t <= now:
                        return k, t
        return None

    def _entry_info(self, item: tuple[str, datetime] | None, now: datetime) -> dict | None:
        if item is None:
            return None
        key, when = item
        return {"key": key, "label": self.settings.prayers[key].label, "time": self._fmt(when),
                "seconds": int(abs((when - now).total_seconds()))}

    def _iqama(self, now: datetime) -> dict | None:
        """Active iqama countdown: between a prayer's azaan time and its iqama time."""
        for off in (0, -1):
            sched = self.schedule(now.date() + timedelta(days=off))
            if not sched:
                continue
            for key, when in sched.entries():
                p = self.settings.prayers[key]
                if not (p.iqama.enabled and p.iqama.show):
                    continue
                at = when + timedelta(minutes=p.iqama.minutes)
                if when <= now < at:
                    return {"key": key, "label": p.label, "time": self._fmt(at),
                            "seconds": int((at - now).total_seconds())}
        return None

    def log_event(self, message: str) -> None:
        self._log(message)

    def reload_audio_check(self) -> None:
        self._check_audio_files()

    # ------------------------------------------------------------------ updates

    def _confirm_update(self, now: datetime) -> None:
        """A version that was just switched to and has run for a while is kept (update-pending removed)."""
        if self._started_at is None:
            self._started_at = now
        if self._update_pending and now - self._started_at >= HEALTHY_AFTER:
            self._update_pending = False
            old = self.updater.confirm()
            if old:
                self._log(f"updated from AzaanHome {old} to {__version__}")

    def quiet_for_update(self, now: datetime, before: timedelta = timedelta(minutes=40),
                         after: timedelta = timedelta(minutes=10)) -> bool:
        """Nothing plays or rings, no timer runs, and no azaan, reminder, iqama or alarm is near."""
        if self.audio.playing or self.alarm_clock.ringing or self.alarm_clock.timer:
            return False
        today = now.astimezone(self.tz).date()
        for d in (today - timedelta(days=1), today, today + timedelta(days=1)):
            if any(now - after <= e.at <= now + before for e in self._events_for_day(d)):
                return False
        return True

    def auto_update_due(self, now: datetime) -> bool:
        """Automatic updates: a newer release, at night (00:00-05:00), at a quiet moment, once per version."""
        up, new = self.updater, self.updater.available()
        return (self.settings.updates.mode == "automatic" and up.kind == "release" and new is not None
                and not up.busy and up.attempted != new and 0 <= now.astimezone(self.tz).hour < 5
                and self.quiet_for_update(now))

    def start_update(self) -> None:
        """Install the available version in the background (progress in updater.status())."""
        self.updater.attempted = self.updater.available()

        def work():
            try:
                new = self.updater.install(self.paths.root)
                self._log(f"update to AzaanHome {new} installed, restarting")
            except UpdateError as exc:
                self._log(f"update failed: {exc}")

        threading.Thread(target=work, name="update", daemon=True).start()

    def calendar_summary(self, now: datetime) -> dict:
        """The calendar row on the home screen (the next event is replaced by "Busy" for devices without the PIN)."""
        c = self.settings.calendar
        g = self.gcal
        nxt = None
        if c.show_next:  # the nearer of Google's and this device's next event
            cands = [e for e in ((g.next_event(c.hidden, now) if g.connected else None),
                                 self.localcal.next_event(c.hidden, now)) if e]
            starts = lambda e: (datetime.fromisoformat(e["start"]) if not e["all_day"] else
                                datetime.combine(date.fromisoformat(e["start"][:10]), datetime.max.time(), tzinfo=self.tz))
            nxt = min(cands, key=lambda e: (not e["running"], starts(e))) if cands else None
        if nxt:
            s = datetime.fromisoformat(nxt["start"]) if not nxt["all_day"] else None
            d = (s.astimezone(self.tz).date() if s else date.fromisoformat(nxt["start"][:10]))
            today = now.astimezone(self.tz).date()
            day = "Today" if d == today else "Tomorrow" if d == today + timedelta(days=1) else f"{d:%a %d %b}"
            nxt["when"] = "now" if nxt["running"] else (f"{day} · all day" if nxt["all_day"] else f"{day} · {self._fmt(s)}")
        return {"connected": g.connected or bool(self.localcal.events), "next": nxt, "offline": g.offline(now),
                "show_next": c.show_next}

    def format_time(self, when: datetime) -> str:
        return self._fmt(when)

    def _fmt(self, when: datetime) -> str:
        if self.settings.general.clock_24h:
            return when.strftime("%H:%M")
        return when.strftime("%I:%M %p").lstrip("0")

    def _log(self, message: str) -> None:
        self.events.append((datetime.now(self.tz), message))
        log.info(message)

