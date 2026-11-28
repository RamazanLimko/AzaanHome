"""Application settings: data model, validation and JSON persistence with backups.

``config/settings.json`` holds everything the user can configure (alarms come later in their own file).
Unknown keys are ignored and missing or invalid values fall back to their defaults, so old and
hand-edited files keep working. Every save writes atomically and keeps a timestamped backup.
"""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import tempfile
import types
import typing
from dataclasses import dataclass, field
from datetime import datetime, time
from enum import Enum
from pathlib import Path

from .day_times import (
    CUSTOM_FAJR,
    ENTRY_ORDER,
    JUMUAH,
    CustomFajrMode,
    CustomFajrSettings,
    ForbiddenSettings,
    JumuahMode,
    JumuahSettings,
    TimesSettings,
)
from .extras import DEFAULT_DUA
from .hijri import DEFAULT_MONTH_NAMES, HijriMethod

SCHEMA_VERSION = 1
MAX_BACKUPS = 20
HIJRI_MAX_ADJUST = 3


# --------------------------------------------------------------------------- model

@dataclass
class PreAzanSettings:
    enabled: bool = False
    minutes: int = 10
    sound: str = "reminder"
    volume: int = 50
    show: bool = True


@dataclass
class IqamaSettings:
    enabled: bool = False
    minutes: int = 15
    show: bool = True


@dataclass
class PrayerSettings:
    label: str = ""
    visible: bool = True
    azaan_enabled: bool = True
    volume: int = 80
    audio_file: str = ""
    pre_azan: PreAzanSettings = field(default_factory=PreAzanSettings)
    iqama: IqamaSettings = field(default_factory=IqamaSettings)


def default_prayers() -> dict[str, PrayerSettings]:
    labels = {"fajr": "Fajr", CUSTOM_FAJR: "Fajr (custom)", "sunrise": "Sunrise", "dhuhr": "Dhuhr",
              JUMUAH: "Jumu'ah", "asr": "Asr", "maghrib": "Maghrib", "isha": "Isha"}
    audio = {CUSTOM_FAJR: "fajr", JUMUAH: "dhuhr"}
    off_by_default = {CUSTOM_FAJR, JUMUAH, "sunrise"}
    return {
        key: PrayerSettings(
            label=labels[key],
            visible=key not in {CUSTOM_FAJR, JUMUAH},
            azaan_enabled=key not in off_by_default,
            audio_file=audio.get(key, key),
        )
        for key in ENTRY_ORDER
    }


@dataclass
class CustomFajrConfig:
    mode: CustomFajrMode = CustomFajrMode.AFTER_FAJR
    minutes: int = 30
    margin_minutes: int = 1
    fixed_time: time = time(6, 0)  # used when mode is "fixed"


@dataclass
class JumuahConfig:
    mode: JumuahMode = JumuahMode.DHUHR_OFFSET
    fixed_time: time = time(13, 0)
    offset_minutes: int = 0
    hide_dhuhr: bool = False


@dataclass
class TimesConfig:
    prayer_csv: str = "data/prayer_times.csv"
    dst_enabled: bool = False
    dst_shift_minutes: int | None = None
    custom_fajr: CustomFajrConfig = field(default_factory=CustomFajrConfig)
    jumuah: JumuahConfig = field(default_factory=JumuahConfig)
    forbidden: ForbiddenSettings = field(default_factory=ForbiddenSettings)


@dataclass
class HijriConfig:
    method: HijriMethod = HijriMethod.UMM_AL_QURA
    adjust_days: int = 0
    change_at_maghrib: bool = True
    month_names: list[str] = field(default_factory=lambda: list(DEFAULT_MONTH_NAMES))


@dataclass
class AudioConfig:
    device: str = "auto"  # mpv audio device id, "auto" = system default
    master_volume: int = 100


@dataclass
class TimerConfig:
    sound: str = ""  # file in data/sounds; "" = automatic (first file named *timer*, else *alarm*, else any)
    volume: int = 80
    auto_stop_minutes: int = 5  # the ringing timer stops by itself after this long


@dataclass
class WeatherConfig:
    enabled: bool = True
    name: str = "Vienna"  # shown in the forecast; chosen with the place search in the settings
    latitude: float = 48.2085
    longitude: float = 16.3721
    offline: str = "hide"  # without internet: "hide" the weather, or show the stored "forecast" for the hour


@dataclass
class CalendarConfig:
    show_next: bool = True  # the next event under the next-prayer card
    hidden: list[str] = field(default_factory=list)  # calendars not shown ("account|calendar id")
    default_calendar: str = ""  # for new events ("account|calendar id"); "" = the first account's primary calendar


@dataclass
class UpdatesConfig:
    mode: str = "manual"  # "manual": show that an update is available; "automatic": install it at night


@dataclass
class GeneralConfig:
    clock_24h: bool = True
    boot_catchup_minutes: int = 0  # 0 = off: no azaan for times passed before start


@dataclass
class NightModeConfig:
    enabled: bool = False
    mode: str = "prayers"  # "prayers": from Isha + X to Fajr - Y; "fixed": start/end clock times
    after_isha_minutes: int = 60
    before_fajr_minutes: int = 30
    start: time = time(22, 0)
    end: time = time(5, 0)
    brightness: int = 15  # percent while dimmed
    wake_seconds: int = 30  # a tap brightens the screen for this long


@dataclass
class RamadanConfig:
    mode: str = "auto"  # "auto": during Hijri Ramadan, "on", "off"
    imsak_minutes: int = 10  # Imsak = Fajr - X
    show_countdown: bool = True  # Iftar / Imsak countdown on the home screen


@dataclass
class ExtrasConfig:
    show_imsak: bool = False  # outside Ramadan (in Ramadan Imsak is always shown)
    show_duha: bool = False
    duha_minutes: int = 20
    show_midnight: bool = False
    show_last_third: bool = False
    islamic_days: bool = True
    friday_kahf: bool = True
    dua_after_azaan: bool = True
    dua_text: str = DEFAULT_DUA
    qibla_on_home: bool = False


@dataclass
class LocationConfig:
    latitude: float | None = None
    longitude: float | None = None


@dataclass
class DisplayConfig:
    theme: str = "dark"  # "dark" or "light" (night mode always uses dark)
    pattern: bool = True  # geometric background


@dataclass
class AppSettings:
    schema_version: int = SCHEMA_VERSION
    prayers: dict[str, PrayerSettings] = field(default_factory=default_prayers)
    times: TimesConfig = field(default_factory=TimesConfig)
    hijri: HijriConfig = field(default_factory=HijriConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    timer: TimerConfig = field(default_factory=TimerConfig)
    weather: WeatherConfig = field(default_factory=WeatherConfig)
    calendar: CalendarConfig = field(default_factory=CalendarConfig)
    updates: UpdatesConfig = field(default_factory=UpdatesConfig)
    general: GeneralConfig = field(default_factory=GeneralConfig)
    night: NightModeConfig = field(default_factory=NightModeConfig)
    ramadan: RamadanConfig = field(default_factory=RamadanConfig)
    extras: ExtrasConfig = field(default_factory=ExtrasConfig)
    location: LocationConfig = field(default_factory=LocationConfig)
    display: DisplayConfig = field(default_factory=DisplayConfig)

    def times_settings(self) -> TimesSettings:
        """Settings for the time calculations. Custom Fajr / Jumu'ah are computed when shown or played."""
        t, p = self.times, self.prayers
        return TimesSettings(
            dst_enabled=t.dst_enabled,
            dst_shift_minutes=t.dst_shift_minutes,
            custom_fajr=CustomFajrSettings(
                enabled=p[CUSTOM_FAJR].visible or p[CUSTOM_FAJR].azaan_enabled,
                mode=t.custom_fajr.mode, minutes=t.custom_fajr.minutes,
                margin_minutes=t.custom_fajr.margin_minutes, fixed_time=t.custom_fajr.fixed_time),
            jumuah=JumuahSettings(
                enabled=p[JUMUAH].visible or p[JUMUAH].azaan_enabled,
                mode=t.jumuah.mode, fixed_time=t.jumuah.fixed_time,
                offset_minutes=t.jumuah.offset_minutes, hide_dhuhr=t.jumuah.hide_dhuhr),
            forbidden=t.forbidden,
        )

    def validate(self) -> list[str]:
        """Human-readable problems; empty when the settings may be saved."""
        errs = []

        def rng(name, value, lo, hi):
            if value is not None and not lo <= value <= hi:
                errs.append(f"{name} must be between {lo} and {hi}")

        if set(self.prayers) != set(ENTRY_ORDER):
            errs.append("prayers must contain exactly: " + ", ".join(ENTRY_ORDER))
        for key, p in self.prayers.items():
            if not p.label.strip():
                errs.append(f"{key}: label must not be empty")
            rng(f"{key}: volume", p.volume, 0, 100)
            rng(f"{key}: pre-azan minutes", p.pre_azan.minutes, 1, 120)
            rng(f"{key}: pre-azan volume", p.pre_azan.volume, 0, 100)
            rng(f"{key}: iqama minutes", p.iqama.minutes, 1, 120)
        t = self.times
        rng("custom Fajr minutes", t.custom_fajr.minutes, 0, 240)
        rng("custom Fajr margin", t.custom_fajr.margin_minutes, 0, 30)
        rng("Jumu'ah offset", t.jumuah.offset_minutes, -180, 180)
        rng("DST shift", t.dst_shift_minutes, 1, 120)
        for name in ("after_sunrise_minutes", "before_dhuhr_minutes", "before_maghrib_minutes"):
            rng(f"forbidden {name.replace('_', ' ')}", getattr(t.forbidden, name), 0, 120)
        rng("Hijri adjustment", self.hijri.adjust_days, -HIJRI_MAX_ADJUST, HIJRI_MAX_ADJUST)
        if len(self.hijri.month_names) != 12 or not all(n.strip() for n in self.hijri.month_names):
            errs.append("Hijri month names: exactly 12 non-empty names required")
        rng("master volume", self.audio.master_volume, 0, 100)
        rng("timer volume", self.timer.volume, 0, 100)
        w = self.weather
        if not str(w.name).strip() or len(w.name) > 120:
            errs.append("weather location: name must be 1-120 characters")
        if w.offline not in ("hide", "forecast"):
            errs.append("weather: unknown offline mode")
        if self.updates.mode not in ("manual", "automatic"):
            errs.append("updates: mode must be manual or automatic")
        rng("weather latitude", w.latitude, -90, 90)
        rng("weather longitude", w.longitude, -180, 180)
        rng("timer auto stop minutes", self.timer.auto_stop_minutes, 1, 120)
        rng("boot catch-up minutes", self.general.boot_catchup_minutes, 0, 60)
        n = self.night
        if n.mode not in ("prayers", "fixed"):
            errs.append("night mode: unknown mode")
        rng("night mode minutes after Isha", n.after_isha_minutes, 0, 300)
        rng("night mode minutes before Fajr", n.before_fajr_minutes, 0, 300)
        rng("night brightness", n.brightness, 0, 100)
        rng("night wake seconds", n.wake_seconds, 5, 600)
        if self.ramadan.mode not in ("auto", "on", "off"):
            errs.append("Ramadan: unknown mode")
        rng("Imsak minutes", self.ramadan.imsak_minutes, 0, 60)
        rng("Duha minutes", self.extras.duha_minutes, 5, 120)
        if len(self.extras.dua_text) > 1000:
            errs.append("dua text: at most 1000 characters")
        loc = self.location
        if (loc.latitude is None) != (loc.longitude is None):
            errs.append("location: enter both latitude and longitude")
        rng("latitude", loc.latitude, -90, 90)
        rng("longitude", loc.longitude, -180, 180)
        if self.display.theme not in ("dark", "light"):
            errs.append("display: unknown theme")
        return errs


# --------------------------------------------------------------------------- (de)serialisation

def to_dict(obj):
    if dataclasses.is_dataclass(obj):
        return {f.name: to_dict(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, time):
        return obj.strftime("%H:%M")
    if isinstance(obj, dict):
        return {k: to_dict(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [to_dict(v) for v in obj]
    return obj


def _convert(tp, value, path: str, warnings: list[str]):
    origin = typing.get_origin(tp)
    if origin in (typing.Union, types.UnionType):
        args = [a for a in typing.get_args(tp) if a is not type(None)]
        if value is None:
            return None
        return _convert(args[0], value, path, warnings)
    if dataclasses.is_dataclass(tp):
        return _from_dict(tp, value, path, warnings)
    if origin is dict:
        if not isinstance(value, dict):
            raise ValueError("expected an object")
        _, vt = typing.get_args(tp)
        return {k: _convert(vt, v, f"{path}.{k}", warnings) for k, v in value.items()}
    if origin is list:
        if not isinstance(value, list):
            raise ValueError("expected a list")
        (vt,) = typing.get_args(tp)
        return [_convert(vt, v, f"{path}[{i}]", warnings) for i, v in enumerate(value)]
    if isinstance(tp, type) and issubclass(tp, Enum):
        return tp(value)
    if tp is time:
        return time.fromisoformat(value)
    if tp is bool:
        if not isinstance(value, bool):
            raise ValueError("expected true/false")
        return value
    if tp is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("expected a whole number")
        return value
    if tp is float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("expected a number")
        return float(value)
    if tp is str:
        if not isinstance(value, str):
            raise ValueError("expected text")
        return value
    raise TypeError(f"unsupported type {tp}")


def _from_dict(cls, data, path: str, warnings: list[str]):
    if not isinstance(data, dict):
        raise ValueError("expected an object")
    hints = typing.get_type_hints(cls)
    kwargs = {}
    for f in dataclasses.fields(cls):
        if f.name not in data:
            continue
        sub = f"{path}.{f.name}" if path else f.name
        try:
            kwargs[f.name] = _convert(hints[f.name], data[f.name], sub, warnings)
        except (ValueError, TypeError, KeyError) as exc:
            warnings.append(f"{sub}: {exc}; default used")
    return cls(**kwargs)


def settings_from_dict(data: dict) -> tuple[AppSettings, list[str]]:
    """Build settings from (possibly partial or outdated) JSON data. Returns (settings, warnings)."""
    warnings: list[str] = []
    if not isinstance(data, dict):
        raise ValueError("settings must be a JSON object")
    s = _from_dict(AppSettings, {k: v for k, v in data.items() if k != "prayers"}, "", warnings)
    # Prayers: keep known keys, fill missing ones (and missing fields) from defaults.
    defaults = default_prayers()
    raw = data.get("prayers") if isinstance(data.get("prayers"), dict) else {}
    prayers = {}
    for key in ENTRY_ORDER:
        if key in raw and isinstance(raw[key], dict):
            merged = {**to_dict(defaults[key]), **raw[key]}
            prayers[key] = _from_dict(PrayerSettings, merged, f"prayers.{key}", warnings)
        else:
            prayers[key] = defaults[key]
    s.prayers = prayers
    if len(s.hijri.month_names) != 12:
        warnings.append("hijri.month_names: 12 names required; defaults used")
        s.hijri.month_names = list(DEFAULT_MONTH_NAMES)
    s.schema_version = SCHEMA_VERSION
    return s, warnings


# --------------------------------------------------------------------------- store

class SettingsError(ValueError):
    pass


class SettingsStore:
    def __init__(self, config_dir: str | Path, filename: str = "settings.json"):
        self.dir = Path(config_dir)
        self.path = self.dir / filename
        self.backup_dir = self.dir / "backups"
        self.warnings: list[str] = []  # from the last load, for the event log / banner

    def load(self) -> AppSettings:
        self.warnings = []
        if not self.path.exists():
            s = AppSettings()
            self.save(s, backup=False)
            return s
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            s, self.warnings = settings_from_dict(data)
            return s
        except (OSError, ValueError) as exc:
            for backup in self.backups():
                try:
                    s, w = settings_from_dict(json.loads(backup.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    continue
                self.warnings = [f"settings.json unreadable ({exc}); restored backup {backup.name}", *w]
                return s
            self.warnings = [f"settings.json unreadable ({exc}) and no valid backup; defaults used"]
            return AppSettings()

    def save(self, settings: AppSettings, backup: bool = True) -> None:
        errs = settings.validate()
        if errs:
            raise SettingsError("; ".join(errs))
        self.dir.mkdir(parents=True, exist_ok=True)
        if backup and self.path.exists():
            self.backup_dir.mkdir(exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            shutil.copy2(self.path, self.backup_dir / f"{self.path.stem}-{stamp}.json")
            for old in self.backups()[MAX_BACKUPS:]:
                old.unlink(missing_ok=True)
        payload = json.dumps(to_dict(settings), indent=2, ensure_ascii=False)
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".settings-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def backups(self) -> list[Path]:
        """Backups, newest first."""
        if not self.backup_dir.exists():
            return []
        return sorted(self.backup_dir.glob(f"{self.path.stem}-*.json"), reverse=True)
