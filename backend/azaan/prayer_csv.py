"""Load, validate, normalise and write the yearly prayer-times CSV.

The file has one row per calendar day without a year (1 Jan - 31 Dec, 29 Feb optional).
Column 1 is the date, followed by fajr, sunrise, dhuhr, asr, maghrib and isha,
matched by position (header names are ignored).
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, time, timedelta
from pathlib import Path
from typing import Iterable

PRAYER_KEYS: tuple[str, ...] = ("fajr", "sunrise", "dhuhr", "asr", "maghrib", "isha")

# Reference leap year used to enumerate calendar days and do date arithmetic.
_REF_YEAR = 2024

# Maximum day-to-day change (minutes) before a warning is raised.
STEP_WARNING_MINUTES = 6

_MONTHS = {
    # English
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
    # German
    "januar": 1, "jän": 1, "jänner": 1, "februar": 2, "mär": 3, "mrz": 3, "märz": 3,
    "mai": 5, "juni": 6, "juli": 7, "okt": 10, "oktober": 10, "dez": 12, "dezember": 12,
}

_TIME_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\s*$")
_NAME_DAY_RE = re.compile(r"^\s*([^\W\d_]+)\.?\s+(\d{1,2})\.?\s*$", re.UNICODE)   # Jan 1
_DAY_NAME_RE = re.compile(r"^\s*(\d{1,2})\.?\s+([^\W\d_]+)\.?\s*$", re.UNICODE)   # 1 Jan
_NUMERIC_RE = re.compile(r"^\s*(\d{1,2})\s*[.\-/]\s*(\d{1,2})\s*\.?\s*$")          # 01-01, 1.1., 01/01


class CsvFormatError(ValueError):
    """Raised for a single value that cannot be parsed."""


@dataclass(frozen=True)
class CsvIssue:
    level: str  # "error" or "warning"
    line: int | None  # 1-based line number in the file, None for file-level issues
    message: str

    def __str__(self) -> str:
        where = f"Line {self.line}: " if self.line is not None else ""
        return f"{self.level.upper()}: {where}{self.message}"


@dataclass(frozen=True)
class DstShift:
    """A detected jump of all prayer times between two consecutive days."""

    before: tuple[int, int]  # (month, day) of the last day before the jump
    after: tuple[int, int]  # (month, day) of the first day after the jump
    minutes: int  # +60 when summer time starts, -60 when it ends


def parse_time(value: str) -> time:
    m = _TIME_RE.match(value or "")
    if not m:
        raise CsvFormatError(f"invalid time '{value}' (expected HH:MM)")
    h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    if h > 23 or mi > 59 or s > 59:
        raise CsvFormatError(f"invalid time '{value}'")
    return time(h, mi)


def parse_day(value: str) -> tuple[int, int]:
    """Parse a date without year. Returns (month, day).

    Accepted: ``Jan 1``, ``January 1``, ``1 Jan``, ``01-01``, ``1.1.``, ``01/01``
    (numeric forms are day first).
    """
    value = (value or "").strip()
    month = day = None
    if m := _NAME_DAY_RE.match(value):
        month, day = _MONTHS.get(m.group(1).lower()), int(m.group(2))
    elif m := _DAY_NAME_RE.match(value):
        day, month = int(m.group(1)), _MONTHS.get(m.group(2).lower())
    elif m := _NUMERIC_RE.match(value):
        day, month = int(m.group(1)), int(m.group(2))
    if month is None or day is None:
        raise CsvFormatError(f"invalid date '{value}' (expected e.g. 'Jan 1' or '01-01')")
    try:
        date(_REF_YEAR, month, day)
    except ValueError:
        raise CsvFormatError(f"invalid date '{value}'") from None
    return month, day


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def _from_minutes(total: int) -> time:
    total %= 24 * 60
    return time(total // 60, total % 60)


def all_calendar_days() -> list[tuple[int, int]]:
    """All (month, day) pairs of a leap year, 1 Jan to 31 Dec."""
    d, out = date(_REF_YEAR, 1, 1), []
    while d.year == _REF_YEAR:
        out.append((d.month, d.day))
        d += timedelta(days=1)
    return out


def _day_name(md: tuple[int, int]) -> str:
    return date(_REF_YEAR, *md).strftime("%b %-d")


@dataclass
class PrayerTable:
    """Prayer times per calendar day, exactly as found in the file."""

    rows: dict[tuple[int, int], dict[str, time]] = field(default_factory=dict)

    @property
    def has_feb29(self) -> bool:
        return (2, 29) in self.rows

    def for_day(self, month: int, day: int) -> dict[str, time]:
        """Times for a calendar day. 29 Feb falls back to 28 Feb if missing."""
        key = (month, day)
        if key == (2, 29) and key not in self.rows:
            key = (2, 28)
        return dict(self.rows[key])

    def for_date(self, d: date) -> dict[str, time]:
        return self.for_day(d.month, d.day)

    def ordered_days(self) -> list[tuple[int, int]]:
        return [md for md in all_calendar_days() if md in self.rows]


@dataclass
class LoadResult:
    table: PrayerTable | None  # None when there are errors
    errors: list[CsvIssue]
    warnings: list[CsvIssue]
    dst_shifts: list[DstShift]

    @property
    def ok(self) -> bool:
        return not self.errors


def _detect_delimiter(text: str) -> str:
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    counts = {d: first.count(d) for d in (";", ",", "\t")}
    return max(counts, key=counts.get) if any(counts.values()) else ","


def detect_dst_shifts(table: PrayerTable) -> list[DstShift]:
    """Find days where *all* times jump by roughly one hour (a DST change baked into the file)."""
    shifts = []
    days = table.ordered_days()
    for a, b in zip(days, days[1:]):
        deltas = [_minutes(table.rows[b][k]) - _minutes(table.rows[a][k]) for k in PRAYER_KEYS]
        if all(45 <= x <= 75 for x in deltas) or all(-75 <= x <= -45 for x in deltas):
            shifts.append(DstShift(a, b, 60 if deltas[0] > 0 else -60))
    return shifts


def load_prayer_csv(source: str | Path | io.TextIOBase, *, text: str | None = None) -> LoadResult:
    """Load and validate a prayer-times CSV from a path, a file object or ``text=``."""
    if text is None:
        if isinstance(source, (str, Path)):
            text = Path(source).read_text(encoding="utf-8-sig")
        else:
            text = source.read()
    text = text.lstrip("﻿")

    errors: list[CsvIssue] = []
    warnings: list[CsvIssue] = []
    rows: dict[tuple[int, int], dict[str, time]] = {}
    line_of: dict[tuple[int, int], int] = {}

    reader = csv.reader(io.StringIO(text), delimiter=_detect_delimiter(text))
    header_checked = False
    for line_no, cells in enumerate(reader, start=1):
        cells = [c.strip() for c in cells]
        if not any(cells):
            continue
        if not header_checked:
            header_checked = True
            # A header row is one whose second cell is not a time.
            if len(cells) < 2 or not _TIME_RE.match(cells[1]):
                continue
        if len(cells) < 1 + len(PRAYER_KEYS):
            errors.append(CsvIssue("error", line_no,
                                   f"expected {1 + len(PRAYER_KEYS)} columns, found {len(cells)}"))
            continue
        try:
            md = parse_day(cells[0])
        except CsvFormatError as exc:
            errors.append(CsvIssue("error", line_no, str(exc)))
            continue
        times: dict[str, time] = {}
        for key, value in zip(PRAYER_KEYS, cells[1:1 + len(PRAYER_KEYS)]):
            try:
                times[key] = parse_time(value)
            except CsvFormatError as exc:
                errors.append(CsvIssue("error", line_no, f"{key}: {exc}"))
        if len(times) != len(PRAYER_KEYS):
            continue
        if md in rows:
            errors.append(CsvIssue("error", line_no,
                                   f"{_day_name(md)} appears twice (first on line {line_of[md]})"))
            continue
        mins = [_minutes(times[k]) for k in PRAYER_KEYS]
        if any(a >= b for a, b in zip(mins, mins[1:])):
            order = " < ".join(PRAYER_KEYS)
            errors.append(CsvIssue("error", line_no, f"{_day_name(md)}: times must be in order {order}"))
            continue
        rows[md] = times
        line_of[md] = line_no

    missing = [md for md in all_calendar_days() if md not in rows and md != (2, 29)]
    for start, end in _ranges(missing):
        label = _day_name(start) if start == end else f"{_day_name(start)} - {_day_name(end)}"
        errors.append(CsvIssue("error", None, f"missing date(s): {label}"))

    table = PrayerTable(rows)
    shifts = detect_dst_shifts(table)
    shift_days = {s.after for s in shifts}
    for s in shifts:
        kind = "starts" if s.minutes > 0 else "ends"
        warnings.append(CsvIssue("warning", line_of.get(s.after),
                                 f"summer time {kind} on {_day_name(s.after)} (all times move "
                                 f"{s.minutes:+d} min). The file already contains daylight saving: "
                                 f"keep 'Apply daylight saving' off, or normalise the file to winter time."))

    days = table.ordered_days()
    for a, b in zip(days, days[1:]):
        if b in shift_days:
            continue
        for key in PRAYER_KEYS:
            delta = _minutes(rows[b][key]) - _minutes(rows[a][key])
            if abs(delta) > STEP_WARNING_MINUTES:
                warnings.append(CsvIssue("warning", line_of.get(b),
                                         f"{key} moves {delta:+d} min from {_day_name(a)} to {_day_name(b)}"))

    if not table.has_feb29 and not missing:
        warnings.append(CsvIssue("warning", None, "no row for Feb 29: Feb 28 is used in leap years"))

    return LoadResult(None if errors else table, errors, warnings, shifts)


def _ranges(days: list[tuple[int, int]]) -> Iterable[tuple[tuple[int, int], tuple[int, int]]]:
    """Group consecutive calendar days into (first, last) ranges."""
    if not days:
        return []
    order = {md: i for i, md in enumerate(all_calendar_days())}
    out, start, prev = [], days[0], days[0]
    for md in days[1:]:
        if order[md] - order[prev] > 1 and not (prev == (2, 28) and md == (3, 1)):
            out.append((start, prev))
            start = md
        prev = md
    out.append((start, prev))
    return out


def normalize_to_standard_time(table: PrayerTable) -> PrayerTable:
    """Remove a DST shift baked into the file, giving standard (winter) time all year.

    Days between a detected "summer time starts" jump and the following "ends" jump are moved
    back by the jump size. Files without detected shifts are returned unchanged (as a copy).
    """
    shifts = detect_dst_shifts(table)
    days = table.ordered_days()
    offset, offsets = 0, {}
    starts = {s.after: s.minutes for s in shifts}
    for md in days:
        offset += starts.get(md, 0)
        offsets[md] = offset
    # Standard time is the lowest segment; this also handles DST over New Year (southern hemisphere).
    base = min(offsets.values(), default=0)
    out = {}
    for md in days:
        shift = offsets[md] - base
        out[md] = {k: _from_minutes(_minutes(t) - shift) for k, t in table.rows[md].items()}
    return PrayerTable(out)


def write_prayer_csv(table: PrayerTable, path: str | Path) -> None:
    """Write a table in the canonical format (``Jan 1,HH:MM,...``)."""
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["date", *PRAYER_KEYS])
        for md in table.ordered_days():
            w.writerow([_day_name(md), *(table.rows[md][k].strftime("%H:%M") for k in PRAYER_KEYS)])
