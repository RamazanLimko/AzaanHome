from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from azaan.day_times import (
    CustomFajrMode,
    CustomFajrSettings,
    ForbiddenSettings,
    JumuahMode,
    JumuahSettings,
    TimesSettings,
    custom_fajr,
    custom_fajr_year_limit,
    day_schedule,
    next_entry,
    previous_entry,
    resolve_times,
)
from azaan.prayer_csv import PRAYER_KEYS, normalize_to_standard_time

VIENNA = ZoneInfo("Europe/Vienna")


def at(d, hh, mm, tz=VIENNA):
    return datetime.combine(d, time(hh, mm), tzinfo=tz)


# ---------------------------------------------------------------- DST toggle


def test_dst_off_uses_csv_as_written(sample):
    s = TimesSettings(dst_enabled=False)
    t = resolve_times(sample, date(2026, 7, 1), VIENNA, s)
    assert t["dhuhr"] == at(date(2026, 7, 1), 12, 58)
    t = resolve_times(sample, date(2026, 1, 1), VIENNA, s)
    assert t["fajr"] == at(date(2026, 1, 1), 5, 51)


def test_dst_on_with_winter_csv_reproduces_sample_2026(sample):
    """Normalised (winter-time) file + DST on == original file for every day of 2026."""
    winter = normalize_to_standard_time(sample)
    s = TimesSettings(dst_enabled=True)
    d = date(2026, 1, 1)
    while d.year == 2026:
        assert resolve_times(winter, d, VIENNA, s) == resolve_times(sample, d, VIENNA, TimesSettings()), d
        d += timedelta(days=1)


def test_dst_on_follows_zone_rules_in_other_years(sample):
    winter = normalize_to_standard_time(sample)
    s = TimesSettings(dst_enabled=True)
    # 2027: EU summer time starts on 28 March (one day earlier than in 2026)
    assert resolve_times(winter, date(2027, 3, 27), VIENNA, s)["dhuhr"].time() == time(12, 0)
    assert resolve_times(winter, date(2027, 3, 28), VIENNA, s)["dhuhr"].time() == time(13, 0)


def test_dst_custom_shift_and_zone_without_dst(sample):
    s = TimesSettings(dst_enabled=True, dst_shift_minutes=30)
    assert resolve_times(sample, date(2026, 7, 1), VIENNA, s)["dhuhr"].time() == time(13, 28)
    utc = ZoneInfo("UTC")
    assert resolve_times(sample, date(2026, 7, 1), utc, s)["dhuhr"].time() == time(12, 58)


def test_feb29_in_leap_year(sample):
    t = resolve_times(sample, date(2028, 2, 29), VIENNA, TimesSettings())
    assert {k: v.time() for k, v in t.items()} == sample.for_day(2, 28)


# ---------------------------------------------------------------- custom Fajr


def test_custom_fajr_after_fajr_valid():
    d = date(2026, 1, 1)
    r = custom_fajr(at(d, 6, 7), at(d, 7, 45), CustomFajrSettings(True, CustomFajrMode.AFTER_FAJR, 30))
    assert r.valid and r.time == at(d, 6, 37)
    assert (r.min_minutes, r.max_minutes) == (1, 97)


def test_custom_fajr_before_sunrise_valid():
    d = date(2026, 1, 1)
    r = custom_fajr(at(d, 6, 7), at(d, 7, 45), CustomFajrSettings(True, CustomFajrMode.BEFORE_SUNRISE, 20))
    assert r.valid and r.time == at(d, 7, 25)


def test_custom_fajr_out_of_range():
    d = date(2026, 2, 20)  # shortest gap in the sample: 84 min
    for mode in (CustomFajrMode.AFTER_FAJR, CustomFajrMode.BEFORE_SUNRISE):  # fixed: see the fixed-time tests
        r = custom_fajr(at(d, 5, 29), at(d, 6, 53), CustomFajrSettings(True, mode, 90))
        assert not r.valid and r.time is None
        assert "1-83 min" in r.message
    r = custom_fajr(at(d, 5, 29), at(d, 6, 53), CustomFajrSettings(True, CustomFajrMode.AFTER_FAJR, 0))
    assert not r.valid


def test_custom_fajr_fixed_time():
    d = date(2026, 1, 1)
    fajr, sunrise = at(d, 6, 7), at(d, 7, 45)  # allowed (margin 1): 06:08 … 07:44
    ok = custom_fajr(fajr, sunrise, CustomFajrSettings(True, CustomFajrMode.FIXED, fixed_time=time(6, 45)))
    assert ok.valid and ok.time == at(d, 6, 45)
    for edge in (time(6, 8), time(7, 44)):
        assert custom_fajr(fajr, sunrise, CustomFajrSettings(True, CustomFajrMode.FIXED, fixed_time=edge)).valid
    for bad in (time(6, 7), time(5, 30), time(7, 45), time(8, 0)):  # at/before Fajr, at/after Sunrise
        r = custom_fajr(fajr, sunrise, CustomFajrSettings(True, CustomFajrMode.FIXED, fixed_time=bad))
        assert not r.valid and r.time is None
    r = custom_fajr(fajr, sunrise, CustomFajrSettings(True, CustomFajrMode.FIXED, fixed_time=time(8, 0)))
    assert "fixed 08:00" in r.message and "06:08-07:44" in r.message
    # a bigger margin narrows the window the same way as for the minute modes
    assert not custom_fajr(fajr, sunrise, CustomFajrSettings(True, CustomFajrMode.FIXED, margin_minutes=5,
                                                            fixed_time=time(6, 10))).valid


def test_custom_fajr_fixed_time_in_schedule(sample):
    s = TimesSettings(custom_fajr=CustomFajrSettings(True, CustomFajrMode.FIXED, fixed_time=time(6, 30)))
    jan = day_schedule(sample, date(2026, 1, 1), VIENNA, s)  # Fajr 05:51 -> valid
    jun = day_schedule(sample, date(2026, 6, 21), VIENNA, s)  # summer: Sunrise long before 06:30 -> skipped
    assert dict(jan.entries())["custom_fajr"] == at(date(2026, 1, 1), 6, 30)
    assert not jun.custom_fajr.valid and "custom_fajr" not in dict(jun.entries())


def test_custom_fajr_year_limit(sample):
    assert custom_fajr_year_limit(sample) == 102


def test_custom_fajr_in_schedule(sample):
    s = TimesSettings(custom_fajr=CustomFajrSettings(True, CustomFajrMode.AFTER_FAJR, 110))
    jan = day_schedule(sample, date(2026, 1, 1), VIENNA, s)  # gap 114 -> valid
    feb = day_schedule(sample, date(2026, 2, 20), VIENNA, s)  # gap 104 -> invalid
    assert "custom_fajr" in dict(jan.entries())
    assert not feb.custom_fajr.valid and "custom_fajr" not in dict(feb.entries())


# ---------------------------------------------------------------- Jumu'ah


def test_jumuah_only_on_friday(sample):
    s = TimesSettings(jumuah=JumuahSettings(True, JumuahMode.DHUHR_OFFSET, offset_minutes=15))
    fri = day_schedule(sample, date(2026, 11, 13), VIENNA, s)
    thu = day_schedule(sample, date(2026, 11, 12), VIENNA, s)
    assert fri.jumuah == fri.times["dhuhr"] + timedelta(minutes=15)
    assert thu.jumuah is None
    keys = [k for k, _ in fri.entries()]
    assert keys.index("jumuah") == keys.index("dhuhr") + 1


def test_jumuah_fixed_time(sample):
    s = TimesSettings(jumuah=JumuahSettings(True, JumuahMode.FIXED, fixed_time=time(13, 30)))
    fri = day_schedule(sample, date(2026, 11, 13), VIENNA, s)
    assert fri.jumuah == at(date(2026, 11, 13), 13, 30)


def test_jumuah_disabled(sample):
    assert day_schedule(sample, date(2026, 11, 13), VIENNA, TimesSettings()).jumuah is None


# ---------------------------------------------------------------- forbidden times


def test_forbidden_defaults(sample):
    s = TimesSettings(forbidden=ForbiddenSettings(enabled=True))
    d = date(2026, 1, 1)  # sunrise 07:45, dhuhr 11:58, maghrib 16:10
    p = {x.key: (x.start.time(), x.end.time()) for x in day_schedule(sample, d, VIENNA, s).forbidden}
    assert p == {
        "after_sunrise": (time(7, 45), time(8, 0)),
        "before_dhuhr": (time(11, 52), time(11, 58)),
        "before_maghrib": (time(15, 55), time(16, 10)),
    }


def test_forbidden_configurable_and_switchable(sample):
    s = TimesSettings(forbidden=ForbiddenSettings(True, after_sunrise_minutes=20, before_dhuhr_minutes=None,
                                                  before_maghrib_minutes=10))
    periods = day_schedule(sample, date(2026, 1, 1), VIENNA, s).forbidden
    assert [x.key for x in periods] == ["after_sunrise", "before_maghrib"]
    assert periods[0].contains(at(date(2026, 1, 1), 8, 4))
    assert not periods[0].contains(at(date(2026, 1, 1), 8, 5))
    assert day_schedule(sample, date(2026, 1, 1), VIENNA, TimesSettings()).forbidden == []


# ---------------------------------------------------------------- countdown


def test_next_entry_same_day(sample):
    key, when = next_entry(sample, at(date(2026, 1, 1), 11, 55), TimesSettings())
    assert key == "dhuhr" and when == at(date(2026, 1, 1), 11, 58)


def test_next_entry_after_isha_rolls_to_tomorrow(sample):
    key, when = next_entry(sample, at(date(2026, 6, 10), 23, 30), TimesSettings())
    assert key == "fajr" and when == at(date(2026, 6, 11), 2, 30)


def test_next_entry_over_new_year(sample):
    key, when = next_entry(sample, at(date(2026, 12, 31), 18, 0), TimesSettings())
    assert key == "fajr" and when == at(date(2027, 1, 1), 5, 51)


def test_next_entry_key_filter(sample):
    key, _ = next_entry(sample, at(date(2026, 1, 1), 7, 0), TimesSettings(),
                        keys=set(PRAYER_KEYS) - {"sunrise"})
    assert key == "dhuhr"


def test_previous_entry(sample):
    key, when = previous_entry(sample, at(date(2026, 1, 2), 1, 0), TimesSettings())
    assert key == "isha" and when == at(date(2026, 1, 1), 17, 58)
