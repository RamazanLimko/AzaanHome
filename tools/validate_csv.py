#!/usr/bin/env python3
"""Validate a prayer-times CSV and print errors, warnings and detected DST shifts.

Usage: python3 tools/validate_csv.py data/AzaanTimesSample.csv
Exit code 0 when the file is usable, 1 when it has errors.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from azaan.day_times import custom_fajr_year_limit  # noqa: E402
from azaan.prayer_csv import load_prayer_csv  # noqa: E402


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    result = load_prayer_csv(sys.argv[1])
    for issue in result.errors + result.warnings:
        print(issue)
    if result.ok:
        t = result.table
        print(f"OK: {len(t.rows)} days, Feb 29 {'present' if t.has_feb29 else 'missing (Feb 28 used)'}")
        print(f"Custom Fajr: offsets up to {custom_fajr_year_limit(t)} min are valid on every day")
        if result.dst_shifts:
            print("File contains daylight saving: keep 'Apply daylight saving' OFF or normalise it.")
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
