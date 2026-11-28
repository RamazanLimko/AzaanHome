from datetime import time

import pytest

from azaan.prayer_csv import (
    CsvFormatError,
    detect_dst_shifts,
    load_prayer_csv,
    normalize_to_standard_time,
    parse_day,
    parse_time,
    write_prayer_csv,
)


def make_csv(rows=None, delimiter=",", header=True, skip=(), extra=()):
    """Build a synthetic full-year CSV with smooth times (no DST)."""
    from azaan.prayer_csv import all_calendar_days

    lines = [delimiter.join(["date", "fajr", "sunrise", "dhuhr", "asr", "maghrib", "isha"])] if header else []
    for i, (m, d) in enumerate(all_calendar_days()):
        if (m, d) == (2, 29) or (m, d) in skip:
            continue
        name = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][m - 1]
        vals = rows.get((m, d)) if rows else None
        vals = vals or ["05:00", "06:30", "12:00", "15:00", "18:00", "19:30"]
        lines.append(delimiter.join([f"{name} {d}", *vals]))
    lines.extend(extra)
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- parsing


@pytest.mark.parametrize("value,expected", [
    ("Jan 1", (1, 1)), ("January 1", (1, 1)), ("1 Jan", (1, 1)), ("01-01", (1, 1)),
    ("1.1.", (1, 1)), ("31/12", (12, 31)), ("Dez 24", (12, 24)), ("29 Feb", (2, 29)), ("Mär 3", (3, 3)),
])
def test_parse_day(value, expected):
    assert parse_day(value) == expected


@pytest.mark.parametrize("value", ["", "Foo 1", "Feb 30", "01-13", "Jan"])
def test_parse_day_invalid(value):
    with pytest.raises(CsvFormatError):
        parse_day(value)


def test_parse_time():
    assert parse_time("6:07") == time(6, 7)
    assert parse_time("06:07:30") == time(6, 7)
    for bad in ("24:00", "6.07", "", "06:60"):
        with pytest.raises(CsvFormatError):
            parse_time(bad)


# ---------------------------------------------------------------- sample file


def test_sample_loads(sample_result, sample):
    assert sample_result.errors == []
    assert len(sample.rows) == 365
    assert not sample.has_feb29
    assert sample.for_day(1, 1)["fajr"] == time(5, 51)
    assert sample.for_day(12, 31)["isha"] == time(17, 57)


def test_sample_feb29_falls_back_to_feb28(sample):
    assert sample.for_day(2, 29) == sample.for_day(2, 28)


def test_sample_dst_shifts_detected(sample_result):
    shifts = [(s.before, s.after, s.minutes) for s in sample_result.dst_shifts]
    assert shifts == [((3, 28), (3, 29), 60), ((10, 24), (10, 25), -60)]
    texts = " ".join(w.message for w in sample_result.warnings)
    assert "summer time starts on Mar 29" in texts
    assert "summer time ends on Oct 25" in texts


def test_sample_has_no_step_warnings(sample_result):
    assert not [w for w in sample_result.warnings if "moves" in w.message]


# ---------------------------------------------------------------- validation


def test_semicolon_and_no_header():
    res = load_prayer_csv(None, text=make_csv(delimiter=";", header=False))
    assert res.ok and len(res.table.rows) == 365


def test_bom_and_feb29_row():
    text = "﻿" + make_csv(extra=["Feb 29,05:01,06:31,12:01,15:01,18:01,19:31"])
    res = load_prayer_csv(None, text=text)
    assert res.ok and res.table.has_feb29
    assert res.table.for_day(2, 29)["fajr"] == time(5, 1)


def test_missing_dates_reported_as_range():
    res = load_prayer_csv(None, text=make_csv(skip={(3, 1), (3, 2), (3, 3), (7, 4)}))
    assert not res.ok and res.table is None
    msgs = [e.message for e in res.errors]
    assert "missing date(s): Mar 1 - Mar 3" in msgs
    assert "missing date(s): Jul 4" in msgs


def test_bad_order_and_bad_time_have_line_numbers():
    rows = {(1, 2): ["05:00", "04:00", "12:00", "15:00", "18:00", "19:30"],
            (1, 3): ["05:00", "xx", "12:00", "15:00", "18:00", "19:30"]}
    res = load_prayer_csv(None, text=make_csv(rows))
    lines = {e.line for e in res.errors if e.line is not None}
    assert lines == {3, 4}
    # the rejected rows also show up as missing dates
    assert "missing date(s): Jan 2 - Jan 3" in [e.message for e in res.errors]
    assert any("must be in order" in e.message for e in res.errors)
    assert any("sunrise: invalid time 'xx'" in e.message for e in res.errors)


def test_duplicate_and_short_row():
    res = load_prayer_csv(None, text=make_csv(extra=["Jan 1,05:00,06:30,12:00,15:00,18:00,19:30",
                                                     "Jan 2,05:00"]))
    msgs = [e.message for e in res.errors]
    assert any("Jan 1 appears twice (first on line 2)" in m for m in msgs)
    assert any("expected 7 columns" in m for m in msgs)


def test_step_warning():
    res = load_prayer_csv(None, text=make_csv({(5, 5): ["05:10", "06:30", "12:00", "15:00", "18:00", "19:30"]}))
    assert res.ok
    assert any("fajr moves +10 min from May 4 to May 5" in w.message for w in res.warnings)


# ---------------------------------------------------------------- normalisation


def test_normalize_sample_to_winter_time(sample):
    norm = normalize_to_standard_time(sample)
    assert detect_dst_shifts(norm) == []
    assert norm.for_day(1, 1) == sample.for_day(1, 1)
    assert norm.for_day(12, 31) == sample.for_day(12, 31)
    assert norm.for_day(3, 29)["dhuhr"] == time(11, 59)  # 12:59 in the file
    assert norm.for_day(10, 24)["dhuhr"] == time(11, 39)  # 12:39 in the file
    assert norm.for_day(10, 25) == sample.for_day(10, 25)


def test_normalize_southern_hemisphere():
    # DST over New Year: file is +1 h from Jan 1 to Apr 4 and from Oct 4 to Dec 31.
    winter = ["05:00", "06:30", "12:00", "15:00", "18:00", "19:30"]
    summer = ["06:00", "07:30", "13:00", "16:00", "19:00", "20:30"]
    from azaan.prayer_csv import all_calendar_days

    rows = {md: (summer if md < (4, 5) or md >= (10, 4) else winter) for md in all_calendar_days()}
    res = load_prayer_csv(None, text=make_csv(rows))
    assert res.ok and len(res.dst_shifts) == 2
    norm = normalize_to_standard_time(res.table)
    assert {tuple(t.strftime("%H:%M") for t in norm.rows[md].values()) for md in norm.rows} == {tuple(winter)}


def test_write_roundtrip(tmp_path, sample):
    out = tmp_path / "out.csv"
    write_prayer_csv(sample, out)
    again = load_prayer_csv(out)
    assert again.ok and again.table.rows == sample.rows
