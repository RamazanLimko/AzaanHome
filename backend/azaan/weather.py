"""Current weather and forecast from Open-Meteo (https://open-meteo.com).

Open-Meteo is free, needs no API key and works for any place; it builds on the national weather services'
models. The Pi asks for the chosen location every 15 minutes in the background (never while the screen
waits) and keeps the last answer in ``config/weather.json`` - after a restart or while offline the last
known weather is shown, marked with the time it was fetched.
"""

from __future__ import annotations

import json
import logging
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

log = logging.getLogger("azaan")

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
USER_AGENT = "AzaanHome (prayer-times appliance)"
REFRESH = timedelta(minutes=15)
RETRY = timedelta(minutes=2)  # after a failed attempt
STALE = timedelta(hours=1)  # older data is marked as such on the screen
OFFLINE_AFTER = timedelta(minutes=30)  # "offline": the last attempt failed and the newest data is older than this
HOURS = 24  # hourly forecast shown from now on
DAYS = 16  # Open-Meteo's maximum: today + 15 days

CURRENT_FIELDS = ("temperature_2m", "apparent_temperature", "relative_humidity_2m", "weather_code", "is_day",
                  "wind_speed_10m", "precipitation")
HOURLY_FIELDS = ("temperature_2m", "weather_code", "precipitation_probability", "is_day",
                 "apparent_temperature", "relative_humidity_2m", "wind_speed_10m")  # the last three: offline "now"
DAILY_FIELDS = ("weather_code", "temperature_2m_max", "temperature_2m_min", "precipitation_probability_max",
                "sunrise", "sunset")

# WMO weather interpretation codes (as used by Open-Meteo) -> (description, icon)
_WMO = {
    0: ("Clear sky", "clear"), 1: ("Mainly clear", "partly"), 2: ("Partly cloudy", "partly"), 3: ("Overcast", "cloudy"),
    45: ("Fog", "fog"), 48: ("Freezing fog", "fog"),
    51: ("Light drizzle", "drizzle"), 53: ("Drizzle", "drizzle"), 55: ("Dense drizzle", "drizzle"),
    56: ("Freezing drizzle", "freezing"), 57: ("Freezing drizzle", "freezing"),
    61: ("Light rain", "rain"), 63: ("Rain", "rain"), 65: ("Heavy rain", "rain"),
    66: ("Freezing rain", "freezing"), 67: ("Heavy freezing rain", "freezing"),
    71: ("Light snow", "snow"), 73: ("Snow", "snow"), 75: ("Heavy snow", "snow"), 77: ("Snow grains", "snow"),
    80: ("Light showers", "showers"), 81: ("Showers", "showers"), 82: ("Violent showers", "showers"),
    85: ("Snow showers", "snow"), 86: ("Heavy snow showers", "snow"),
    95: ("Thunderstorm", "thunder"), 96: ("Thunderstorm with hail", "thunder"), 99: ("Thunderstorm with hail", "thunder"),
}


def describe(code: int | None, is_day: bool = True) -> tuple[str, str]:
    """Description and icon name for a WMO code; clear/partly get a night variant (moon)."""
    text, icon = _WMO.get(int(code) if code is not None else -1, ("Unknown", "cloudy"))
    if icon in ("clear", "partly"):
        icon += "-day" if is_day else "-night"
    return text, icon


class WeatherError(RuntimeError):
    pass


def _get_json(url: str, params: dict, timeout: float = 10) -> dict:
    full = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(full, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise WeatherError(f"weather service answered {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise WeatherError("weather service not reachable (no internet?)") from exc
    except ValueError as exc:
        raise WeatherError("unexpected answer from the weather service") from exc
    if isinstance(data, dict) and data.get("error"):
        raise WeatherError(str(data.get("reason") or "weather service error"))
    return data


def fetch_forecast(latitude: float, longitude: float) -> dict:
    return _get_json(FORECAST_URL, {
        "latitude": latitude, "longitude": longitude, "timezone": "auto", "forecast_days": DAYS,
        "current": ",".join(CURRENT_FIELDS), "hourly": ",".join(HOURLY_FIELDS), "daily": ",".join(DAILY_FIELDS),
    })


def search_places(query: str, count: int = 10) -> list[dict]:
    """Place search for the settings ("London", "Wien", "Makkah" …)."""
    query = " ".join(str(query or "").split())[:100]
    if len(query) < 2:
        return []
    data = _get_json(GEOCODING_URL, {"name": query, "count": count, "language": "en", "format": "json"})
    out = []
    for r in data.get("results") or []:
        try:
            lat, lon = round(float(r["latitude"]), 5), round(float(r["longitude"]), 5)
        except (KeyError, TypeError, ValueError):
            continue
        parts = [r.get("name"), r.get("admin2") if r.get("admin2") != r.get("admin1") else None,
                 r.get("admin1"), r.get("country")]
        label = ", ".join(dict.fromkeys(p for p in parts if p))  # without repeats ("Vienna, Vienna")
        out.append({"name": str(r.get("name") or label), "label": label, "latitude": lat, "longitude": lon,
                    "country_code": r.get("country_code"), "timezone": r.get("timezone")})
    return out


# --------------------------------------------------------------------------- parsing


def _local_now(raw: dict, now: datetime) -> datetime:
    """``now`` as the location's local wall-clock time (Open-Meteo answers in local time, timezone=auto)."""
    offset = timedelta(seconds=int(raw.get("utc_offset_seconds") or 0))
    return (now.astimezone(timezone.utc) + offset).replace(tzinfo=None)


def parse(raw: dict, now: datetime) -> dict:
    """The parts the app shows: current conditions, the next hours, and today + the following days."""
    cur = raw.get("current") or {}
    text, icon = describe(cur.get("weather_code"), bool(cur.get("is_day", 1)))
    current = {
        "temperature": cur.get("temperature_2m"), "feels_like": cur.get("apparent_temperature"),
        "humidity": cur.get("relative_humidity_2m"), "wind": cur.get("wind_speed_10m"),
        "precipitation": cur.get("precipitation"), "code": cur.get("weather_code"),
        "is_day": bool(cur.get("is_day", 1)), "text": text, "icon": icon, "time": cur.get("time"),
    }
    local = _local_now(raw, now)
    hourly = []
    h = raw.get("hourly") or {}
    for i, t in enumerate(h.get("time") or []):
        try:
            at = datetime.fromisoformat(t)
        except ValueError:
            continue
        if at + timedelta(hours=1) <= local:  # hours that are over
            continue
        if len(hourly) >= HOURS:
            break
        code, day = (h.get("weather_code") or [None])[i], bool((h.get("is_day") or [1])[i])
        htext, hicon = describe(code, day)
        def val(name, i=i):
            seq = h.get(name) or []
            return seq[i] if i < len(seq) else None
        hourly.append({"time": at.strftime("%H:%M"), "date": at.date().isoformat(),
                       "temperature": val("temperature_2m"), "precipitation_probability": val("precipitation_probability"),
                       "feels_like": val("apparent_temperature"), "humidity": val("relative_humidity_2m"),
                       "wind": val("wind_speed_10m"), "code": code, "text": htext, "icon": hicon})
    daily = []
    d = raw.get("daily") or {}
    for i, day in enumerate(d.get("time") or []):
        if day < local.date().isoformat():
            continue
        code = (d.get("weather_code") or [None])[i]
        dtext, dicon = describe(code, True)
        daily.append({"date": day, "code": code, "text": dtext, "icon": dicon,
                      "max": (d.get("temperature_2m_max") or [None])[i], "min": (d.get("temperature_2m_min") or [None])[i],
                      "precipitation_probability": (d.get("precipitation_probability_max") or [None])[i],
                      "sunrise": ((d.get("sunrise") or [""])[i] or "")[11:16],
                      "sunset": ((d.get("sunset") or [""])[i] or "")[11:16]})
    return {"current": current, "hourly": hourly, "daily": daily, "timezone": raw.get("timezone"),
            "elevation": raw.get("elevation")}


# --------------------------------------------------------------------------- the service


@dataclass
class _Location:
    name: str
    latitude: float
    longitude: float

    @property
    def key(self) -> tuple[float, float]:
        return round(self.latitude, 4), round(self.longitude, 4)


class Weather:
    """Keeps the latest forecast for the configured location; ``refresh`` runs in a background thread."""

    def __init__(self, cache_path: Path, fetch: Callable[[float, float], dict] = fetch_forecast):
        self.cache_path = cache_path
        self._fetch = fetch
        self._lock = threading.Lock()
        self.raw: dict | None = None
        self.location: _Location | None = None  # the location ``raw`` belongs to
        self.fetched_at: datetime | None = None
        self.last_attempt: datetime | None = None
        self.attempt_key: tuple[float, float] | None = None  # location of the last attempt
        self.error: str | None = None
        self.busy = False
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            self.raw = data["raw"]
            self.location = _Location(**data["location"])
            self.fetched_at = datetime.fromisoformat(data["fetched_at"])
        except (OSError, ValueError, KeyError, TypeError):
            self.raw = self.location = self.fetched_at = None

    def _save(self) -> None:
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"location": vars(self.location), "fetched_at": self.fetched_at.isoformat(),
                                       "raw": self.raw}), encoding="utf-8")
            tmp.replace(self.cache_path)
        except OSError as exc:
            log.warning("weather cache not saved: %s", exc)

    @staticmethod
    def _loc(cfg) -> _Location:
        return _Location(cfg.name, float(cfg.latitude), float(cfg.longitude))

    def due(self, cfg, now: datetime) -> bool:
        """Time to fetch? Every 15 min; a new location at once; after a failure again after 2 min."""
        if not cfg.enabled or self.busy:
            return False
        key = self._loc(cfg).key
        if self.location is None or self.location.key != key:  # nothing for this place yet
            return self.attempt_key != key or self.last_attempt is None or now - self.last_attempt >= RETRY
        if self.last_attempt is None:  # data from the cache file, first check after a start
            return now - self.fetched_at >= REFRESH
        return now - self.last_attempt >= (RETRY if self.error else REFRESH)

    def refresh(self, cfg, now: datetime) -> bool:
        """Fetch now (blocking). Keeps the old data when it fails. Returns True on success."""
        loc = self._loc(cfg)
        with self._lock:
            self.busy = True
            self.last_attempt, self.attempt_key = now, loc.key
        try:
            raw = self._fetch(loc.latitude, loc.longitude)
            parse(raw, now)  # fails early on a broken answer
        except Exception as exc:  # network, parsing: keep what we have
            with self._lock:
                self.error = str(exc) if isinstance(exc, WeatherError) else "unexpected answer from the weather service"
                self.busy = False
            log.info("weather: %s", self.error)
            return False
        with self._lock:
            self.raw, self.location, self.fetched_at, self.error, self.busy = raw, loc, now, None, False
            self._save()
        return True

    def offline(self, now: datetime) -> bool:
        """The last attempt failed and the newest data is older than 30 min (one failed request is not enough)."""
        return self.error is not None and (self.fetched_at is None or now - self.fetched_at > OFFLINE_AFTER)

    @staticmethod
    def _forecast_now(parsed: dict) -> dict | None:
        """Offline: this hour from the stored forecast, in the shape of "current"; None when it is too old."""
        if not parsed["hourly"]:
            return None
        h = parsed["hourly"][0]
        return {"temperature": h["temperature"], "feels_like": h["feels_like"], "humidity": h["humidity"],
                "wind": h["wind"], "precipitation": None, "code": h["code"], "is_day": h["icon"] != "clear-night"
                and h["icon"] != "partly-night", "text": h["text"], "icon": h["icon"], "time": h["time"]}

    def _view(self, cfg, now: datetime) -> tuple[dict, bool] | None:
        """(parsed data with the "current" to show, offline?) or None when nothing is to be shown."""
        raw = self._matching(cfg)
        if raw is None:
            return None  # nothing for this place (yet): hidden
        parsed = parse(raw, now)
        if not self.offline(now):
            return parsed, False
        if getattr(cfg, "offline", "hide") != "forecast":
            return None  # offline, default: hide the weather
        now_from_forecast = self._forecast_now(parsed)
        if now_from_forecast is None:
            return None  # the stored forecast does not reach today any more
        return {**parsed, "current": now_from_forecast}, True

    def _matching(self, cfg) -> dict | None:
        """The stored answer, only if it belongs to the configured location."""
        if self.raw is None or self.location is None or self.location.key != self._loc(cfg).key:
            return None
        return self.raw

    def summary(self, cfg, now: datetime, fmt: Callable[[datetime], str]) -> dict | None:
        """What the home screen shows next to the clock; None hides it (switched off, no data, or offline + "hide")."""
        if not cfg.enabled:
            return None
        view = self._view(cfg, now)
        if view is None:
            return None
        parsed, offline = view
        cur = parsed["current"]
        return {"available": True, "location": cfg.name, "temperature": cur["temperature"], "icon": cur["icon"],
                "text": cur["text"], "updated": fmt(self.fetched_at), "offline": offline,
                "stale": offline or now - self.fetched_at > STALE, "error": self.error}

    def forecast(self, cfg, now: datetime, fmt: Callable[[datetime], str]) -> dict:
        base = {"enabled": cfg.enabled, "location": cfg.name, "latitude": cfg.latitude, "longitude": cfg.longitude,
                "error": self.error, "source": "Open-Meteo (open-meteo.com)", "offline": self.offline(now)}
        view = self._view(cfg, now) if cfg.enabled else None
        if view is None:
            return {**base, "available": False}
        parsed, offline = view
        return {**base, "available": True, "updated": fmt(self.fetched_at), "offline": offline,
                "stale": offline or now - self.fetched_at > STALE, **parsed}
