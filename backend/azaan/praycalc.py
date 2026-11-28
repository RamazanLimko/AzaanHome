"""Prayer times calculated astronomically for any place: a starting point when a mosque's timetable is missing.

Used by Settings → Prayer times → *Calculate for a place*, the setup guide and tools/make_sample_csv.py.
Formulas after PrayTimes.org (sun position from the U.S. Naval Observatory's approximate solar coordinates);
Fajr and Isha use the "angle-based" rule where the sun does not go deep enough below the horizon in summer.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

# method: (Fajr angle, Isha angle or "<minutes>min" after Maghrib)
METHODS = {"mwl": (18, 17), "isna": (15, 15), "egypt": (19.5, 17.5), "makkah": (18.5, "90min"),
           "karachi": (18, 18), "diyanet": (18, 17)}


def _sun(jd: float) -> tuple[float, float]:
    """Declination (degrees) and equation of time (hours) for the Julian day ``jd``."""
    d = jd - 2451545.0
    g = math.radians((357.529 + 0.98560028 * d) % 360)
    q = (280.459 + 0.98564736 * d) % 360
    lam = math.radians((q + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g)) % 360)
    e = math.radians(23.439 - 0.00000036 * d)
    ra = math.degrees(math.atan2(math.cos(e) * math.sin(lam), math.cos(lam))) / 15 % 24
    decl = math.degrees(math.asin(math.sin(e) * math.sin(lam)))
    eqt = q / 15 - ra
    eqt = (eqt + 12) % 24 - 12
    return decl, eqt


def _hour_angle(angle: float, lat: float, decl: float) -> float | None:
    """Hours between noon and the moment the sun is ``angle`` degrees below the horizon (None: never)."""
    la, de = math.radians(lat), math.radians(decl)
    x = (-math.sin(math.radians(angle)) - math.sin(de) * math.sin(la)) / (math.cos(de) * math.cos(la))
    return None if abs(x) > 1 else math.degrees(math.acos(x)) / 15


def _asr_hour_angle(factor: int, lat: float, decl: float) -> float:
    alt = math.atan(1 / (factor + math.tan(math.radians(abs(lat - decl)))))  # sun altitude at Asr
    la, de = math.radians(lat), math.radians(decl)
    x = (math.sin(alt) - math.sin(de) * math.sin(la)) / (math.cos(de) * math.cos(la))
    return math.degrees(math.acos(max(-1.0, min(1.0, x)))) / 15


def day_times(d: date, lat: float, lon: float, utc_offset: float, fajr_angle: float, isha, asr_factor: int,
              elevation: float = 0) -> dict[str, float]:
    """Prayer times of one day in local hours (``utc_offset`` hours from UTC)."""
    jd = datetime(d.year, d.month, d.day, 12, tzinfo=timezone.utc).toordinal() + 1721424.5 - lon / 360
    decl, eqt = _sun(jd)
    noon = 12 + utc_offset - lon / 15 - eqt
    horizon = 0.833 + 0.0347 * math.sqrt(elevation)
    ha_sun = _hour_angle(horizon, lat, decl) or 0.0
    sunrise, sunset = noon - ha_sun, noon + ha_sun
    night = 24 - (sunset - sunrise)

    def below(angle: float, before: bool) -> float:
        ha = _hour_angle(angle, lat, decl)
        portion = angle / 60 * night  # angle-based rule for high latitudes
        if ha is None or ha - ha_sun > portion:
            return sunrise - portion if before else sunset + portion
        return noon - ha if before else noon + ha

    fajr = below(fajr_angle, True)
    isha_t = sunset + int(isha[:-3]) / 60 if isinstance(isha, str) else below(isha, False)
    return {"fajr": fajr, "sunrise": sunrise, "dhuhr": noon, "asr": noon + _asr_hour_angle(asr_factor, lat, decl),
            "maghrib": sunset, "isha": isha_t}


def hhmm(hours: float) -> str:
    m = int(round(hours * 60)) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


METHOD_LABELS = {
    "mwl": "Muslim World League",
    "isna": "Islamic Society of North America (ISNA)",
    "egypt": "Egyptian General Authority of Survey",
    "makkah": "Umm al-Qura, Makkah",
    "karachi": "University of Islamic Sciences, Karachi",
    "diyanet": "Diyanet (Turkey)",
}

# the method most mosques in a country use (by ISO country code); everything else: Muslim World League
COUNTRY_METHODS = {
    "TR": "diyanet", "SA": "makkah", "AE": "makkah", "QA": "makkah", "KW": "makkah", "BH": "makkah", "OM": "makkah",
    "YE": "makkah", "US": "isna", "CA": "isna", "EG": "egypt", "SY": "egypt", "LB": "egypt", "IQ": "egypt",
    "JO": "egypt", "SD": "egypt", "LY": "egypt", "MY": "egypt", "PK": "karachi", "IN": "karachi", "BD": "karachi",
    "AF": "karachi",
}
HANAFI_COUNTRIES = {"TR", "PK", "IN", "BD", "AF"}


def suggest(country_code: str | None) -> dict:
    """Method and Asr school most likely used in a country."""
    cc = (country_code or "").upper()
    return {"method": COUNTRY_METHODS.get(cc, "mwl"), "hanafi": cc in HANAFI_COUNTRIES}


def year_csv(lat: float, lon: float, tz_name: str, year: int, method: str = "mwl", hanafi: bool = False,
             standard_time: bool = False, elevation: float = 0) -> str:
    """A whole year as the app's CSV (dates without year, 29 Feb left out).

    ``standard_time``: times without daylight saving (the app adds the summer hour with "Apply daylight saving",
    so the file is right in every year); otherwise the daylight-saving dates of ``year`` are written in.
    """
    tz = ZoneInfo(tz_name)
    fajr_angle, isha = METHODS[method]
    out = [" ,fajr,sunrise,dhuhr,asr,maghrib,isha"]
    d = date(year, 1, 1)
    while d.year == year:
        if not (d.month == 2 and d.day == 29):
            noon = datetime(d.year, d.month, d.day, 12)
            off = tz.utcoffset(noon) - (tz.dst(noon) or timedelta(0)) if standard_time else tz.utcoffset(noon)
            t = day_times(d, lat, lon, off.total_seconds() / 3600, fajr_angle, isha, 2 if hanafi else 1, elevation)
            out.append(f"{d:%b} {d.day}," + ",".join(hhmm(t[k]) for k in ("fajr", "sunrise", "dhuhr", "asr", "maghrib", "isha")))
        d += timedelta(days=1)
    return "\n".join(out) + "\n"
