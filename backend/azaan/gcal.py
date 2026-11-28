"""Google Calendar: sign-in (OAuth 2.0 "desktop app" flow with PKCE), reading and changing events, offline cache.

Setup (once): a Google Cloud project with the Calendar API and an OAuth client of type *Desktop app*; its client
ID and secret are saved in ``config/google_client.json`` (Settings > Calendar). Signing in:

* on the Pi's touch screen Google sends the browser back to ``http://127.0.0.1:<port>/api/calendar/oauth/callback``
  - that is this app, so it finishes by itself;
* on a phone or computer that address does not reach the Pi: the page fails to load, and its address (which holds
  the one-time code) is pasted into the settings instead.

The refresh token is kept in ``config/google_token.json`` (owner-only file permissions, never in git or backups).
Events are synced every 5 minutes into ``config/calendar_cache.json`` for the home screen's "next event" and for
offline use. Permissions asked: read the calendar list, read and write events, and the e-mail address (shown as
"signed in as").
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

log = logging.getLogger("azaan")

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/calendar/v3"
SCOPES = ("openid", "email", "https://www.googleapis.com/auth/calendar.readonly",
          "https://www.googleapis.com/auth/calendar.events")
CALLBACK_PATH = "/api/calendar/oauth/callback"
SCOPE_EVENTS = "https://www.googleapis.com/auth/calendar.events"
SCOPE_LIST = "https://www.googleapis.com/auth/calendar.readonly"
# Google shows these as checkboxes; the wording helps the user find them
EVENTS_BOX = "“See, edit, share and permanently delete all the calendars you can access” / “View and edit events”"
LIST_BOX = "“See and download any calendar you can access” / “See your calendars”"
SYNC_EVERY = timedelta(minutes=5)
RETRY = timedelta(minutes=2)
OFFLINE_AFTER = timedelta(minutes=15)
CACHE_BEFORE, CACHE_AFTER = timedelta(days=7), timedelta(days=62)  # window kept for offline use
WRITABLE = ("owner", "writer")


class CalendarError(RuntimeError):
    pass


class NotSignedIn(CalendarError):
    pass


# --------------------------------------------------------------------------- HTTP (replaceable in tests)

def http_request(method: str, url: str, *, params: dict | None = None, form: dict | None = None,
                 body: dict | None = None, token: str | None = None, timeout: float = 15) -> tuple[int, dict]:
    if params:
        url = f"{url}?{urllib.parse.urlencode(params, doseq=True)}"
    headers = {"Accept": "application/json", "User-Agent": "AzaanHome"}
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b"{}")
        except ValueError:
            return exc.code, {}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise CalendarError("Google is not reachable (no internet?)") from exc


def _google_message(status: int, data: dict) -> str:
    err = data.get("error")
    if isinstance(err, dict):
        return err.get("message") or f"Google answered {status}"
    return data.get("error_description") or (str(err) if err else f"Google answered {status}")


# --------------------------------------------------------------------------- small helpers

def _write_private(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def parse_client_config(data: dict) -> dict:
    """Accepts Google's downloaded JSON ({"installed": {...}}) or {"client_id", "client_secret"}."""
    if not isinstance(data, dict):
        raise CalendarError("Not a Google client file")
    inner = data.get("installed") or data.get("web") or data
    if "web" in data and "installed" not in data:
        raise CalendarError("This is a 'Web application' client - create one of type 'Desktop app'")
    cid, secret = str(inner.get("client_id") or "").strip(), str(inner.get("client_secret") or "").strip()
    if not cid.endswith(".apps.googleusercontent.com") or not secret:
        raise CalendarError("Client ID (…apps.googleusercontent.com) and client secret are needed")
    return {"client_id": cid, "client_secret": secret}


def _email_from_id_token(id_token: str | None) -> str | None:
    """The e-mail claim of the ID token (received directly from Google's token endpoint over TLS)."""
    if not id_token or id_token.count(".") != 2:
        return None
    payload = id_token.split(".")[1]
    try:
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("email")
    except (ValueError, json.JSONDecodeError):
        return None


def _iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def cal_key(account: str, calendar_id: str) -> str:
    """Calendars are identified by account and Google id (the same calendar id can exist in two accounts)."""
    return f"{account}|{calendar_id}"


def normalize_event(e: dict, cal: dict) -> dict:
    s, en = e.get("start") or {}, e.get("end") or {}
    all_day = "date" in s and "dateTime" not in s
    return {
        "id": e.get("id"), "calendar_key": cal["key"], "calendar_id": cal["id"], "account": cal["account"],
        "calendar_name": cal["name"], "color": cal["color"],
        "title": e.get("summary") or "", "start": s.get("dateTime") or s.get("date"),
        "end": en.get("dateTime") or en.get("date"), "all_day": all_day,
        "location": e.get("location") or "", "description": e.get("description") or "",
        "recurring": bool(e.get("recurringEventId")), "editable": cal["writable"] and not e.get("locked", False),
        "link": e.get("htmlLink") or "",
    }


def _event_bounds(e: dict, tz) -> tuple[datetime, datetime]:
    def parse(v: str) -> datetime:
        if len(v) == 10:  # all-day: a date (the end date is exclusive)
            return datetime.combine(date.fromisoformat(v), datetime.min.time(), tzinfo=tz)
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    start = parse(e["start"])
    return start, (parse(e["end"]) if e.get("end") else start)


# --------------------------------------------------------------------------- the service

@dataclass
class _Pending:
    verifier: str
    redirect_uri: str
    created: datetime


@dataclass
class GoogleCalendar:
    """One Google client (the app's registration), any number of signed-in Google accounts."""
    config_dir: Path
    tz: object
    http: Callable = http_request
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self):
        self.client_path = self.config_dir / "google_client.json"
        self.accounts_path = self.config_dir / "google_accounts.json"
        self.cache_path = self.config_dir / "calendar_cache.json"
        self._migrate_single_token()
        self.pending: dict[str, _Pending] = {}
        self.error: str | None = None
        self.problems: list[str] = []  # per-account problems of the last sync (e.g. an expired sign-in)
        self.last_attempt: datetime | None = None
        self.busy = False
        cache = _read(self.cache_path) or {}
        self.calendars: list[dict] = [c for c in cache.get("calendars") or [] if "key" in c]
        self.events: list[dict] = [e for e in cache.get("events") or [] if "calendar_key" in e]
        self.updated: datetime | None = datetime.fromisoformat(cache["updated"]) if cache.get("updated") else None

    def _migrate_single_token(self) -> None:
        """Earlier versions kept one account in google_token.json."""
        old = self.config_dir / "google_token.json"
        t = _read(old)
        if t and t.get("refresh_token") and not self.accounts_path.exists():
            t.setdefault("email", "Google account")
            _write_private(self.accounts_path, {"accounts": [t]})
        old.unlink(missing_ok=True)

    # ------------------------------------------------------------------ the client (registration) and accounts

    @property
    def client(self) -> dict | None:
        return _read(self.client_path)

    def save_client(self, data: dict) -> None:
        _write_private(self.client_path, parse_client_config(data))

    def remove_client(self) -> None:
        if self.connected:
            raise CalendarError("Sign out of all accounts first")
        self.client_path.unlink(missing_ok=True)

    @property
    def accounts(self) -> list[dict]:
        return (_read(self.accounts_path) or {}).get("accounts") or []

    def _save_accounts(self, accounts: list[dict]) -> None:
        if accounts:
            _write_private(self.accounts_path, {"accounts": accounts})
        else:
            self.accounts_path.unlink(missing_ok=True)

    @property
    def connected(self) -> bool:
        return any(a.get("refresh_token") for a in self.accounts)

    def start_login(self, redirect_uri: str, now: datetime) -> str:
        client = self.client
        if not client:
            raise CalendarError("Save the Google client (ID and secret) first")
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        state = secrets.token_urlsafe(16)
        self.pending = {k: v for k, v in self.pending.items() if now - v.created < timedelta(minutes=30)}
        self.pending[state] = _Pending(verifier, redirect_uri, now)
        return f"{AUTH_URL}?" + urllib.parse.urlencode({
            "client_id": client["client_id"], "redirect_uri": redirect_uri, "response_type": "code",
            "scope": " ".join(SCOPES), "access_type": "offline", "state": state,
            "prompt": "select_account consent",  # lets you pick (or add) another Google account
            "code_challenge": challenge, "code_challenge_method": "S256",
        })

    def finish_login(self, code: str, state: str, now: datetime) -> str:
        """Exchanges the one-time code and adds (or renews) that account; returns its e-mail address."""
        p = self.pending.pop(state, None)
        if p is None:
            raise CalendarError("This sign-in link is unknown or expired - start the sign-in again")
        client = self.client
        if not client:
            raise CalendarError("Save the Google client (ID and secret) first")
        status, data = self.http("POST", TOKEN_URL, form={
            "code": code, "client_id": client["client_id"], "client_secret": client["client_secret"],
            "redirect_uri": p.redirect_uri, "grant_type": "authorization_code", "code_verifier": p.verifier})
        if status != 200 or not data.get("refresh_token"):
            raise CalendarError(f"Sign-in failed: {_google_message(status, data)}")
        granted = set(str(data.get("scope", "")).split())
        if SCOPE_EVENTS not in granted:  # unticked on Google's consent screen: nothing usable
            try:
                self.http("POST", REVOKE_URL, form={"token": data["refresh_token"]})
            except CalendarError:
                pass
            raise CalendarError(f"Google did not allow access to your events. Sign in again and on Google's last "
                                f"screen tick all boxes, especially {EVENTS_BOX}.")
        email = _email_from_id_token(data.get("id_token")) or f"Google account {len(self.accounts) + 1}"
        with self._lock:
            accounts = [a for a in self.accounts if a.get("email") != email]
            accounts.append({"email": email, "refresh_token": data["refresh_token"],
                             "access_token": data.get("access_token"), "scope": data.get("scope", ""),
                             "expires": (now + timedelta(seconds=int(data.get("expires_in", 3600)) - 60)).isoformat()})
            self._save_accounts(accounts)
        self.error, self.last_attempt = None, None  # sync at once
        return email

    def finish_login_from_url(self, pasted: str, now: datetime) -> str:
        """Manual sign-in: the address of the page Google sent the browser to (with ?code=…&state=…)."""
        q = urllib.parse.parse_qs(urllib.parse.urlparse(pasted.strip()).query)
        if q.get("error"):
            raise CalendarError(f"Google reported: {q['error'][0]}")
        if not q.get("code") or not q.get("state"):
            raise CalendarError("That address has no sign-in code - copy the whole address of the page Google opened")
        return self.finish_login(q["code"][0], q["state"][0], now)

    def logout(self, email: str | None = None) -> None:
        """Signs out one account (or all): revokes its access at Google and forgets it on this device."""
        for a in self.accounts:
            if email is None or a.get("email") == email:
                try:
                    self.http("POST", REVOKE_URL, form={"token": a.get("refresh_token")})
                except CalendarError:
                    pass  # offline: forget locally anyway
        with self._lock:
            rest = [a for a in self.accounts if email is not None and a.get("email") != email]
            self._save_accounts(rest)
        self.calendars = [c for c in self.calendars if rest and c["account"] != email]
        self.events = [e for e in self.events if rest and e["account"] != email]
        if not rest:
            self.cache_path.unlink(missing_ok=True)
            self.updated = None
        self.error = None
        self.last_attempt = None

    # ------------------------------------------------------------------ API access (per account)

    def _access_token(self, email: str, now: datetime) -> str:
        with self._lock:
            accounts = self.accounts
            a = next((x for x in accounts if x.get("email") == email), None)
            if not a or not a.get("refresh_token"):
                raise NotSignedIn(f"{email} is not signed in")
            if a.get("access_token") and a.get("expires") and now < datetime.fromisoformat(a["expires"]):
                return a["access_token"]
            client = self.client or {}
            status, data = self.http("POST", TOKEN_URL, form={
                "client_id": client.get("client_id"), "client_secret": client.get("client_secret"),
                "refresh_token": a["refresh_token"], "grant_type": "refresh_token"})
            if status != 200:
                if data.get("error") == "invalid_grant":  # revoked, or expired (e.g. a "Testing" project after 7 days)
                    self._save_accounts([x for x in accounts if x is not a])
                    raise NotSignedIn(f"The Google sign-in of {email} expired or was revoked - sign in again")
                raise CalendarError(_google_message(status, data))
            a.update(access_token=data["access_token"],
                     expires=(now + timedelta(seconds=int(data.get("expires_in", 3600)) - 60)).isoformat())
            self._save_accounts(accounts)
            return a["access_token"]

    def _call(self, email: str, method: str, path: str, now: datetime, **kw) -> dict:
        status, data = self.http(method, f"{API}{path}", token=self._access_token(email, now), **kw)
        if status == 204:
            return {}
        if status >= 400:
            raise CalendarError(_google_message(status, data))
        return data

    def fetch_calendars(self, now: datetime) -> list[dict]:
        """The calendars of all accounts. A calendar both accounts can see (shared, holidays) is listed once,
        preferring an account that may write to it - so its events do not show twice."""
        cals: list[dict] = []
        problems = []
        for acc in self.accounts:
            email = acc["email"]
            if SCOPE_LIST not in str(acc.get("scope", "")).split() and acc.get("scope"):
                # the calendar list was not allowed: only the account's main calendar can be used
                cals.append({"key": cal_key(email, "primary"), "id": "primary", "account": email, "name": email,
                             "color": "#3a7bd5", "writable": True, "primary": True})
                problems.append(f"{email}: only the main calendar is shown – to see all calendars sign out, sign in "
                                f"again and tick {LIST_BOX}")
                continue
            try:
                data = self._call(email, "GET", "/users/me/calendarList", now, params={"maxResults": 250})
            except NotSignedIn as exc:
                problems.append(str(exc))
                continue
            for c in data.get("items") or []:
                cals.append({"key": cal_key(email, c["id"]), "id": c["id"], "account": email,
                             "name": c.get("summaryOverride") or c.get("summary") or c["id"],
                             "color": c.get("backgroundColor") or "#3a7bd5",
                             "writable": c.get("accessRole") in WRITABLE, "primary": bool(c.get("primary"))})
        if problems and not cals:
            raise NotSignedIn("; ".join(problems))
        order = [a["email"] for a in self.accounts]
        cals.sort(key=lambda c: (order.index(c["account"]) if c["account"] in order else 99,
                                 not c["primary"], c["name"].lower()))
        unique: dict[str, dict] = {}
        for c in cals:
            if c["id"] not in unique or (c["writable"] and not unique[c["id"]]["writable"]):
                unique[c["id"]] = c
        self.problems = problems
        return [c for c in cals if unique[c["id"]] is c]

    def fetch_events(self, cal: dict, start: datetime, end: datetime, now: datetime) -> list[dict]:
        out, token = [], None
        while True:
            params = {"timeMin": _iso(start), "timeMax": _iso(end), "singleEvents": "true", "orderBy": "startTime",
                      "maxResults": 2500}
            if token:
                params["pageToken"] = token
            path = f"/calendars/{urllib.parse.quote(cal['id'], safe='')}/events"
            data = self._call(cal["account"], "GET", path, now, params=params)
            out += [normalize_event(e, cal) for e in data.get("items") or [] if e.get("status") != "cancelled"]
            token = data.get("nextPageToken")
            if not token:
                return out

    # ------------------------------------------------------------------ sync (background) and cache

    @staticmethod
    def _hidden(c: dict, hidden: list[str]) -> bool:
        return c["key"] in hidden

    def visible(self, hidden: list[str]) -> list[dict]:
        return [c for c in self.calendars if not self._hidden(c, hidden)]

    def due(self, now: datetime) -> bool:
        if self.busy or not self.connected:
            return False
        if self.last_attempt is None:
            return True
        return now - self.last_attempt >= (RETRY if self.error else SYNC_EVERY)

    def sync(self, hidden: list[str], now: datetime) -> bool:
        """Calendar lists + events of the cache window, all accounts. Keeps the old cache when it fails."""
        self.busy, self.last_attempt = True, now
        try:
            cals = self.fetch_calendars(now)
            start, end = now - CACHE_BEFORE, now + CACHE_AFTER
            events = []
            for c in cals:
                if not self._hidden(c, hidden):
                    events += self.fetch_events(c, start, end, now)
        except CalendarError as exc:
            self.error = str(exc)
            log.info("calendar: %s", self.error)
            return False
        finally:
            self.busy = False
        self.calendars, self.events, self.updated = cals, events, now
        self.error = "; ".join(self.problems) or None  # e.g. one account's sign-in expired
        try:
            _write_private(self.cache_path, {"updated": now.isoformat(), "calendars": cals, "events": events})
        except OSError as exc:
            log.warning("calendar cache not saved: %s", exc)
        return True

    def offline(self, now: datetime) -> bool:
        return self.error is not None and "not reachable" in self.error and (
            self.updated is None or now - self.updated > OFFLINE_AFTER)

    def events_between(self, start: datetime, end: datetime, hidden: list[str], now: datetime) -> dict:
        """For the calendar view: live from Google; from the cache when that fails (marked offline)."""
        if not self.connected:
            return {"events": [], "connected": False}
        try:
            if not self.calendars:
                self.calendars = self.fetch_calendars(now)
            events = []
            for c in self.visible(hidden):
                events += self.fetch_events(c, start, end, now)
            return {"events": events, "connected": True, "offline": False}
        except NotSignedIn as exc:
            return {"events": [], "connected": self.connected, "error": str(exc)}
        except CalendarError as exc:
            cached = [e for e in self.events if e["calendar_key"] not in hidden and self._overlaps(e, start, end)]
            return {"events": cached, "connected": True, "offline": "not reachable" in str(exc), "error": str(exc),
                    "updated": self.updated.isoformat() if self.updated else None}

    def _overlaps(self, e: dict, start: datetime, end: datetime) -> bool:
        s, en = _event_bounds(e, self.tz)
        return s < end and en > start

    def next_event(self, hidden: list[str], now: datetime) -> dict | None:
        """The next event for the home screen: running or upcoming; all-day events only on their day."""
        best = None
        for e in self.events:
            if e["calendar_key"] in hidden:
                continue
            s, en = _event_bounds(e, self.tz)
            if en <= now:
                continue
            if e["all_day"] and s.date() > now.astimezone(self.tz).date():
                continue  # future all-day events (holidays …) are not "next"
            key = s if not e["all_day"] else datetime.combine(s.date(), datetime.max.time(), tzinfo=self.tz)
            if best is None or key < best[0]:
                best = (key, e, s, en)
        if best is None:
            return None
        _, e, s, en = best
        return {"title": e["title"] or "(no title)", "start": e["start"], "all_day": e["all_day"],
                "running": s <= now < en, "color": e["color"], "location": e["location"]}

    # ------------------------------------------------------------------ changes

    def _writable(self, key: str) -> dict:
        cal = next((c for c in self.calendars if c["key"] == key), None)
        if cal is None or not cal["writable"]:
            raise CalendarError("You cannot change events in this calendar")
        return cal

    def _body(self, ev: dict) -> dict:
        tzname = getattr(self.tz, "key", None) or str(self.tz)
        title = " ".join(str(ev.get("title") or "").split())
        if not title:
            raise CalendarError("The event needs a title")
        if ev.get("all_day"):
            s = date.fromisoformat(str(ev["start"])[:10])
            e = date.fromisoformat(str(ev.get("end") or ev["start"])[:10])
            if e < s:
                raise CalendarError("The end is before the start")
            start, end = {"date": s.isoformat()}, {"date": (e + timedelta(days=1)).isoformat()}  # end exclusive
        else:
            s, e = datetime.fromisoformat(str(ev["start"])), datetime.fromisoformat(str(ev["end"]))
            if e <= s:
                raise CalendarError("The end must be after the start")
            start = {"dateTime": s.replace(tzinfo=None).isoformat(timespec="seconds"), "timeZone": tzname}
            end = {"dateTime": e.replace(tzinfo=None).isoformat(timespec="seconds"), "timeZone": tzname}
        return {"summary": title[:300], "location": str(ev.get("location") or "")[:500],
                "description": str(ev.get("description") or "")[:4000], "start": start, "end": end}

    @staticmethod
    def _path(cal: dict, event_id: str | None = None) -> str:
        p = f"/calendars/{urllib.parse.quote(cal['id'], safe='')}/events"
        return p + (f"/{urllib.parse.quote(event_id, safe='')}" if event_id else "")

    def create(self, ev: dict, now: datetime) -> dict:
        cal = self._writable(ev.get("calendar_key") or "")
        data = self._call(cal["account"], "POST", self._path(cal), now, body=self._body(ev))
        self.last_attempt = None  # refresh the cache soon
        return normalize_event(data, cal)

    def update(self, key: str, event_id: str, ev: dict, now: datetime) -> dict:
        cal = self._writable(key)
        data = self._call(cal["account"], "PATCH", self._path(cal, event_id), now, body=self._body(ev))
        self.last_attempt = None
        return normalize_event(data, cal)

    def delete(self, key: str, event_id: str, now: datetime) -> None:
        cal = self._writable(key)
        self._call(cal["account"], "DELETE", self._path(cal, event_id), now)
        self.events = [e for e in self.events if not (e["calendar_key"] == key and e["id"] == event_id)]
        self.last_attempt = None

    # ------------------------------------------------------------------ status for the settings

    def status(self, hidden: list[str], default_calendar: str, now: datetime) -> dict:
        primary = next((c["key"] for c in self.calendars if c["primary"] and c["writable"]), "")
        valid_default = any(c["key"] == default_calendar and c["writable"] for c in self.calendars)
        return {
            "client_configured": self.client is not None, "connected": self.connected,
            "accounts": [{"email": a.get("email")} for a in self.accounts],
            "error": self.error, "offline": self.offline(now),
            "updated": self.updated.isoformat() if self.updated else None,
            "calendars": [{**c, "hidden": self._hidden(c, hidden)} for c in self.calendars],
            "default_calendar": default_calendar if valid_default else primary,
        }
