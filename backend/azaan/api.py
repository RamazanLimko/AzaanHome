"""Settings API used by the settings screen (touch screen and browsers on the LAN).

Everything that changes something requires either a request from the Pi itself (the touch screen)
or a valid PIN session (see ``auth.py``). Uploads are sent as the raw request body.
"""

from __future__ import annotations

import copy
import io
import json
import re
import shutil
import zipfile
import zoneinfo
from datetime import date, datetime, time, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from .alarm_clock import AlarmError
from .alarms import ALARM_ANCHORS, alarm_from_dict, new_id, occurrence_on
from .extras import EXTRA_LONG_NAMES, compass_point, qibla_bearing
from .audio import AUDIO_EXTENSIONS, AudioError, Sound, resolve_audio_file
from .audio_names import LabelError, clean_label, make_file_id
from .auth import LOCAL_HOSTS, Auth, AuthError
from . import netinfo, praycalc
from .power import Power, PowerError
from .wifi import WiFi, WifiError, countries
from .localcal import COLORS as LOCAL_COLORS, PREFIX as LOCAL_PREFIX, LocalCalendar, LocalCalendarError
from .hijri import METHOD_LABELS, HijriMethod, to_hijri
from .prayer_csv import load_prayer_csv, normalize_to_standard_time, write_prayer_csv
from .service import AzaanService
from .settings import HIJRI_MAX_ADJUST, SettingsError, settings_from_dict, to_dict
from .timesync import SystemClock, TimeSyncError
from .gcal import CALLBACK_PATH, CalendarError, NotSignedIn
from .weather import WeatherError, search_places

COOKIE = "azaan_session"
MAX_AUDIO_BYTES = 50 * 1024 * 1024
MAX_CSV_BYTES = 1024 * 1024
MAX_BACKUP_BYTES = 300 * 1024 * 1024
CSV_TARGET = "data/prayer_times.csv"
_SAFE_NAME = re.compile(r"^[\w\-. ()]{1,80}$", re.UNICODE)


class PinBody(BaseModel):
    pin: str


class TimeBody(BaseModel):
    local: str  # "YYYY-MM-DDTHH:MM" or with seconds


class TimezoneBody(BaseModel):
    name: str


class MuteBody(BaseModel):
    minutes: int | None = None  # mute for N minutes ...
    until: str | None = None  # ... or "midnight" (rest of today)


class TimerBody(BaseModel):
    seconds: int
    label: str = "Timer"


class CalendarEventBody(BaseModel):
    calendar_key: str = ""  # "account|calendar id"; "" = the default calendar
    title: str
    start: str  # "YYYY-MM-DDTHH:MM" local time, or "YYYY-MM-DD" when all_day
    end: str = ""
    all_day: bool = False
    location: str = ""
    description: str = ""
    repeat: str = "none"  # this device's calendars: none | daily | weekly | monthly | yearly
    repeat_until: str = ""
    reminder: int | None = None  # minutes before the start (rings like an alarm)


class LocalCalendarBody(BaseModel):
    name: str
    color: str = ""


class PastedUrlBody(BaseModel):
    url: str


class RenameBody(BaseModel):
    label: str


class AzaanToggleBody(BaseModel):
    enabled: bool


class WifiConnectBody(BaseModel):
    ssid: str
    password: str = ""
    hidden: bool = False


class WifiForgetBody(BaseModel):
    name: str


class CountryBody(BaseModel):
    code: str


class CalculateBody(BaseModel):
    name: str
    latitude: float
    longitude: float
    timezone: str
    method: str = "mwl"
    hanafi: bool = False
    use_for_weather: bool = True


class TestBody(BaseModel):
    kind: str  # "azaan" (key = prayer) or "sound" (file in data/sounds) or "audio" (file in data/audio)
    key: str = ""
    file: str = ""
    volume: int = 80


def _bad(message, status: int = 422):
    raise HTTPException(status, message)


def safe_audio_name(name: str) -> str:
    name = Path(name or "").name.strip()
    if not _SAFE_NAME.match(name) or name.startswith("."):
        _bad("Invalid file name")
    if Path(name).suffix.lower() not in AUDIO_EXTENSIONS:
        _bad("Unsupported audio format (use " + ", ".join(AUDIO_EXTENSIONS) + ")")
    return name


def _list_audio(folder: Path) -> list[dict]:
    if not folder.exists():
        return []
    return [{"name": p.name, "stem": p.stem, "size": p.stat().st_size}
            for p in sorted(folder.iterdir(), key=lambda p: p.name.lower())
            if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS]


async def _read_body(request: Request, limit: int) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            _bad(f"File too large (max {limit // (1024 * 1024)} MB)", 413)
    return bytes(body)


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def build_router(service: AzaanService, auth: Auth, clock: SystemClock | None, step, now) -> APIRouter:
    """``step`` recomputes and returns the live state (used after actions); ``now`` gives the current time."""
    router = APIRouter(prefix="/api")

    def is_local(request: Request) -> bool:
        return bool(request.client and request.client.host in LOCAL_HOSTS)

    def require_auth(request: Request) -> None:
        if is_local(request) or auth.valid(request.cookies.get(COOKIE)):
            return
        raise HTTPException(401, "PIN required")

    def folder(name: str) -> Path:
        if name == "audio":
            return service.paths.audio
        if name == "sounds":
            return service.paths.sounds
        _bad("Unknown folder", 404)

    audio_names = service.audio_names  # one instance: the service's messages use the same display names

    def kind_of(name: str) -> str:
        folder(name)  # 404 for unknown folders
        return name

    def list_audio(kind: str) -> list[dict]:
        """Files of a folder: ``name`` is the permanent id used in settings, ``label`` the display name."""
        return [{**f, "label": audio_names.label(kind, f["name"])} for f in _list_audio(folder(kind))]

    def need_clock() -> SystemClock:
        if clock is None:
            _bad("Time functions are not available", 503)
        return clock

    def set_cookie(response: Response, token: str) -> None:
        response.set_cookie(COOKIE, token, max_age=30 * 24 * 3600, httponly=True, samesite="strict")

    # ------------------------------------------------------------------ auth

    @router.get("/auth")
    def auth_status(request: Request) -> dict:
        return {"local": is_local(request), "pin_set": auth.pin_set,
                "authenticated": is_local(request) or auth.valid(request.cookies.get(COOKIE))}

    @router.post("/auth/login")
    def login(body: PinBody, request: Request, response: Response) -> dict:
        try:
            set_cookie(response, auth.login(body.pin, request.client.host if request.client else "?"))
        except AuthError as exc:
            _bad(str(exc), 401)
        return {"authenticated": True}

    @router.post("/auth/pin")
    def set_pin(body: PinBody, request: Request, response: Response) -> dict:
        """Create the PIN (first visit) or change it (touch screen or logged-in device)."""
        allowed = not auth.pin_set or is_local(request) or auth.valid(request.cookies.get(COOKIE))
        if not allowed:
            _bad("PIN required", 401)
        try:
            auth.set_pin(body.pin)
        except AuthError as exc:
            _bad(str(exc))
        if not is_local(request):
            set_cookie(response, auth.new_session())
        service.log_event("PIN changed")
        return {"pin_set": True}

    @router.post("/auth/logout")
    def logout(request: Request, response: Response) -> dict:
        auth.logout(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE)
        return {"authenticated": False}

    # ------------------------------------------------------------------ alarm ringing (open like the Stop button)

    @router.post("/alarms/{alarm_id}/snooze")
    def snooze_alarm(alarm_id: str) -> dict:
        try:
            service.alarm_clock.snooze(alarm_id, now())
        except AlarmError as exc:
            _bad(str(exc), 409)
        return step()

    @router.post("/alarms/{alarm_id}/dismiss")
    def dismiss_alarm(alarm_id: str) -> dict:
        service.alarm_clock.dismiss(alarm_id)
        return step()

    @router.get("/prayer-times")
    def prayer_times(start: str, end: str = "") -> list[dict]:
        """Prayer times per day for start <= day < end (YYYY-MM-DD; a datetime is cut to its date), max. 62 days.

        For the calendar: lines in the week/day views, the day panel and "Go to date". Only visible prayers.
        """
        try:
            first = date.fromisoformat(start[:10])
            last = date.fromisoformat(end[:10]) if end else first + timedelta(days=1)
        except ValueError:
            _bad("Dates must be YYYY-MM-DD")
        if last <= first:
            last = first + timedelta(days=1)
        if (last - first).days > 62:
            _bad("At most 62 days at a time")
        s = service.settings
        out = []
        d = first
        while d < last:
            sched = service.schedule(d)
            entries = [] if sched is None else [
                {"key": key, "label": s.prayers[key].label, "time": service.format_time(when), "at": when.isoformat()}
                for key, when in sched.entries() if s.prayers[key].visible]
            out.append({"date": d.isoformat(), "entries": entries})
            d += timedelta(days=1)
        return out

    @router.get("/hijri")
    def hijri_days(start: str, end: str = "") -> list[dict]:
        """Hijri date per day for start <= day < end (YYYY-MM-DD), max. 100 days – for the calendar.
        Same method, adjustment, month names and Maghrib change as the home screen."""
        try:
            first = date.fromisoformat(start[:10])
            last = date.fromisoformat(end[:10]) if end else first + timedelta(days=1)
        except ValueError:
            _bad("Dates must be YYYY-MM-DD")
        if last <= first:
            last = first + timedelta(days=1)
        if (last - first).days > 100:
            _bad("At most 100 days at a time")
        return service.hijri_days(first, last)

    @router.get("/calendar/oauth/callback", response_class=HTMLResponse)
    def calendar_callback(request: Request, code: str = "", state: str = "", error: str = "") -> HTMLResponse:
        """Google sends the browser here after signing in on the Pi itself (redirect to 127.0.0.1)."""
        home = "/?kiosk=1" if is_local(request) else "/"
        try:
            if error:
                raise CalendarError(f"Google reported: {error}")
            email = service.gcal.finish_login(code, state, now())
            service.log_event(f"Google Calendar connected ({email})")
            msg, ok = f"Signed in to Google Calendar{f' as {email}' if email else ''}.", True
        except CalendarError as exc:
            msg, ok = str(exc), False
        esc = msg.replace("&", "&amp;").replace("<", "&lt;")
        return HTMLResponse(
            f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            f"<title>AzaanHome</title><body style='font:20px sans-serif;background:#12252b;color:#fffbf2;padding:2rem'>"
            f"<p>{'✓' if ok else '✗'} {esc}</p><p><a style='color:#f0c96a' href='{home}'>Back to the app</a></p>"
            + (f"<script>setTimeout(()=>location.replace('{home}'),2500)</script>" if ok else ""),
            status_code=200 if ok else 400)

    @router.get("/weather")
    def weather_forecast() -> dict:
        """Forecast for the home screen's weather view (open to everyone, like the home screen)."""
        return service.weather.forecast(service.settings.weather, now(), service.format_time)

    @router.post("/display/wake")
    def wake() -> dict:
        service.wake(now())
        return step()

    guarded = APIRouter(dependencies=[Depends(require_auth)])

    # ------------------------------------------------------------------ alarms

    def alarm_out(a) -> dict:
        current = now()
        return {**to_dict(a), "summary": a.describe_repeat(), "next": service.alarm_clock.next_info(a, current)}

    def parse_alarm(data: dict, alarm_id: str):
        try:
            a, warnings = alarm_from_dict({**data, "id": alarm_id})
        except ValueError as exc:
            _bad(str(exc))
        if warnings:
            _bad({"errors": warnings})
        return a

    def save_alarm(a) -> dict:
        try:
            service.alarm_clock.save(a, now())
        except AlarmError as exc:
            _bad({"errors": str(exc).split("; ")})
        step()
        return alarm_out(a)

    # ------------------------------------------------------------------ quick mute and timer

    @guarded.post("/mute")
    def mute(body: MuteBody) -> dict:
        current = now()
        if body.until == "midnight":
            until = datetime.combine(current.date() + timedelta(days=1), time(0, 0), tzinfo=current.tzinfo)
        elif body.minutes and 1 <= body.minutes <= 24 * 60:
            until = current + timedelta(minutes=body.minutes)
        else:
            _bad("Give minutes (1-1440) or until='midnight'")
        service.mute(until)
        return step()

    @guarded.delete("/mute")
    def unmute() -> dict:
        service.unmute()
        return step()

    # ------------------------------------------------------------------ Google Calendar

    def cal_cfg():
        return service.settings.calendar

    def cal_error(exc: CalendarError):
        _bad(str(exc), 401 if isinstance(exc, NotSignedIn) else 502 if "not reachable" in str(exc) else 422)

    def parse_dt(value: str, name: str) -> datetime:
        try:
            d = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            _bad(f"{name}: invalid date/time")
        return d if d.tzinfo else d.replace(tzinfo=service.tz)

    def is_local_key(key: str) -> bool:
        return key.startswith(LOCAL_PREFIX)

    def local_call(fn, *args):
        try:
            r = fn(*args)
        except LocalCalendarError as exc:
            _bad(str(exc))
        service.alarm_clock._changed()  # reminders may have changed
        step()
        return r

    @guarded.get("/calendar/status")
    def calendar_status() -> dict:
        """Google accounts and calendars plus the calendars on this device (always there)."""
        c = cal_cfg()
        st = service.gcal.status(c.hidden, c.default_calendar, now())
        local = service.localcal.calendar_list(c.hidden)
        st["calendars"] = st["calendars"] + local
        st["local_calendars"] = local
        valid = {x["key"] for x in st["calendars"] if x["writable"]}
        st["default_calendar"] = (c.default_calendar if c.default_calendar in valid
                                  else st["default_calendar"] or local[0]["key"])
        return st

    @guarded.post("/calendar/client")
    def calendar_client(data: dict) -> dict:
        try:
            service.gcal.save_client(data)
        except CalendarError as exc:
            _bad(str(exc))
        service.log_event("Google client saved")
        return calendar_status()

    @guarded.delete("/calendar/client")
    def calendar_remove_client() -> dict:
        try:
            service.gcal.remove_client()
        except CalendarError as exc:
            _bad(str(exc), 409)
        return calendar_status()

    @guarded.post("/calendar/login")
    def calendar_login(request: Request) -> dict:
        redirect = f"http://127.0.0.1:{request.url.port or 80}{CALLBACK_PATH}"
        try:
            url = service.gcal.start_login(redirect, now())
        except CalendarError as exc:
            _bad(str(exc))
        return {"url": url, "redirect_uri": redirect, "local": is_local(request)}

    @guarded.post("/calendar/oauth/finish")
    def calendar_finish(body: PastedUrlBody) -> dict:
        try:
            email = service.gcal.finish_login_from_url(body.url, now())
        except CalendarError as exc:
            _bad(str(exc))
        service.log_event(f"Google Calendar connected ({email})")
        return calendar_status()

    @guarded.post("/calendar/logout")
    def calendar_logout(email: str = "") -> dict:
        """Signs out one account (?email=…) or, without it, all accounts."""
        service.gcal.logout(email or None)
        service.log_event(f"Google Calendar: {email or 'all accounts'} signed out")
        step()
        return calendar_status()

    @guarded.post("/calendar/sync")
    def calendar_sync() -> dict:
        service.gcal.last_attempt = None  # the background loop syncs within a second
        return calendar_status()

    @guarded.get("/calendar/events")
    def calendar_events(start: str, end: str) -> dict:
        s, e = parse_dt(start, "start"), parse_dt(end, "end")
        if e <= s or e - s > timedelta(days=100):
            _bad("Range: end after start, at most 100 days")
        r = service.gcal.events_between(s, e, cal_cfg().hidden, now())
        r["events"] = r["events"] + service.localcal.events_between(s, e, cal_cfg().hidden)
        return r

    @guarded.get("/calendar/alarms")
    def calendar_alarms(start: str, end: str) -> list[dict]:
        """Alarms ringing in the range – shown in the calendar like the prayer times."""
        s, e = parse_dt(start, "start"), parse_dt(end, "end")
        if e <= s or e - s > timedelta(days=100):
            _bad("Range: end after start, at most 100 days")
        ac = service.alarm_clock
        out = []
        d = (s - timedelta(days=1)).astimezone(service.tz).date()
        while d <= e.astimezone(service.tz).date():
            for a in ac.alarms:
                if a.enabled and a.runs_on(d):
                    when = occurrence_on(a, d, service.tz, ac.prayer_times)
                    if when and s <= when < e:
                        out.append({"id": a.id, "label": a.label, "at": when.isoformat(),
                                    "time": service.format_time(when), "kind": a.kind.value})
            d += timedelta(days=1)
        return out

    def event_dict(body: CalendarEventBody) -> dict:
        d = body.model_dump()
        d["calendar_key"] = d["calendar_key"] or calendar_status()["default_calendar"]
        if not d["end"]:
            d["end"] = d["start"]
        return d

    @guarded.post("/calendar/events")
    def calendar_create(body: CalendarEventBody) -> dict:
        d = event_dict(body)
        if is_local_key(d["calendar_key"]):
            ev = local_call(service.localcal.create, d)
            service.log_event(f"calendar: event '{ev['title']}' created")
            return ev
        try:
            ev = service.gcal.create(d, now())
        except CalendarError as exc:
            cal_error(exc)
        service.log_event(f"calendar: event '{ev['title']}' created")
        return ev

    @guarded.patch("/calendar/events/{calendar_key}/{event_id}")
    def calendar_update(calendar_key: str, event_id: str, body: CalendarEventBody) -> dict:
        if is_local_key(calendar_key):
            d = event_dict(body)
            ev = local_call(service.localcal.update, event_id, d)
            service.log_event(f"calendar: event '{ev['title']}' changed")
            return ev
        try:
            ev = service.gcal.update(calendar_key, event_id, event_dict(body), now())
        except CalendarError as exc:
            cal_error(exc)
        service.log_event(f"calendar: event '{ev['title']}' changed")
        return ev

    @guarded.delete("/calendar/events/{calendar_key}/{event_id}")
    def calendar_delete(calendar_key: str, event_id: str, scope: str = "this") -> dict:
        """Google: deletes this event (one occurrence of a repeating one). This device: scope=this leaves this
        occurrence out of a repeating event, scope=all deletes the whole event."""
        if is_local_key(calendar_key):
            local_call(service.localcal.delete, event_id, scope != "all")
            service.log_event("calendar: event deleted")
            return {"deleted": True}
        try:
            service.gcal.delete(calendar_key, event_id, now())
        except CalendarError as exc:
            cal_error(exc)
        service.log_event("calendar: event deleted")
        return {"deleted": True}

    @guarded.post("/calendar/local")
    def local_calendar_add(body: LocalCalendarBody) -> dict:
        cal = local_call(service.localcal.add_calendar, body.name, body.color)
        service.log_event(f"calendar '{cal['name']}' created")
        return calendar_status()

    @guarded.patch("/calendar/local/{key}")
    def local_calendar_update(key: str, body: LocalCalendarBody) -> dict:
        local_call(service.localcal.update_calendar, key, body.name, body.color)
        return calendar_status()

    @guarded.delete("/calendar/local/{key}")
    def local_calendar_delete(key: str) -> dict:
        local_call(service.localcal.delete_calendar, key)
        service.log_event("calendar deleted")
        return calendar_status()

    # ------------------------------------------------------------------ weather location search (settings)

    @guarded.get("/weather/search")
    def weather_search(q: str = "") -> list[dict]:
        try:
            return search_places(q)
        except WeatherError as exc:
            _bad(str(exc), 502)

    # ------------------------------------------------------------------ Custom Fajr: play now (▶ on the home screen)

    @guarded.post("/custom_fajr/play")
    def play_custom_fajr() -> dict:
        try:
            service.play_custom_fajr_now(now())
        except ValueError as exc:
            _bad(str(exc), 409)
        except AudioError as exc:
            _bad(str(exc))
        return step()

    # ------------------------------------------------------------------ azaan on/off per prayer (bell on the home screen)

    @guarded.post("/prayers/{key}/azaan")
    def set_prayer_azaan(key: str, body: AzaanToggleBody) -> dict:
        current = service.settings
        if key not in current.prayers:
            _bad("Unknown prayer", 404)
        p = current.prayers[key]
        if body.enabled and resolve_audio_file(service.paths.audio, p.audio_file) is None:
            what = f"the file '{service.display_name('audio', p.audio_file)}' is missing" if p.audio_file else "no file is chosen"
            _bad({"code": "no_audio", "key": key,
                  "message": f"There is no azaan set up for {p.label}: {what}."}, 409)
        new = copy.deepcopy(current)
        new.prayers[key].azaan_enabled = body.enabled
        try:
            service.apply_settings(new)
        except SettingsError as exc:
            _bad({"errors": str(exc).split("; ")})
        return step()

    @guarded.post("/timer")
    def start_timer(body: TimerBody) -> dict:
        try:
            service.alarm_clock.start_timer(body.seconds, now(), body.label)
        except AlarmError as exc:
            _bad(str(exc))
        return step()

    @guarded.delete("/timer")
    def cancel_timer() -> dict:
        service.alarm_clock.cancel_timer()
        return step()

    @guarded.get("/qibla")
    def qibla(lat: float, lon: float) -> dict:
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            _bad("Invalid coordinates")
        b = qibla_bearing(lat, lon)
        return {"bearing": round(b, 1), "point": compass_point(b)}

    @guarded.get("/alarms")
    def list_alarms() -> list[dict]:
        return [alarm_out(a) for a in service.alarm_clock.alarms]

    @guarded.post("/alarms")
    def create_alarm(data: dict) -> dict:
        return save_alarm(parse_alarm(data, new_id()))

    @guarded.put("/alarms/{alarm_id}")
    def update_alarm(alarm_id: str, data: dict) -> dict:
        if service.alarm_clock.get(alarm_id) is None:
            _bad("Alarm not found", 404)
        return save_alarm(parse_alarm(data, alarm_id))

    @guarded.delete("/alarms/{alarm_id}")
    def delete_alarm(alarm_id: str) -> dict:
        try:
            service.alarm_clock.delete(alarm_id)
        except AlarmError as exc:
            _bad(str(exc), 404)
        step()
        return {"deleted": alarm_id}

    @guarded.post("/alarms/preview")
    def preview_alarm(data: dict) -> dict:
        """Next ring times of an alarm that is being edited (not saved)."""
        a = parse_alarm(data, data.get("id") or "preview")
        errors = a.validate()
        if errors:
            return {"errors": errors, "next": [], "summary": ""}
        return {"errors": [], "next": service.alarm_clock.next_info(a, now()), "summary": a.describe_repeat()}

    # ------------------------------------------------------------------ settings

    @guarded.get("/settings")
    def get_settings() -> dict:
        return to_dict(service.settings)

    @guarded.put("/settings")
    def put_settings(data: dict) -> dict:
        try:
            new, warnings = settings_from_dict(data)
        except ValueError as exc:
            _bad(str(exc))
        if warnings:
            _bad({"errors": warnings})
        try:
            service.apply_settings(new)
        except SettingsError as exc:
            _bad({"errors": str(exc).split("; ")})
        step()
        return to_dict(service.settings)

    @guarded.get("/meta")
    def meta() -> dict:
        current = now()
        return {
            "entry_order": list(service.settings.prayers),
            "hijri_methods": [{"value": m.value, "label": METHOD_LABELS[m]} for m in HijriMethod],
            "hijri_max_adjust": HIJRI_MAX_ADJUST,
            "custom_fajr_today": service.custom_fajr_today(current),
            "csv": service.csv_info(),
            "audio_files": list_audio("audio"),
            "sounds": list_audio("sounds"),
            # the file Timer "Automatic" would use right now (shown next to the choice)
            "timer_auto_sound": service.alarm_clock.resolve_timer_sound("") or None,
            "audio_extensions": list(AUDIO_EXTENSIONS),
            "calendar_colors": list(LOCAL_COLORS),
            "alarm_anchors": [{"key": k, "label": service.settings.prayers[k].label if k in service.settings.prayers
                               else EXTRA_LONG_NAMES[k]} for k in ALARM_ANCHORS],
            "backlight": service.backlight_hw,
        }

    @guarded.get("/hijri/preview")
    def hijri_preview(method: str, adjust: int = 0) -> dict:
        try:
            m = HijriMethod(method)
        except ValueError:
            _bad("Unknown method")
        h = to_hijri(now().date(), m, max(-HIJRI_MAX_ADJUST, min(HIJRI_MAX_ADJUST, adjust)))
        return {"day": h.day, "month": h.month, "year": h.year,
                "text": h.format(service.settings.hijri.month_names)}

    # ------------------------------------------------------------------ prayer-times CSV

    @guarded.get("/csv")
    def download_csv() -> FileResponse:
        path = service.paths.resolve(service.settings.times.prayer_csv)
        if not path.exists():
            _bad("No prayer-times file", 404)
        return FileResponse(path, media_type="text/csv", filename="prayer_times.csv")

    def save_csv(text: str, normalize_result=None, settings_change=None) -> None:
        """Write data/prayer_times.csv (the old one goes to config/backups) and point the settings at it."""
        target = service.paths.resolve(CSV_TARGET)
        if target.exists():
            backups = service.paths.config / "backups"
            backups.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backups / f"prayer_times-{datetime.now():%Y%m%d-%H%M%S}.csv")
        target.parent.mkdir(parents=True, exist_ok=True)
        if normalize_result is not None:
            write_prayer_csv(normalize_to_standard_time(normalize_result.table), target)
        else:
            _atomic_write(target, text.encode("utf-8"))
        if service.settings.times.prayer_csv != CSV_TARGET or settings_change:
            s = settings_from_dict(to_dict(service.settings))[0]
            s.times.prayer_csv = CSV_TARGET
            if settings_change:
                settings_change(s)
            service.apply_settings(s)

    @guarded.get("/prayer-times/methods")
    def calc_methods(country: str = "") -> dict:
        return {"methods": [{"value": k, "label": v} for k, v in praycalc.METHOD_LABELS.items()],
                "suggested": praycalc.suggest(country)}

    @guarded.post("/prayer-times/calculate")
    def calculate_times(body: CalculateBody) -> dict:
        """A timetable calculated for a place (from the place search), in winter time with "Apply daylight
        saving" on, so it is right in every year. Optionally also the weather and Qibla location."""
        if body.method not in praycalc.METHODS:
            _bad("Unknown calculation method")
        if not (-66 <= body.latitude <= 66 and -180 <= body.longitude <= 180):
            _bad("Prayer times cannot be calculated this close to the poles")
        try:
            text = praycalc.year_csv(body.latitude, body.longitude, body.timezone, now().year, body.method,
                                     body.hanafi, standard_time=True)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError, KeyError):
            _bad("Unknown time zone of this place")
        result = load_prayer_csv(None, text=text)
        if not result.ok:
            _bad({"errors": [str(e) for e in result.errors]})

        def change(s):
            s.times.dst_enabled = True
            s.times.dst_shift_minutes = None  # the time zone's rules
            if body.use_for_weather:
                s.weather.name = body.name[:120] or s.weather.name
                s.weather.latitude, s.weather.longitude = body.latitude, body.longitude
                s.location.latitude, s.location.longitude = body.latitude, body.longitude

        save_csv(text, settings_change=change)
        label = praycalc.METHOD_LABELS[body.method] + (", Hanafi Asr" if body.hanafi else "")
        service.set_csv_source({"kind": "calculated", "place": body.name[:120], "method": label})
        service.reload_csv()
        service.log_event(f"prayer times calculated for {body.name} ({label})")
        step()
        system_tz = str(service.tz)
        return {"csv": service.csv_info(), "timezone_differs": body.timezone != system_tz,
                "system_timezone": system_tz}

    @guarded.post("/csv")
    async def upload_csv(request: Request, normalize: bool = False) -> dict:
        raw = await _read_body(request, MAX_CSV_BYTES)
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")
        result = load_prayer_csv(None, text=text)
        if not result.ok:
            _bad({"errors": [str(e) for e in result.errors], "warnings": [str(w) for w in result.warnings]})
        save_csv(text, result if normalize and result.dst_shifts else None)
        service.set_csv_source({"kind": "uploaded"})
        service.reload_csv()
        service.log_event("prayer-times file replaced" + (" (normalised to winter time)" if normalize else ""))
        step()
        return {"csv": service.csv_info(), "warnings": [str(w) for w in result.warnings],
                "normalized": bool(normalize and result.dst_shifts)}

    # ------------------------------------------------------------------ audio files

    @guarded.get("/files/{name}")
    def list_files(name: str) -> list[dict]:
        return list_audio(kind_of(name))

    @guarded.post("/files/{name}")
    async def upload_file(name: str, request: Request, filename: str) -> dict:
        """Stores the file under a new unique id (never overwrites); the original name becomes its display name."""
        kind, target_dir = kind_of(name), folder(name)
        original = Path(filename or "").name.strip()
        if Path(original).suffix.lower() not in AUDIO_EXTENSIONS:
            _bad("Unsupported audio format (use " + ", ".join(AUDIO_EXTENSIONS) + ")")
        data = await _read_body(request, MAX_AUDIO_BYTES)
        if not data:
            _bad("Empty file")
        file_id = make_file_id(original, target_dir)
        existing = [f["name"] for f in _list_audio(target_dir)]
        try:
            label = audio_names.unique(kind, clean_label(original), existing)
        except LabelError:
            label = file_id
        _atomic_write(target_dir / file_id, data)
        audio_names.set(kind, file_id, label)
        service.reload_audio_check()
        service.log_event(f"uploaded {kind}/{file_id}" + (f" ('{label}')" if label != file_id else ""))
        return {"id": file_id, "label": label, "files": list_audio(kind)}

    @guarded.patch("/files/{name}/{filename}")
    def rename_file(name: str, filename: str, body: RenameBody) -> list[dict]:
        """Changes only the display name: the file and every setting or alarm using it stay as they are."""
        kind, target_dir = kind_of(name), folder(name)
        file_id = safe_audio_name(filename)
        if not (target_dir / file_id).is_file():
            _bad("File not found", 404)
        try:
            label = clean_label(body.label)
        except LabelError as exc:
            _bad(str(exc))
        clash = next((f for f in _list_audio(target_dir) if f["name"] != file_id
                      and audio_names.label(kind, f["name"]).casefold() == label.casefold()), None)
        if clash:
            _bad(f"Another file is already called '{audio_names.label(kind, clash['name'])}'", 409)
        old = audio_names.label(kind, file_id)
        audio_names.set(kind, file_id, label)
        service.reload_audio_check()  # warnings quote display names
        service.log_event(f"renamed {kind}/{file_id}: '{old}' -> '{label}'")
        return list_audio(kind)

    @guarded.delete("/files/{name}/{filename}")
    def delete_file(name: str, filename: str) -> list[dict]:
        kind, target_dir = kind_of(name), folder(name)
        path = target_dir / safe_audio_name(filename)
        if not path.exists():
            _bad("File not found", 404)
        label = audio_names.label(kind, path.name)
        path.unlink()
        audio_names.remove(kind, path.name)
        service.reload_audio_check()
        service.log_event(f"deleted {kind}/{path.name}" + (f" ('{label}')" if label != path.name else ""))
        return list_audio(kind)

    # ------------------------------------------------------------------ audio playback and devices

    @guarded.get("/audio/devices")
    def devices() -> list[dict]:
        return [{"id": d.id, "description": d.description} for d in service.audio.backend.list_devices()]

    @guarded.post("/audio/test")
    def test_audio(body: TestBody) -> dict:
        try:
            if body.kind == "azaan":
                if body.key not in service.settings.prayers:
                    _bad("Unknown prayer")
                service.test_azaan(body.key)
            else:
                base = service.paths.audio if body.kind == "audio" else service.paths.sounds
                name = service.alarm_clock.resolve_timer_sound(body.file) if body.kind == "timer" else body.file
                file = resolve_audio_file(base, name)
                if file is None:
                    _bad("File not found", 404)
                label = audio_names.label("audio" if body.kind == "audio" else "sounds", file.name)
                service.audio.play(Sound("test", file, max(0, min(100, body.volume)), label))
        except AudioError as exc:
            _bad(str(exc))
        return step()

    # ------------------------------------------------------------------ time

    @guarded.get("/time")
    def time_status() -> dict:
        c = need_clock()
        st = c.status()
        return {"timezone": st.timezone, "ntp_enabled": st.ntp_enabled, "synchronized": st.ntp_synchronized,
                "local": now().strftime("%Y-%m-%dT%H:%M:%S"), "timezones": c.list_timezones()}

    @guarded.post("/time/sync")
    def time_sync() -> dict:
        c = need_clock()
        try:
            st = c.sync_now()
        except TimeSyncError as exc:
            _bad(str(exc), 500)
        service.clock_synced = st.ntp_synchronized
        service.log_event("time sync requested")
        return {"synchronized": st.ntp_synchronized}

    @guarded.post("/time/set")
    def time_set(body: TimeBody) -> dict:
        c = need_clock()
        try:
            local = datetime.fromisoformat(body.local)
        except ValueError:
            _bad("Invalid date/time")
        try:
            c.set_time(local)
        except TimeSyncError as exc:
            _bad(str(exc), 500)
        service.log_event(f"clock set manually to {local:%Y-%m-%d %H:%M}")
        return step()

    @guarded.post("/time/timezone")
    def time_zone(body: TimezoneBody) -> dict:
        c = need_clock()
        try:
            c.set_timezone(body.name)
            tz = zoneinfo.ZoneInfo(body.name)
        except (TimeSyncError, zoneinfo.ZoneInfoNotFoundError) as exc:
            _bad(str(exc))
        service.set_timezone(tz)
        return step()

    # ------------------------------------------------------------------ backup

    @guarded.get("/backup")
    def backup(audio: bool = False) -> Response:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("settings.json", json.dumps(to_dict(service.settings), indent=2, ensure_ascii=False))
            alarms = service.paths.config / "alarms.json"
            if alarms.exists():
                z.write(alarms, "alarms.json")
            csv_path = service.paths.resolve(service.settings.times.prayer_csv)
            if csv_path.exists():
                z.write(csv_path, "prayer_times.csv")
            z.writestr("audio_names.json", json.dumps(audio_names.to_dict(), indent=2, ensure_ascii=False))
            local_cal = service.paths.config / "local_calendar.json"
            if local_cal.exists():
                z.write(local_cal, "local_calendar.json")
            if audio:
                for sub, base in (("audio", service.paths.audio), ("sounds", service.paths.sounds)):
                    for f in _list_audio(base):
                        z.write(base / f["name"], f"{sub}/{f['name']}")
        name = f"azaan-backup-{now():%Y%m%d-%H%M}.zip"
        return Response(buf.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @guarded.post("/backup")
    async def restore(request: Request) -> dict:
        raw = await _read_body(request, MAX_BACKUP_BYTES)
        try:
            z = zipfile.ZipFile(io.BytesIO(raw))
        except zipfile.BadZipFile:
            _bad("Not a backup file (zip expected)")
        names = set(z.namelist())
        if "settings.json" not in names:
            _bad("Backup does not contain settings.json")
        try:
            new, warnings = settings_from_dict(json.loads(z.read("settings.json").decode("utf-8")))
        except (ValueError, UnicodeDecodeError) as exc:
            _bad(f"settings.json is invalid: {exc}")
        errors = new.validate()
        if errors:
            _bad({"errors": errors})
        csv_text = None
        if "prayer_times.csv" in names:
            csv_text = z.read("prayer_times.csv").decode("utf-8-sig")
            if not load_prayer_csv(None, text=csv_text).ok:
                _bad("prayer_times.csv in the backup is invalid")
        restored = []
        for n in names:
            parts = n.split("/")
            if len(parts) == 2 and parts[0] in ("audio", "sounds") and parts[1]:
                fname = safe_audio_name(parts[1])
                _atomic_write(folder(parts[0]) / fname, z.read(n))
                restored.append(n)
        if "audio_names.json" in names:  # older backups have none: keep the current display names
            try:
                audio_names.replace(json.loads(z.read("audio_names.json").decode("utf-8")))
            except (ValueError, UnicodeDecodeError):
                warnings.append("audio_names.json in the backup is invalid; display names not restored")
        if "alarms.json" in names:
            _atomic_write(service.paths.config / "alarms.json", z.read("alarms.json"))
            service.reload_alarms()
        if "local_calendar.json" in names:  # the calendars on this device
            try:
                json.loads(z.read("local_calendar.json").decode("utf-8"))
                _atomic_write(service.paths.config / "local_calendar.json", z.read("local_calendar.json"))
                service.localcal = LocalCalendar(service.paths.config, service.tz)
                service.alarm_clock._changed()
            except (ValueError, UnicodeDecodeError):
                warnings.append("local_calendar.json in the backup is invalid; calendars not restored")
        if csv_text is not None:
            _atomic_write(service.paths.resolve(CSV_TARGET), csv_text.encode("utf-8"))
            new.times.prayer_csv = CSV_TARGET
        service.apply_settings(new)
        service.reload_csv()
        service.log_event(f"backup restored ({len(restored)} audio files)")
        step()
        return {"restored": True, "warnings": warnings, "audio_files": len(restored)}

    # ------------------------------------------------------------------ log

    @guarded.get("/network")
    def network(request: Request) -> dict:
        """How other devices on the network reach this app: the device's current addresses (read live) and the
        port the server listens on."""
        server = request.scope.get("server") or (None, None)
        host, port = getattr(request.app.state, "listen", None) or (None, server[1])
        url = lambda a: f"http://{a}" + ("" if port in (80, None) else f":{port}")
        addresses = netinfo.local_addresses()
        if host in ("127.0.0.1", "::1", "localhost"):
            addresses = []  # started for this device only (AZAAN_HOST)
        elif host not in (None, "", "0.0.0.0", "::"):
            addresses = [a for a in addresses if a["address"] == host] or [
                {"interface": "", "address": host, "kind": netinfo.kind(host)}]
        name = netinfo.mdns_name() if addresses else None
        return {"port": port, "only_this_device": host in ("127.0.0.1", "::1", "localhost"),
                "addresses": [{**a, "url": url(a["address"])} for a in addresses],
                "name": {"name": name, "url": url(name)} if name else None}

    # ------------------------------------------------------------------ Wi-Fi (NetworkManager)

    wifi = WiFi()

    def wifi_call(fn, *args):
        try:
            return fn(*args)
        except WifiError as exc:
            _bad(str(exc), 409)

    @guarded.get("/wifi")
    def wifi_status() -> dict:
        return wifi.status()

    @guarded.get("/wifi/networks")
    def wifi_networks(rescan: bool = True) -> list[dict]:
        return wifi_call(wifi.networks, rescan)

    @guarded.post("/wifi/connect")
    def wifi_connect(body: WifiConnectBody) -> dict:
        st = wifi_call(wifi.connect, body.ssid, body.password, body.hidden)
        service.log_event(f"Wi-Fi connected to {body.ssid}")
        return st

    @guarded.post("/wifi/forget")
    def wifi_forget(body: WifiForgetBody) -> dict:
        st = wifi_call(wifi.forget, body.name)
        service.log_event(f"Wi-Fi network {body.name} forgotten")
        return st

    @guarded.get("/wifi/countries")
    def wifi_countries() -> list[dict]:
        return countries()

    @guarded.post("/wifi/country")
    def wifi_country(body: CountryBody) -> dict:
        st = wifi_call(wifi.set_country, body.code)
        service.log_event(f"Wi-Fi country set to {body.code.upper()}")
        return st

    # ------------------------------------------------------------------ restart / shut down

    @guarded.post("/system/{action}")
    def system_action(action: str) -> dict:
        """restart-app (only AzaanHome), reboot (the device) or poweroff."""
        power = getattr(service, "power", None) or Power()  # tests put a fake one on the service
        try:
            if action == "restart-app":
                power.restart_app()
            elif action in ("reboot", "poweroff"):
                power.device(action)
            else:
                _bad("Unknown action", 404)
        except PowerError as exc:
            _bad(str(exc), 409)
        service.log_event({"restart-app": "AzaanHome restarting", "reboot": "device restarting",
                           "poweroff": "device shutting down"}[action])
        return {"ok": True, "action": action}

    # ------------------------------------------------------------------ setup guide (first start)

    @guarded.get("/setup")
    def setup_state() -> dict:
        return {"done": service.setup.done}

    @guarded.post("/setup/done")
    def setup_done() -> dict:
        service.setup.set(True)
        service.log_event("setup guide finished")
        step()
        return {"done": True}

    @guarded.post("/setup/again")
    def setup_again() -> dict:
        service.setup.set(False)
        step()
        return {"done": False}

    # ------------------------------------------------------------------ updates (GitHub releases)

    def update_state() -> dict:
        return {**service.updater.status(), "mode": service.settings.updates.mode}

    @guarded.get("/update")
    def update_status() -> dict:
        return update_state()

    @guarded.post("/update/check")
    def update_check() -> dict:
        service.updater.check(now())
        return update_state()

    @guarded.post("/update/install")
    def update_install() -> dict:
        """Manual update: starts in the background; progress via GET /api/update. Not while something plays."""
        up = service.updater
        if up.kind != "release":
            _bad("This copy was installed from git: update it with git pull and deploy/install.sh", 409)
        if not up.available():
            _bad("No newer version available", 409)
        if up.busy:
            _bad("An update is already running", 409)
        if not service.quiet_for_update(now(), before=timedelta(minutes=5), after=timedelta(0)):
            _bad("Something is playing or due within 5 minutes (azaan, alarm or timer) – try again afterwards", 409)
        service.start_update()
        return update_state()

    @guarded.post("/update/dismiss")
    def update_dismiss() -> dict:
        service.updater.dismiss_rollback()
        return update_state()

    @guarded.get("/log")
    def event_log() -> list[dict]:
        return [{"time": t.isoformat(timespec="seconds"), "message": m} for t, m in reversed(service.events)]

    router.include_router(guarded)
    return router
