#!/usr/bin/env python3
"""Calculate a prayer-times CSV (one year, dates without year) for any place.

The times are calculated astronomically, so they are only a starting point: use your mosque's official timetable
when you have one. The sample file that ships with AzaanHome (defaults/prayer_times_sample.csv) is made with:

    python3 tools/make_sample_csv.py --lat 48.2085 --lon 16.3721 --tz Europe/Vienna --year 2026 \\
        > defaults/prayer_times_sample.csv

Methods (Fajr angle / Isha angle or minutes after Maghrib):
    mwl      Muslim World League              18° / 17°
    isna     Islamic Society of North America 15° / 15°
    egypt    Egyptian General Authority       19.5° / 17.5°
    makkah   Umm al-Qura, Makkah              18.5° / 90 min
    karachi  University of Islamic Sciences   18° / 18°
    diyanet  Turkey (Diyanet)                 18° / 17°
Asr: shadow factor 1 (Shafi'i, Maliki, Hanbali) or 2 (--hanafi). Times include daylight saving time of --tz.
Where the sun does not go deep enough below the horizon in summer, Fajr and Isha use the "angle-based" rule
(a part of the night proportional to the angle).

The calculation is in backend/azaan/praycalc.py (also used by the app: Settings → Prayer times).
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from azaan.praycalc import METHODS, year_csv  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lat", type=float, required=True)
    ap.add_argument("--lon", type=float, required=True)
    ap.add_argument("--tz", required=True, help="IANA time zone, e.g. Europe/Vienna")
    ap.add_argument("--year", type=int, default=date.today().year, help="year for daylight saving time")
    ap.add_argument("--method", choices=sorted(METHODS), default="mwl")
    ap.add_argument("--hanafi", action="store_true", help="Asr with shadow factor 2")
    ap.add_argument("--elevation", type=float, default=0, help="metres above sea level")
    ap.add_argument("--standard-time", action="store_true",
                    help="no daylight saving in the file (turn on 'Apply daylight saving' in the app)")
    a = ap.parse_args()
    sys.stdout.write(year_csv(a.lat, a.lon, a.tz, a.year, a.method, a.hanafi, a.standard_time, a.elevation))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
