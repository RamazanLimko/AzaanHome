#!/usr/bin/env python3
"""Convert a prayer-times CSV that contains a DST shift into standard (winter) time all year.

Usage: python3 tools/normalize_csv.py INPUT.csv OUTPUT.csv
Use the output with 'Apply daylight saving' ON; it then works in every year.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from azaan.prayer_csv import detect_dst_shifts, load_prayer_csv, normalize_to_standard_time, write_prayer_csv  # noqa: E402


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    result = load_prayer_csv(sys.argv[1])
    if not result.ok:
        for issue in result.errors:
            print(issue)
        return 1
    if not result.dst_shifts:
        print("No DST shift detected; the file is already in one time standard. Nothing to do.")
        return 0
    out = normalize_to_standard_time(result.table)
    assert not detect_dst_shifts(out)
    write_prayer_csv(out, sys.argv[2])
    for s in result.dst_shifts:
        print(f"removed shift {s.minutes:+d} min starting {s.after[1]:02d}.{s.after[0]:02d}.")
    print(f"written {sys.argv[2]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
