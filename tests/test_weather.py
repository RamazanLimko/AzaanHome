from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

import azaan.weather as W
from azaan.settings import WeatherConfig, AppSettings
from azaan.weather import Weather, WeatherError, describe, parse

TZ = ZoneInfo("Europe/Vienna")
NOW = datetime(2026, 11, 21, 12, 20, tzinfo=TZ)
fmt = lambda t: t.astimezone(TZ).strftime("%H:%M")


def raw(temp=7.1, code=0, is_day=1, days=16):
    """An Open-Meteo answer (timezone=auto, Vienna: UTC+1) starting today 00:00 local time."""
    hours = [f"2026-11-{21 + i // 24:02d}T{i % 24:02d}:00" for i in range(48)]
    dates = [(datetime(2026, 11, 21) + timedelta(days=i)).date().isoformat() for i in range(days)]
    return {
        "utc_offset_seconds": 3600, "timezone": "Europe/Vienna", "elevation": 308.0,
        "current": {"time": "2026-11-21T12:15", "temperature_2m": temp, "apparent_temperature": 2.5,
                    "relative_humidity_2m": 52, "weather_code": code, "is_day": is_day, "wind_speed_10m": 14.5,
                    "precipitation": 0.0},
        "hourly": {"time": hours, "temperature_2m": [float(i % 24) for i in range(48)],
                   "weather_code": [61] * 48, "precipitation_probability": [40] * 48, "is_day": [1] * 48,
                   "apparent_temperature": [float(i % 24) - 3 for i in range(48)],
                   "relative_humidity_2m": [70] * 48, "wind_speed_10m": [12.0] * 48},
        "daily": {"time": dates, "weather_code": [80] * days, "temperature_2m_max": [9.7] * days,
                  "temperature_2m_min": [3.4] * days, "precipitation_probability_max": [100] * days,
                  "sunrise": [f"{d}T07:10" for d in dates], "sunset": [f"{d}T16:10" for d in dates]},
    }


def test_describe_codes_and_night_icons():
    assert describe(0, True) == ("Clear sky", "clear-day")
    assert describe(0, False) == ("Clear sky", "clear-night")
    assert describe(2, False) == ("Partly cloudy", "partly-night")
    assert describe(63) == ("Rain", "rain") and describe(75)[1] == "snow" and describe(96)[1] == "thunder"
    assert describe(45)[1] == "fog" and describe(81)[1] == "showers" and describe(None)[1] == "cloudy"


def test_parse_current_next_hours_and_days():
    p = parse(raw(), NOW)
    assert p["current"]["temperature"] == 7.1 and p["current"]["icon"] == "clear-day"
    assert p["current"]["feels_like"] == 2.5 and p["current"]["humidity"] == 52
    assert len(p["hourly"]) == 24 and p["hourly"][0]["time"] == "12:00"  # the running hour, then the next ones
    assert p["hourly"][0]["icon"] == "rain" and p["hourly"][-1]["date"] == "2026-11-22"
    assert len(p["daily"]) == 16 and p["daily"][0]["date"] == "2026-11-21"  # today + 15 days
    assert p["daily"][0]["sunrise"] == "07:10" and p["daily"][0]["max"] == 9.7


def test_refresh_schedule_and_offline(tmp_path):
    calls = []
    answers = [raw(temp=7.1), WeatherError("weather service not reachable (no internet?)"), raw(temp=8.0)]

    def fake(lat, lon):
        calls.append((lat, lon))
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    cfg = WeatherConfig()
    w = Weather(tmp_path / "weather.json", fetch=fake)
    assert w.summary(cfg, NOW, fmt) is None  # nothing fetched yet: hidden
    assert w.due(cfg, NOW) and w.refresh(cfg, NOW) and calls == [(48.2085, 16.3721)]
    s = w.summary(cfg, NOW, fmt)
    assert s["available"] and s["temperature"] == 7.1 and s["icon"] == "clear-day" and s["updated"] == "12:20"
    assert not w.due(cfg, NOW + timedelta(minutes=14)) and w.due(cfg, NOW + timedelta(minutes=15))
    # offline: the old weather stays, the error is reported, a retry after 2 minutes
    t = NOW + timedelta(minutes=15)
    assert not w.refresh(cfg, t)
    s = w.summary(cfg, t, fmt)
    assert s["temperature"] == 7.1 and "no internet" in s["error"] and not s["stale"]
    assert not w.due(cfg, t + timedelta(minutes=1)) and w.due(cfg, t + timedelta(minutes=2))
    assert w.refresh(cfg, t + timedelta(minutes=2)) and w.summary(cfg, t, fmt)["temperature"] == 8.0
    assert w.error is None


def test_new_location_is_fetched_at_once_and_old_data_not_shown(tmp_path):
    w = Weather(tmp_path / "weather.json", fetch=lambda lat, lon: raw(temp=lat))
    cfg = WeatherConfig()
    w.refresh(cfg, NOW)
    makkah = WeatherConfig(name="Makkah, Saudi Arabia", latitude=21.42, longitude=39.83)
    assert w.due(makkah, NOW + timedelta(seconds=1))  # right away, not after 15 min
    assert w.summary(makkah, NOW, fmt) is None  # never Vienna's weather under Makkah's name
    w.refresh(makkah, NOW + timedelta(seconds=1))
    assert w.summary(makkah, NOW, fmt)["temperature"] == 21.42


def test_switched_off(tmp_path):
    w = Weather(tmp_path / "weather.json", fetch=lambda lat, lon: raw())
    off = WeatherConfig(enabled=False)
    assert not w.due(off, NOW) and w.summary(off, NOW, fmt) is None


def test_cache_survives_a_restart_and_gets_stale(tmp_path):
    cfg = WeatherConfig()
    Weather(tmp_path / "weather.json", fetch=lambda lat, lon: raw(temp=5.5)).refresh(cfg, NOW)
    again = Weather(tmp_path / "weather.json", fetch=lambda lat, lon: pytest.fail("no fetch expected"))
    assert again.summary(cfg, NOW + timedelta(minutes=5), fmt)["temperature"] == 5.5
    assert not again.due(cfg, NOW + timedelta(minutes=5))  # fresh enough: no request right after the start
    assert again.summary(cfg, NOW + timedelta(minutes=61), fmt)["stale"] is True


def test_broken_answer_keeps_old_data(tmp_path):
    answers = [raw(temp=3.0), {"current": "nonsense", "hourly": 1}]
    w = Weather(tmp_path / "weather.json", fetch=lambda lat, lon: answers.pop(0))
    cfg = WeatherConfig()
    w.refresh(cfg, NOW)
    assert not w.refresh(cfg, NOW + timedelta(minutes=15))
    assert w.summary(cfg, NOW, fmt)["temperature"] == 3.0 and w.error


def test_search_places_labels(monkeypatch):
    monkeypatch.setattr(W, "_get_json", lambda url, params, timeout=10: {"results": [
        {"name": "Innere Stadt", "admin1": "State of Vienna", "admin2": "Vienna", "country": "Austria",
         "country_code": "AT", "latitude": 48.2, "longitude": 16.26667, "timezone": "Europe/Vienna"},
        {"name": "Vienna", "admin1": "Vienna", "admin2": "Vienna", "country": "Austria", "latitude": 48.20849,
         "longitude": 16.37208}]})
    r = W.search_places("  Pen  ")
    assert r[0]["label"] == "Innere Stadt, Vienna, State of Vienna, Austria" and r[0]["latitude"] == 48.2
    assert r[1]["label"] == "Vienna, Austria"  # no "Vienna, Vienna"
    assert W.search_places("x") == []  # too short: no request


def test_settings_validation():
    s = AppSettings()
    assert s.weather.name == "Vienna" and s.validate() == []
    s.weather.latitude = 95
    assert any("weather latitude" in e for e in s.validate())
    s.weather.latitude, s.weather.name = 48.2, "  "
    assert any("weather location" in e for e in s.validate())


def _offline_after_good_fetch(tmp_path, mode):
    answers = [raw(temp=7.1)]
    def fake(lat, lon):
        if answers:
            return answers.pop(0)
        raise WeatherError("weather service not reachable (no internet?)")
    cfg = WeatherConfig(offline=mode)
    w = Weather(tmp_path / "weather.json", fetch=fake)
    w.refresh(cfg, NOW)  # 12:20, online
    return w, cfg


def test_offline_default_hides_the_weather(tmp_path):
    w, cfg = _offline_after_good_fetch(tmp_path, "hide")
    assert cfg.offline == "hide" == WeatherConfig().offline  # the default
    t = NOW + timedelta(minutes=15)
    w.refresh(cfg, t)  # fails, but the data is only 15 min old: still shown (no blinking on one failed request)
    assert w.summary(cfg, t, fmt)["temperature"] == 7.1 and w.summary(cfg, t, fmt)["offline"] is False
    t = NOW + timedelta(minutes=45)
    w.refresh(cfg, t)  # still failing, data 45 min old -> offline
    assert w.offline(t) and w.summary(cfg, t, fmt) is None
    f = w.forecast(cfg, t, fmt)
    assert f["available"] is False and f["offline"] is True


def test_offline_forecast_mode_shows_this_hours_forecast(tmp_path):
    w, cfg = _offline_after_good_fetch(tmp_path, "forecast")
    t = datetime(2026, 11, 21, 18, 40, tzinfo=TZ)  # hours later, offline
    w.refresh(cfg, t)
    s = w.summary(cfg, t, fmt)
    assert s["offline"] is True and s["stale"] is True and s["updated"] == "12:20"
    assert s["temperature"] == 18.0 and s["icon"] == "rain"  # the 18:00 forecast value, not the old 7.1 "now"
    f = w.forecast(cfg, t, fmt)
    assert f["available"] and f["offline"] and f["current"]["temperature"] == 18.0
    assert f["current"]["humidity"] is not None and f["hourly"][0]["time"] == "18:00"
    # back online: real current values again, no offline marking
    w._fetch = lambda lat, lon: raw(temp=9.9)
    w.refresh(cfg, t + timedelta(minutes=2))
    s = w.summary(cfg, t + timedelta(minutes=2), fmt)
    assert s["temperature"] == 9.9 and s["offline"] is False


def test_offline_forecast_mode_without_usable_forecast_hides(tmp_path):
    w, cfg = _offline_after_good_fetch(tmp_path, "forecast")
    later = NOW + timedelta(days=3)  # the test answer only has 48 hours
    w.refresh(cfg, later)
    assert w.summary(cfg, later, fmt) is None


def test_never_online_stays_hidden(tmp_path):
    def fail(lat, lon):
        raise WeatherError("weather service not reachable (no internet?)")
    w = Weather(tmp_path / "weather.json", fetch=fail)
    for mode in ("hide", "forecast"):
        cfg = WeatherConfig(offline=mode)
        w.refresh(cfg, NOW)
        assert w.summary(cfg, NOW, fmt) is None and w.forecast(cfg, NOW, fmt)["available"] is False


def test_offline_mode_validation():
    s = AppSettings()
    s.weather.offline = "maybe"
    assert any("offline mode" in e for e in s.validate())
