from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from azaan.hijri import DEFAULT_MONTH_NAMES, HijriMethod, from_hijri, hijri_for_moment, to_hijri

TZ = ZoneInfo("Europe/Vienna")


def ymd(h):
    return h.year, h.month, h.day


def test_umm_al_qura_known_date():
    # Reference example from the hijri-converter / hijridate documentation.
    assert ymd(to_hijri(date(1982, 12, 2), HijriMethod.UMM_AL_QURA)) == (1403, 2, 17)
    assert from_hijri(1403, 2, 17, HijriMethod.UMM_AL_QURA) == date(1982, 12, 2)


def test_tabular_epochs():
    assert from_hijri(1, 1, 1, HijriMethod.TABULAR_CIVIL).toordinal() == 227015
    assert from_hijri(1, 1, 1, HijriMethod.TABULAR_ASTRONOMICAL).toordinal() == 227014


def test_astronomical_is_one_day_ahead_of_civil():
    d = date(2020, 1, 1)
    for _ in range(800):
        assert to_hijri(d, HijriMethod.TABULAR_ASTRONOMICAL) == \
            to_hijri(d + timedelta(days=1), HijriMethod.TABULAR_CIVIL).__class__(
                *ymd(to_hijri(d + timedelta(days=1), HijriMethod.TABULAR_CIVIL)), HijriMethod.TABULAR_ASTRONOMICAL)
        d += timedelta(days=1)


@pytest.mark.parametrize("method", list(HijriMethod))
def test_roundtrip_and_continuity(method):
    d, prev = date(2025, 1, 1), None
    for _ in range(3 * 366):
        h = to_hijri(d, method)
        assert from_hijri(h.year, h.month, h.day, method) == d
        assert 1 <= h.day <= 30
        if prev is not None and h.day != 1:
            assert (h.year, h.month, h.day) == (prev.year, prev.month, prev.day + 1)
        prev, d = h, d + timedelta(days=1)


def test_methods_agree_within_two_days():
    from azaan.hijri import _EPOCH_CIVIL, _tabular_to_ordinal

    d = date(2026, 1, 1)
    for _ in range(366):
        # Hijri dates as a running day count, so different methods can be compared.
        counts = [_tabular_to_ordinal(*ymd(to_hijri(d, m)), _EPOCH_CIVIL) for m in HijriMethod]
        assert max(counts) - min(counts) <= 2
        d += timedelta(days=1)


@pytest.mark.parametrize("method", list(HijriMethod))
def test_manual_adjustment(method):
    d = date(2026, 11, 8)
    assert to_hijri(d, method, adjust_days=1) == to_hijri(d + timedelta(days=1), method)
    assert to_hijri(d, method, adjust_days=-2) == to_hijri(d - timedelta(days=2), method)
    h = to_hijri(d, method, adjust_days=1)
    assert from_hijri(h.year, h.month, h.day, method, adjust_days=1) == d


def test_umm_al_qura_out_of_range_falls_back():
    h = to_hijri(date(2100, 1, 1), HijriMethod.UMM_AL_QURA)
    assert h.fallback
    assert ymd(h) == ymd(to_hijri(date(2100, 1, 1), HijriMethod.TABULAR_CIVIL))


def test_day_change_at_maghrib():
    d = date(2026, 11, 8)
    maghrib = datetime(2026, 11, 8, 16, 28, tzinfo=TZ)
    before = hijri_for_moment(datetime(2026, 11, 8, 16, 27, tzinfo=TZ), maghrib=maghrib)
    after = hijri_for_moment(datetime(2026, 11, 8, 16, 28, tzinfo=TZ), maghrib=maghrib)
    midnight_rule = hijri_for_moment(datetime(2026, 11, 8, 20, 0, tzinfo=TZ), maghrib=maghrib,
                                     change_at_maghrib=False)
    assert before == to_hijri(d)
    assert after == to_hijri(d + timedelta(days=1))
    assert midnight_rule == to_hijri(d)


def test_month_names_and_format():
    h = to_hijri(date(1982, 12, 2))
    assert h.month_name() == "Safar"
    custom = list(DEFAULT_MONTH_NAMES)
    custom[1] = "صفر"
    assert h.format(custom) == "17 صفر 1403 AH"


def test_invalid_hijri_date():
    with pytest.raises(ValueError):
        from_hijri(1447, 13, 1)
    with pytest.raises(ValueError):
        from_hijri(1447, 1, 31, HijriMethod.TABULAR_CIVIL)
