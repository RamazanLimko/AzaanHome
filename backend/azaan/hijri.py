"""Hijri calendar with selectable method, manual day adjustment and optional day change at Maghrib.

Methods:
- ``umm_al_qura``: the Saudi Umm al-Qura calendar (via the ``hijridate`` package,
  valid 1343-1500 AH / 1924-2077 CE; outside that range the civil tabular calendar is used).
- ``tabular_civil``: arithmetic calendar, 30-year cycle, Friday epoch (16 July 622 Julian).
- ``tabular_astronomical``: the same with the Thursday epoch (one day earlier).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum

try:  # optional at import time so the rest of the app works without it
    from hijridate import Gregorian as _UaqGregorian, Hijri as _UaqHijri
except ImportError:  # pragma: no cover
    _UaqGregorian = _UaqHijri = None


class HijriMethod(str, Enum):
    UMM_AL_QURA = "umm_al_qura"
    TABULAR_CIVIL = "tabular_civil"
    TABULAR_ASTRONOMICAL = "tabular_astronomical"


METHOD_LABELS = {
    HijriMethod.UMM_AL_QURA: "Umm al-Qura (Saudi Arabia)",
    HijriMethod.TABULAR_CIVIL: "Tabular – civil (Friday epoch)",
    HijriMethod.TABULAR_ASTRONOMICAL: "Tabular – astronomical (Thursday epoch)",
}

DEFAULT_MONTH_NAMES: tuple[str, ...] = (
    "Muharram", "Safar", "Rabi' al-Awwal", "Rabi' al-Thani", "Jumada al-Ula", "Jumada al-Akhirah",
    "Rajab", "Sha'ban", "Ramadan", "Shawwal", "Dhu al-Qi'dah", "Dhu al-Hijjah",
)

# Rata Die (date.toordinal()) of 1 Muharram 1 AH.
_EPOCH_CIVIL = 227015  # Friday, 16 July 622 (Julian)
_EPOCH_ASTRONOMICAL = 227014  # Thursday, 15 July 622 (Julian)


@dataclass(frozen=True)
class HijriDate:
    year: int
    month: int
    day: int
    method: HijriMethod
    fallback: bool = False  # True when Umm al-Qura was out of range and tabular civil was used

    def month_name(self, names: tuple[str, ...] | list[str] = DEFAULT_MONTH_NAMES) -> str:
        return names[self.month - 1]

    def format(self, names: tuple[str, ...] | list[str] = DEFAULT_MONTH_NAMES) -> str:
        return f"{self.day} {self.month_name(names)} {self.year} AH"


def _epoch(method: HijriMethod) -> int:
    return _EPOCH_ASTRONOMICAL if method is HijriMethod.TABULAR_ASTRONOMICAL else _EPOCH_CIVIL


def _tabular_to_ordinal(y: int, m: int, d: int, epoch: int) -> int:
    return d + 29 * (m - 1) + (6 * m - 1) // 11 + (y - 1) * 354 + (3 + 11 * y) // 30 + epoch - 1


def _tabular_from_ordinal(rd: int, epoch: int) -> tuple[int, int, int]:
    y = (30 * (rd - epoch) + 10646) // 10631
    prior = rd - _tabular_to_ordinal(y, 1, 1, epoch)
    m = (11 * prior + 330) // 325
    d = rd - _tabular_to_ordinal(y, m, 1, epoch) + 1
    return y, m, d


def to_hijri(d: date, method: HijriMethod = HijriMethod.UMM_AL_QURA, adjust_days: int = 0) -> HijriDate:
    """Hijri date for the Gregorian date ``d``; ``adjust_days`` moves the result by whole days."""
    method = HijriMethod(method)
    d = d + timedelta(days=adjust_days)
    if method is HijriMethod.UMM_AL_QURA:
        if _UaqGregorian is not None:
            try:
                h = _UaqGregorian(d.year, d.month, d.day).to_hijri()
                return HijriDate(h.year, h.month, h.day, method)
            except (OverflowError, ValueError):
                pass
        y, m, dd = _tabular_from_ordinal(d.toordinal(), _EPOCH_CIVIL)
        return HijriDate(y, m, dd, method, fallback=True)
    y, m, dd = _tabular_from_ordinal(d.toordinal(), _epoch(method))
    return HijriDate(y, m, dd, method)


def from_hijri(year: int, month: int, day: int, method: HijriMethod = HijriMethod.UMM_AL_QURA,
               adjust_days: int = 0) -> date:
    """Gregorian date of a Hijri date (inverse of :func:`to_hijri`, including the adjustment)."""
    method = HijriMethod(method)
    if not 1 <= month <= 12 or not 1 <= day <= 30:
        raise ValueError("invalid Hijri date")
    if method is HijriMethod.UMM_AL_QURA and _UaqHijri is not None:
        try:
            g = _UaqHijri(year, month, day).to_gregorian()
            return date(g.year, g.month, g.day) - timedelta(days=adjust_days)
        except (OverflowError, ValueError):
            if 1343 <= year <= 1500:
                raise  # in range, so the date itself is invalid (e.g. day 30 of a 29-day month)
    epoch = _EPOCH_CIVIL if method is HijriMethod.UMM_AL_QURA else _epoch(method)
    rd = _tabular_to_ordinal(year, month, day, epoch)
    if _tabular_from_ordinal(rd, epoch) != (year, month, day):
        raise ValueError("invalid Hijri date")
    return date.fromordinal(rd) - timedelta(days=adjust_days)


def hijri_for_moment(now: datetime, *, maghrib: datetime | None = None,
                     method: HijriMethod = HijriMethod.UMM_AL_QURA, adjust_days: int = 0,
                     change_at_maghrib: bool = True) -> HijriDate:
    """Hijri date to display at ``now``.

    With ``change_at_maghrib`` the Hijri day starts at that day's Maghrib (Islamic day starts at sunset);
    otherwise at midnight. ``maghrib`` is today's Maghrib in the same time zone as ``now``.
    """
    d = now.date()
    if change_at_maghrib and maghrib is not None and now >= maghrib:
        d += timedelta(days=1)
    return to_hijri(d, method, adjust_days)
