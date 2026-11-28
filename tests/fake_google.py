"""A small stand-in for Google's OAuth and Calendar endpoints (used as GoogleCalendar.http in tests).

Supports several users; the first one ("user@example.com") is the default the attributes ``code``,
``access``, ``revoked``, ``calendars`` and ``events`` refer to.
"""

import base64
import hashlib
import json
import urllib.parse
from datetime import datetime
from zoneinfo import ZoneInfo

from azaan.gcal import API, REVOKE_URL, TOKEN_URL, CalendarError

FAMILY = "family#x@group.calendar.google.com"
HOLIDAYS = "de.austrian#holiday@group.v.calendar.google.com"


def id_token(email: str) -> str:
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{enc({'alg': 'none'})}.{enc({'email': email})}.sig"


class _User:
    def __init__(self, email, code, calendars):
        self.email, self.code = email, code
        self.refresh, self.access_n, self.revoked = f"refresh-{email}", 1, False
        self.calendars = calendars
        self.events = {c["id"]: [] for c in calendars}

    @property
    def access(self):
        return f"access-{self.email}-{self.access_n}"


class FakeGoogle:
    def __init__(self):
        self.offline = False
        self.fail_with = None  # (status, message): the Calendar API answers with this error
        self.challenge = None  # PKCE challenge of the auth URL (set by the test)
        # what the user allows on Google's consent screen (checkboxes); default: everything asked for
        self.granted = ["openid", "https://www.googleapis.com/auth/userinfo.email",
                        "https://www.googleapis.com/auth/calendar.readonly",
                        "https://www.googleapis.com/auth/calendar.events"]
        self.page_size = 2  # small, to exercise paging
        self.calls = []
        self.next_id = 1
        self.shared = {FAMILY: [], HOLIDAYS: []}  # calendars several users can see share their events
        self.users: list[_User] = []
        self.add_user("user@example.com", "good-code", [
            {"id": "user@example.com", "summary": "Me", "backgroundColor": "#3a7bd5", "accessRole": "owner", "primary": True},
            {"id": FAMILY, "summary": "Family", "backgroundColor": "#e67c73", "accessRole": "writer"},
            {"id": HOLIDAYS, "summary": "Holidays", "backgroundColor": "#0b8043", "accessRole": "reader"},
        ])

    def add_user(self, email, code, calendars):
        u = _User(email, code, calendars)
        for c in calendars:
            if c["id"] in self.shared:
                u.events[c["id"]] = self.shared[c["id"]]
        self.users.append(u)
        return u

    # the default (first) user, for the single-account tests
    @property
    def default(self):
        return self.users[0]

    code = property(lambda s: s.default.code)
    access = property(lambda s: s.default.access)
    calendars = property(lambda s: s.default.calendars)
    events = property(lambda s: s.default.events)

    @property
    def revoked(self):
        return self.default.revoked

    @revoked.setter
    def revoked(self, value):
        self.default.revoked = value

    def add(self, cal_id, summary, start, end, user=None, **extra):
        u = next((x for x in self.users if x.email == user), self.default) if user else self.default
        key = "date" if len(start) == 10 else "dateTime"
        ev = {"id": f"ev{self.next_id}", "summary": summary, "start": {key: start}, "end": {key: end}, **extra}
        self.next_id += 1
        u.events[cal_id].append(ev)
        return ev

    @staticmethod
    def _bounds(ev):
        def p(part):
            v = part.get("dateTime") or part["date"]
            if len(v) == 10:
                return datetime.fromisoformat(v + "T00:00:00+00:00")
            d = datetime.fromisoformat(v.replace("Z", "+00:00"))
            # like Google: a local time without offset is read in the given time zone
            return d if d.tzinfo else d.replace(tzinfo=ZoneInfo(part.get("timeZone") or "UTC"))
        return p(ev["start"]), p(ev["end"])

    def _pkce_ok(self, verifier):
        return self.challenge == base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")

    def __call__(self, method, url, *, params=None, form=None, body=None, token=None, timeout=15):
        self.calls.append((method, url))
        if self.offline:
            raise CalendarError("Google is not reachable (no internet?)")
        if url == TOKEN_URL:
            if form["grant_type"] == "authorization_code":
                u = next((x for x in self.users if x.code == form["code"]), None)
                if u is None or not self._pkce_ok(form["code_verifier"]):
                    return 400, {"error": "invalid_grant", "error_description": "Bad code or verifier"}
                u.revoked = False
                return 200, {"access_token": u.access, "expires_in": 3600, "refresh_token": u.refresh,
                             "scope": " ".join(self.granted), "id_token": id_token(u.email)}
            u = next((x for x in self.users if x.refresh == form["refresh_token"]), None)
            if u is None or u.revoked:
                return 400, {"error": "invalid_grant"}
            u.access_n += 1
            return 200, {"access_token": u.access, "expires_in": 3600}
        if url == REVOKE_URL:
            for u in self.users:
                if u.refresh == form["token"]:
                    u.revoked = True
            return 200, {}
        u = next((x for x in self.users if x.access == token and not x.revoked), None)
        if u is None:
            return 401, {"error": {"message": "Invalid Credentials"}}
        if self.fail_with:
            return self.fail_with[0], {"error": {"message": self.fail_with[1]}}
        path = url[len(API):]
        if path == "/users/me/calendarList":
            if "https://www.googleapis.com/auth/calendar.readonly" not in self.granted:
                return 403, {"error": {"message": "Request had insufficient authentication scopes."}}
            return 200, {"items": u.calendars}
        parts = path.split("/")  # ['', 'calendars', '<id>', 'events', ('<event id>')]
        cal_id = urllib.parse.unquote(parts[2])
        if cal_id == "primary":  # Google's alias for the account's main calendar
            cal_id = next(c["id"] for c in u.calendars if c.get("primary"))
        evs = u.events[cal_id]
        if method == "GET":
            lo = datetime.fromisoformat(params["timeMin"].replace("Z", "+00:00"))
            hi = datetime.fromisoformat(params["timeMax"].replace("Z", "+00:00"))
            hits = [e for e in evs if self._bounds(e)[0] < hi and self._bounds(e)[1] > lo]
            start = int(params.get("pageToken", 0))
            page = hits[start:start + self.page_size]
            more = start + self.page_size < len(hits)
            return 200, {"items": page, **({"nextPageToken": str(start + self.page_size)} if more else {})}
        if method == "POST":
            ev = {**body, "id": f"ev{self.next_id}"}
            self.next_id += 1
            evs.append(ev)
            return 200, ev
        ev_id = urllib.parse.unquote(parts[4])
        ev = next(e for e in evs if e["id"] == ev_id)
        if method == "PATCH":
            ev.update(body)
            return 200, ev
        if method == "DELETE":
            evs.remove(ev)
            return 204, {}
        return 400, {}
