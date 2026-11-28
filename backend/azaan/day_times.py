"""Turn the CSV table into concrete, time-zone aware times for a given date.

Covers: daylight-saving toggle, 29 Feb fallback, custom Fajr, Jumu'ah, forbidden periods
and the "next prayer" lookup used by the countdown.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo
from enum import Enum

from .prayer_csv import PRAYER_KEYS, PrayerTable

CUSTOM_FAJR = "custom_fajr"
JUMUAH = "jumuah"

# Display / countdown order of all entries.
ENTRY_ORDER: tuple[str, ...] = ("fajr", CUSTOM_FAJR, "sunrise", "dhuhr", JUMUAH, "asr", "maghrib", "isha")


# --------------------------------------------------------------------------- settings

class CustomFajrMode(str, Enum):
    AFTER_FAJR = "after_fajr"
    BEFORE_SUNRISE = "before_sunrise"
    FIXED = "fixed"  # a fixed clock time every day


class JumuahMode(str, Enum):
    FIXED = "fixed"  # a fixed clock time every Friday
    DHUHR_OFFSET = "dhuhr_offset"  # Dhuhr + X minutes (X may be negative)


@dataclass
class CustomFajrSettings:
    enabled: bool = False
    mode: CustomFajrMode = CustomFajrMode.AFTER_FAJR
    minutes: int = 30
    margin_minutes: int = 1  # minimum distance to Fajr and to Sunrise
    fixed_time: time = time(6, 0)  # FIXED mode only


@dataclass
class JumuahSettings:
    enabled: bool = False
    mode: JumuahMode = JumuahMode.DHUHR_OFFSET
    fixed_time: time = time(13, 0)
    offset_minutes: int = 0
    hide_dhuhr: bool = False  # on Fridays, Dhuhr is neither shown nor played


@dataclass
class ForbiddenSettings:
    """Makruh periods. ``None`` switches a period off."""

    enabled: bool = False
    after_sunrise_minutes: int | None = 15
    before_dhuhr_minutes: int | None = 6
    before_maghrib_minutes: int | None = 15


@dataclass
class TimesSettings:
    dst_enabled: bool = False  # off: CSV used as written
    dst_shift_minutes: int | None = None  # None: use the time zone's own DST offset
    custom_fajr: CustomFajrSettings = field(default_factory=CustomFajrSettings)
    jumuah: JumuahSettings = field(default_factory=JumuahSettings)
    forbidden: ForbiddenSettings = field(default_factory=ForbiddenSettings)


# --------------------------------------------------------------------------- results

@dataclass(frozen=True)
class CustomFajrResult:
    valid: bool
    time: datetime | None  # None when invalid
    min_minutes: int  # allowed range for this day
    max_minutes: int
    message: str


@dataclass(frozen=True)
class Period:
    key: str  # "after_sunrise", "before_dhuhr", "before_maghrib"
    start: datetime
    end: datetime

    def contains(self, moment: datetime) -> bool:
        return self.start <= moment < self.end


@dataclass(frozen=True)
class DaySchedule:
    date: date
    times: dict[str, datetime]  # the six CSV entries, after DST handling
    custom_fajr: CustomFajrResult | None  # None when the feature is off
    jumuah: datetime | None  # None when off or not a Friday
    forbidden: list[Period]
    hide_dhuhr: bool = False  # set on Fridays when Jumu'ah replaces Dhuhr

    def entries(self) -> list[tuple[str, datetime]]:
        """All entries of the day with a time, in display order."""
        extra = {}
        if self.custom_fajr and self.custom_fajr.valid:
            extra[CUSTOM_FAJR] = self.custom_fajr.time
        merged = dict(self.times)
        if self.jumuah:
            extra[JUMUAH] = self.jumuah
            if self.hide_dhuhr:
                merged.pop("dhuhr")
        merged.update(extra)
        return [(k, merged[k]) for k in ENTRY_ORDER if k in merged]


# --------------------------------------------------------------------------- core

def dst_shift(d: date, tz: tzinfo, settings: TimesSettings) -> timedelta:
    """Shift added to the CSV times on date ``d`` (zero when the toggle is off)."""
    if not settings.dst_enabled:
        return timedelta(0)
    zone_dst = datetime.combine(d, time(12, 0), tzinfo=tz).dst() or timedelta(0)
    if zone_dst and settings.dst_shift_minutes is not None:
        return timedelta(minutes=settings.dst_shift_minutes)
    return zone_dst


def resolve_times(table: PrayerTable, d: date, tz: tzinfo, settings: TimesSettings) -> dict[str, datetime]:
    """The six CSV times for ``d`` as aware datetimes in ``tz``."""
    shift = dst_shift(d, tz, settings)
    raw = table.for_date(d)
    return {k: (datetime.combine(d, raw[k]) + shift).replace(tzinfo=tz) for k in PRAYER_KEYS}


def _minutes_between(a: datetime, b: datetime) -> int:
    return int((b - a).total_seconds() // 60)


def custom_fajr(fajr: datetime, sunrise: datetime, cfg: CustomFajrSettings) -> CustomFajrResult:
    """Custom Fajr for one day, validated against that day's Fajr and Sunrise."""
    gap = _minutes_between(fajr, sunrise)
    lo, hi = cfg.margin_minutes, gap - cfg.margin_minutes
    if cfg.mode is CustomFajrMode.FIXED:
        # same rule as the other modes: at least `margin` after Fajr and before Sunrise
        when = datetime.combine(fajr.date(), cfg.fixed_time, tzinfo=fajr.tzinfo)
        after_fajr = int((when - fajr).total_seconds() // 60)
        if lo <= after_fajr <= hi:
            return CustomFajrResult(True, when, lo, hi, "")
        first, last = fajr + timedelta(minutes=lo), fajr + timedelta(minutes=hi)
        return CustomFajrResult(
            False, None, lo, hi,
            f"Custom Fajr (fixed {cfg.fixed_time:%H:%M}) is outside today's allowed range of "
            f"{first:%H:%M}-{last:%H:%M} (Fajr {fajr:%H:%M}, Sunrise {sunrise:%H:%M}).",
        )
    if cfg.mode is CustomFajrMode.AFTER_FAJR:
        when, ref = fajr + timedelta(minutes=cfg.minutes), "after Fajr"
    else:
        when, ref = sunrise - timedelta(minutes=cfg.minutes), "before Sunrise"
    if lo <= cfg.minutes <= hi:
        return CustomFajrResult(True, when, lo, hi, "")
    return CustomFajrResult(
        False, None, lo, hi,
        f"Custom Fajr ({cfg.minutes} min {ref}) is outside today's allowed range of {lo}-{hi} min.",
    )


def custom_fajr_year_limit(table: PrayerTable, margin_minutes: int = 1) -> int:
    """Largest offset valid on every day of the file (for the hint next to the input)."""
    gaps = []
    for md in table.ordered_days():
        t = table.rows[md]
        gaps.append((t["sunrise"].hour * 60 + t["sunrise"].minute) - (t["fajr"].hour * 60 + t["fajr"].minute))
    return min(gaps) - margin_minutes


def jumuah_time(d: date, dhuhr: datetime, cfg: JumuahSettings) -> datetime | None:
    if not cfg.enabled or d.weekday() != 4:  # Friday
        return None
    if cfg.mode is JumuahMode.FIXED:
        return datetime.combine(d, cfg.fixed_time, tzinfo=dhuhr.tzinfo)
    return dhuhr + timedelta(minutes=cfg.offset_minutes)


def forbidden_periods(times: dict[str, datetime], cfg: ForbiddenSettings) -> list[Period]:
    if not cfg.enabled:
        return []
    out = []
    if cfg.after_sunrise_minutes:
        out.append(Period("after_sunrise", times["sunrise"],
                          times["sunrise"] + timedelta(minutes=cfg.after_sunrise_minutes)))
    if cfg.before_dhuhr_minutes:
        out.append(Period("before_dhuhr", times["dhuhr"] - timedelta(minutes=cfg.before_dhuhr_minutes),
                          times["dhuhr"]))
    if cfg.before_maghrib_minutes:
        out.append(Period("before_maghrib", times["maghrib"] - timedelta(minutes=cfg.before_maghrib_minutes),
                          times["maghrib"]))
    return out


def day_schedule(table: PrayerTable, d: date, tz: tzinfo, settings: TimesSettings) -> DaySchedule:
    times = resolve_times(table, d, tz, settings)
    cf = custom_fajr(times["fajr"], times["sunrise"], settings.custom_fajr) if settings.custom_fajr.enabled else None
    jumuah = jumuah_time(d, times["dhuhr"], settings.jumuah)
    return DaySchedule(
        date=d,
        times=times,
        custom_fajr=cf,
        jumuah=jumuah,
        forbidden=forbidden_periods(times, settings.forbidden),
        hide_dhuhr=jumuah is not None and settings.jumuah.hide_dhuhr,
    )


def next_entry(table: PrayerTable, now: datetime, settings: TimesSettings,
               keys: set[str] | None = None) -> tuple[str, datetime]:
    """The next entry strictly after ``now`` (rolls over to the next day / year).

    ``now`` must be aware; its tzinfo is used as the time zone. ``keys`` limits the entries
    considered (e.g. without sunrise); default is all entries.
    """
    tz = now.tzinfo
    if tz is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(tz)
    for offset in range(0, 3):
        d = local.date() + timedelta(days=offset)
        for key, when in day_schedule(table, d, tz, settings).entries():
            if (keys is None or key in keys) and when > now:
                return key, when
    raise LookupError("no upcoming entry found")


def previous_entry(table: PrayerTable, now: datetime, settings: TimesSettings,
                   keys: set[str] | None = None) -> tuple[str, datetime]:
    """The latest entry at or before ``now`` (the "current" prayer)."""
    tz = now.tzinfo
    if tz is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(tz)
    for offset in range(0, 3):
        d = local.date() - timedelta(days=offset)
        for key, when in reversed(day_schedule(table, d, tz, settings).entries()):
            if (keys is None or key in keys) and when <= now:
                return key, when
    raise LookupError("no previous entry found")
