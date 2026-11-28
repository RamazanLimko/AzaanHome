"""Optional extras: extra times (Imsak, Duha, Islamic midnight, last third of the night), Qibla direction,
Islamic days, Ramadan detection and the night-mode window. Pure functions, no state.
"""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta

from .hijri import HijriDate

KAABA = (21.422487, 39.826206)  # latitude, longitude

DEFAULT_DUA = ("اللَّهُمَّ رَبَّ هَذِهِ الدَّعْوَةِ التَّامَّةِ، وَالصَّلَاةِ الْقَائِمَةِ، آتِ مُحَمَّدًا الْوَسِيلَةَ "
               "وَالْفَضِيلَةَ، وَابْعَثْهُ مَقَامًا مَحْمُودًا الَّذِي وَعَدْتَهُ")

EXTRA_KEYS = ("imsak", "duha", "midnight", "last_third")
EXTRA_NAMES = {"imsak": "Imsak", "duha": "Duha", "midnight": "Islamic midnight", "last_third": "Last third"}
EXTRA_LONG_NAMES = {**EXTRA_NAMES, "last_third": "Last third of the night"}  # settings and alarm lists


# --------------------------------------------------------------------------- extra times

def imsak(fajr: datetime, minutes: int) -> datetime:
    return fajr - timedelta(minutes=minutes)


def duha(sunrise: datetime, minutes: int) -> datetime:
    return sunrise + timedelta(minutes=minutes)


def night_times(maghrib: datetime, next_fajr: datetime) -> dict[str, datetime]:
    """Islamic midnight (half of the night) and the start of its last third, night = Maghrib to next Fajr."""
    night = next_fajr - maghrib
    return {"midnight": maghrib + night / 2, "last_third": maghrib + night * 2 / 3}


# --------------------------------------------------------------------------- Qibla

COMPASS = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")


def qibla_bearing(lat: float, lon: float) -> float:
    """Initial great-circle bearing from (lat, lon) to the Kaaba, degrees clockwise from true north."""
    p1, p2 = math.radians(lat), math.radians(KAABA[0])
    dl = math.radians(KAABA[1] - lon)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def compass_point(bearing: float) -> str:
    return COMPASS[int((bearing % 360) / 22.5 + 0.5) % 16]


# --------------------------------------------------------------------------- Islamic days and Ramadan

def islamic_days(h: HijriDate, weekday: int, *, friday_kahf: bool = True) -> list[str]:
    """Notes for the home screen. Only widely observed days; ``weekday`` 0 = Monday."""
    notes = []
    m, d = h.month, h.day
    if m == 1 and d == 1:
        notes.append("Islamic New Year")
    if m == 1 and d == 10:
        notes.append("Day of Ashura")
    if m == 9:
        notes.append(f"Ramadan · day {d}")
        if d >= 21:
            notes.append("Last ten nights of Ramadan")
    if m == 10 and d == 1:
        notes.append("Eid al-Fitr")
    if m == 12 and 1 <= d <= 8:
        notes.append("First ten days of Dhu al-Hijjah")
    if m == 12 and d == 9:
        notes.append("Day of Arafah")
    if m == 12 and d == 10:
        notes.append("Eid al-Adha")
    if m == 12 and 11 <= d <= 13:
        notes.append("Days of Tashriq")
    if 13 <= d <= 15 and m != 9 and not (m == 12 and d == 13):
        notes.append("White Days (fasting)")
    if friday_kahf and weekday == 4:
        notes.append("Friday · Surah Al-Kahf")
    return notes


def ramadan_active(h: HijriDate, mode: str) -> bool:
    if mode == "on":
        return True
    if mode == "off":
        return False
    return h.month == 9


# --------------------------------------------------------------------------- night mode

def night_window(d: date, mode: str, *, start: time, end: time, isha: datetime | None, next_fajr: datetime | None,
                 after_isha: int, before_fajr: int, tz) -> tuple[datetime, datetime] | None:
    """Night-mode period that *starts* on day ``d`` (evening of d to morning of d+1)."""
    if mode == "prayers":
        if isha is None or next_fajr is None:
            return None
        s, e = isha + timedelta(minutes=after_isha), next_fajr - timedelta(minutes=before_fajr)
    else:
        s = datetime.combine(d, start, tzinfo=tz)
        e = datetime.combine(d + timedelta(days=1) if end <= start else d, end, tzinfo=tz)
    return (s, e) if e > s else None
