import json
import os
import stat
import urllib.parse
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from azaan.gcal import CalendarError, GoogleCalendar, NotSignedIn, cal_key, parse_client_config
from fake_google import FAMILY, HOLIDAYS, FakeGoogle

TZ = ZoneInfo("Europe/Vienna")
NOW = datetime(2026, 11, 21, 10, 0, tzinfo=TZ)
CLIENT = {"installed": {"client_id": "123-abc.apps.googleusercontent.com", "client_secret": "s3cret"}}
REDIRECT = "http://127.0.0.1:8080/api/calendar/oauth/callback"
ME = "user@example.com"
ME_CAL = cal_key(ME, ME)  # the primary calendar of the first account
AMINA = "amina@example.com"


def sign_in(g, fake, code):
    q = urllib.parse.parse_qs(urllib.parse.urlparse(g.start_login(REDIRECT, NOW)).query)
    fake.challenge = q["code_challenge"][0]
    return g.finish_login(code, q["state"][0], NOW)


def signed_in(tmp_path, fake=None):
    fake = fake or FakeGoogle()
    g = GoogleCalendar(tmp_path, TZ, http=fake)
    g.save_client(CLIENT)
    sign_in(g, fake, fake.code)
    return g, fake


def add_amina(fake):
    """A second Google account that also sees the shared Family and Holidays calendars."""
    return fake.add_user(AMINA, "code-amina", [
        {"id": AMINA, "summary": "Amina", "backgroundColor": "#8e24aa", "accessRole": "owner", "primary": True},
        {"id": FAMILY, "summary": "Family", "backgroundColor": "#e67c73", "accessRole": "reader"},
        {"id": HOLIDAYS, "summary": "Holidays", "backgroundColor": "#0b8043", "accessRole": "reader"},
    ])


# ---------------------------------------------------------------- client and sign-in


def test_client_config_formats():
    assert parse_client_config(CLIENT) == {"client_id": "123-abc.apps.googleusercontent.com", "client_secret": "s3cret"}
    assert parse_client_config({"client_id": "x.apps.googleusercontent.com", "client_secret": "y"})["client_secret"] == "y"
    with pytest.raises(CalendarError, match="Desktop app"):
        parse_client_config({"web": CLIENT["installed"]})
    with pytest.raises(CalendarError):
        parse_client_config({"client_id": "nope", "client_secret": "y"})


def test_login_url_uses_pkce_offline_access_account_choice_and_the_scopes(tmp_path):
    g = GoogleCalendar(tmp_path, TZ, http=FakeGoogle())
    with pytest.raises(CalendarError, match="client"):
        g.start_login(REDIRECT, NOW)
    g.save_client(CLIENT)
    q = urllib.parse.parse_qs(urllib.parse.urlparse(g.start_login(REDIRECT, NOW)).query)
    assert q["redirect_uri"] == [REDIRECT] and q["code_challenge_method"] == ["S256"] and q["access_type"] == ["offline"]
    assert q["prompt"] == ["select_account consent"]  # Google lets you choose (or add) the account
    scopes = q["scope"][0].split()
    assert "https://www.googleapis.com/auth/calendar.events" in scopes and "email" in scopes
    assert "https://www.googleapis.com/auth/calendar" not in scopes  # not the full calendar settings scope


def test_sign_in_stores_private_files(tmp_path):
    g, _ = signed_in(tmp_path)
    assert g.connected and [a["email"] for a in g.accounts] == [ME]
    for name in ("google_accounts.json", "google_client.json"):
        assert stat.S_IMODE(os.stat(tmp_path / name).st_mode) == 0o600


def test_sign_in_rejects_unknown_state_and_wrong_verifier(tmp_path):
    fake = FakeGoogle()
    g = GoogleCalendar(tmp_path, TZ, http=fake)
    g.save_client(CLIENT)
    state = urllib.parse.parse_qs(urllib.parse.urlparse(g.start_login(REDIRECT, NOW)).query)["state"][0]
    with pytest.raises(CalendarError, match="unknown or expired"):
        g.finish_login("good-code", "forged-state", NOW)
    fake.challenge = "something-else"  # the verifier does not match
    with pytest.raises(CalendarError, match="Sign-in failed"):
        g.finish_login("good-code", state, NOW)
    assert not g.connected


def test_manual_sign_in_from_a_pasted_address(tmp_path):
    fake = FakeGoogle()
    g = GoogleCalendar(tmp_path, TZ, http=fake)
    g.save_client(CLIENT)
    q = urllib.parse.parse_qs(urllib.parse.urlparse(g.start_login(REDIRECT, NOW)).query)
    fake.challenge = q["code_challenge"][0]
    with pytest.raises(CalendarError, match="no sign-in code"):
        g.finish_login_from_url("http://127.0.0.1:8080/api/calendar/oauth/callback", NOW)
    pasted = f"  http://127.0.0.1:8080/api/calendar/oauth/callback?state={q['state'][0]}&code=good-code&scope=x  "
    assert g.finish_login_from_url(pasted, NOW) == ME and g.connected


def test_an_old_single_sign_in_is_kept(tmp_path):
    (tmp_path / "google_token.json").write_text(json.dumps({"refresh_token": "refresh-" + ME, "email": ME}))
    g = GoogleCalendar(tmp_path, TZ, http=FakeGoogle())
    assert [a["email"] for a in g.accounts] == [ME] and not (tmp_path / "google_token.json").exists()


# ---------------------------------------------------------------- reading


def test_sync_reads_calendars_and_all_pages(tmp_path):
    g, fake = signed_in(tmp_path)
    for i in range(5):
        fake.add(ME, f"Meeting {i}", f"2026-11-2{i + 2}T09:00:00+01:00", f"2026-11-2{i + 2}T10:00:00+01:00")
    fake.add(HOLIDAYS, "Holiday", "2026-12-08", "2026-12-09")
    assert g.sync([], NOW)
    assert [c["name"] for c in g.calendars] == ["Me", "Family", "Holidays"]  # primary first
    assert [c["writable"] for c in g.calendars] == [True, True, False]
    assert len([e for e in g.events if e["calendar_key"] == ME_CAL]) == 5  # 3 pages of 2
    hol = next(e for e in g.events if e["title"] == "Holiday")
    assert hol["all_day"] and not hol["editable"] and hol["color"] == "#0b8043" and hol["account"] == ME
    g.sync([ME_CAL], NOW + timedelta(minutes=5))  # a hidden calendar is not synced
    assert {e["calendar_key"] for e in g.events} == {cal_key(ME, HOLIDAYS)}


def test_access_token_is_refreshed_and_revocation_signs_out(tmp_path):
    g, fake = signed_in(tmp_path)
    g.sync([], NOW)
    later = NOW + timedelta(hours=2)  # the access token has expired
    assert g.sync([], later) and fake.access.endswith("-2")
    fake.revoked = True
    accounts = json.loads((tmp_path / "google_accounts.json").read_text())
    accounts["accounts"][0]["expires"] = NOW.isoformat()
    (tmp_path / "google_accounts.json").write_text(json.dumps(accounts))
    assert not g.sync([], later + timedelta(hours=2))
    assert "sign in again" in g.error and not g.connected


def test_offline_keeps_the_cache_and_marks_it(tmp_path):
    g, fake = signed_in(tmp_path)
    fake.add(ME, "Dentist", "2026-11-23T09:00:00+01:00", "2026-11-23T10:00:00+01:00")
    g.sync([], NOW)
    fake.offline = True
    start, end = datetime(2026, 11, 23, tzinfo=TZ), datetime(2026, 11, 30, tzinfo=TZ)
    r = g.events_between(start, end, [], NOW + timedelta(minutes=20))
    assert r["offline"] and [e["title"] for e in r["events"]] == ["Dentist"]
    assert not g.sync([], NOW + timedelta(minutes=20)) and g.offline(NOW + timedelta(minutes=20))
    again = GoogleCalendar(tmp_path, TZ, http=fake)  # the cache survives a restart
    assert [e["title"] for e in again.events] == ["Dentist"] and again.calendars


def test_next_event(tmp_path):
    g, fake = signed_in(tmp_path)
    fake.add(ME, "Done", "2026-11-21T08:00:00+01:00", "2026-11-21T09:00:00+01:00")
    fake.add(ME, "Running", "2026-11-21T09:30:00+01:00", "2026-11-21T11:00:00+01:00")
    fake.add(ME, "Later", "2026-11-21T15:00:00+01:00", "2026-11-21T16:00:00+01:00")
    fake.add(HOLIDAYS, "Holiday", "2026-12-08", "2026-12-09")
    g.sync([], NOW)
    nxt = g.next_event([], NOW)
    assert nxt["title"] == "Running" and nxt["running"]
    assert g.next_event([], NOW + timedelta(hours=1, minutes=5))["title"] == "Later"
    assert g.next_event([], NOW + timedelta(hours=7)) is None  # future all-day events are not "next"
    assert g.next_event([ME_CAL], NOW) is None


# ---------------------------------------------------------------- two accounts


def test_two_accounts_shared_calendars_once_and_both_accounts_events(tmp_path):
    fake = FakeGoogle()
    add_amina(fake)
    g, _ = signed_in(tmp_path, fake)
    assert sign_in(g, fake, "code-amina") == AMINA
    assert [a["email"] for a in g.accounts] == [ME, AMINA]
    fake.add(ME, "Mine", "2026-11-23T09:00:00+01:00", "2026-11-23T10:00:00+01:00")
    fake.add(AMINA, "Hers", "2026-11-23T11:00:00+01:00", "2026-11-23T12:00:00+01:00", user=AMINA)
    fake.add(FAMILY, "Family trip", "2026-11-24T09:00:00+01:00", "2026-11-24T18:00:00+01:00")
    fake.add(HOLIDAYS, "Holiday", "2026-12-08", "2026-12-09")
    assert g.sync([], NOW)
    names = [(c["account"], c["name"], c["writable"]) for c in g.calendars]
    assert names == [(ME, "Me", True), (ME, "Family", True), (ME, "Holidays", False), (AMINA, "Amina", True)]
    titles = sorted(e["title"] for e in g.events)
    assert titles == ["Family trip", "Hers", "Holiday", "Mine"]  # shared calendars only once
    hers = next(e for e in g.events if e["title"] == "Hers")
    assert hers["account"] == AMINA and hers["calendar_key"] == cal_key(AMINA, AMINA) and hers["editable"]
    # an event goes to the chosen account's calendar
    g.create({"calendar_key": cal_key(AMINA, AMINA), "title": "Hers too", "start": "2026-11-25T10:00",
              "end": "2026-11-25T11:00"}, NOW)
    assert [e["summary"] for e in fake.users[1].events[AMINA]] == ["Hers", "Hers too"]
    assert fake.default.events[ME][-1]["summary"] == "Mine"  # nothing went to the other account


def test_shared_calendar_uses_the_account_that_may_write(tmp_path):
    fake = FakeGoogle()
    add_amina(fake)  # Amina may only read Family, the first user may write: Family is listed under the first user
    g = GoogleCalendar(tmp_path, TZ, http=fake)
    g.save_client(CLIENT)
    sign_in(g, fake, "code-amina")  # Amina first this time
    sign_in(g, fake, fake.code)
    g.sync([], NOW)
    fam = next(c for c in g.calendars if c["id"] == FAMILY)
    assert fam["account"] == ME and fam["writable"]


def test_sign_out_one_account_keeps_the_other(tmp_path):
    fake = FakeGoogle()
    amina = add_amina(fake)
    g, _ = signed_in(tmp_path, fake)
    sign_in(g, fake, "code-amina")
    fake.add(AMINA, "Hers", "2026-11-23T11:00:00+01:00", "2026-11-23T12:00:00+01:00", user=AMINA)
    fake.add(ME, "Mine", "2026-11-23T09:00:00+01:00", "2026-11-23T10:00:00+01:00")
    g.sync([], NOW)
    g.logout(AMINA)
    assert amina.revoked and not fake.revoked and [a["email"] for a in g.accounts] == [ME]
    assert {e["title"] for e in g.events} == {"Mine"} and all(c["account"] == ME for c in g.calendars)
    assert g.sync([], NOW + timedelta(minutes=1)) and {e["title"] for e in g.events} == {"Mine"}


def test_one_expired_account_does_not_stop_the_other(tmp_path):
    fake = FakeGoogle()
    amina = add_amina(fake)
    g, _ = signed_in(tmp_path, fake)
    sign_in(g, fake, "code-amina")
    fake.add(ME, "Mine", "2026-11-23T09:00:00+01:00", "2026-11-23T10:00:00+01:00")
    amina.revoked = True
    accounts = json.loads((tmp_path / "google_accounts.json").read_text())
    for a in accounts["accounts"]:
        a["expires"] = NOW.isoformat()  # both need a new access token; Amina's refresh fails
    (tmp_path / "google_accounts.json").write_text(json.dumps(accounts))
    assert g.sync([], NOW + timedelta(minutes=1))
    assert {e["title"] for e in g.events} == {"Mine"} and AMINA in g.error and "sign in again" in g.error
    assert [a["email"] for a in g.accounts] == [ME]


# ---------------------------------------------------------------- changing events


def test_create_update_delete(tmp_path):
    g, fake = signed_in(tmp_path)
    g.sync([], NOW)
    fam = cal_key(ME, FAMILY)
    ev = g.create({"calendar_key": fam, "title": "  Picnic ", "start": "2026-11-28T12:00", "end": "2026-11-28T14:00",
                   "location": "Steinhof"}, NOW)
    stored = fake.events[FAMILY][0]
    assert ev["title"] == "Picnic" and stored["start"] == {"dateTime": "2026-11-28T12:00:00", "timeZone": "Europe/Vienna"}
    day = g.create({"calendar_key": ME_CAL, "title": "Trip", "start": "2026-12-01", "end": "2026-12-03", "all_day": True}, NOW)
    assert fake.events[ME][-1]["end"] == {"date": "2026-12-04"} and day["all_day"]  # end exclusive
    g.update(fam, ev["id"], {"title": "Picnic (moved)", "start": "2026-11-29T12:00", "end": "2026-11-29T13:00"}, NOW)
    assert stored["summary"] == "Picnic (moved)" and stored["start"]["dateTime"] == "2026-11-29T12:00:00"
    g.delete(fam, ev["id"], NOW)
    assert fake.events[FAMILY] == []
    with pytest.raises(CalendarError, match="cannot change"):  # read-only calendar
        g.create({"calendar_key": cal_key(ME, HOLIDAYS), "title": "x", "start": "2026-11-28T12:00",
                  "end": "2026-11-28T13:00"}, NOW)
    with pytest.raises(CalendarError, match="title"):
        g.create({"calendar_key": ME_CAL, "title": "  ", "start": "2026-11-28T12:00", "end": "2026-11-28T13:00"}, NOW)
    with pytest.raises(CalendarError, match="after the start"):
        g.create({"calendar_key": ME_CAL, "title": "x", "start": "2026-11-28T12:00", "end": "2026-11-28T11:00"}, NOW)


def test_events_written_with_a_time_zone_are_found_again(tmp_path):
    g, _ = signed_in(tmp_path)
    g.sync([], NOW)
    g.create({"calendar_key": ME_CAL, "title": "Lunch", "start": "2026-11-26T11:47", "end": "2026-11-26T12:47"}, NOW)
    r = g.events_between(datetime(2026, 11, 26, tzinfo=TZ), datetime(2026, 11, 27, tzinfo=TZ), [], NOW)
    assert [e["title"] for e in r["events"]] == ["Lunch"]


def test_logout_all_revokes_and_forgets(tmp_path):
    g, fake = signed_in(tmp_path)
    g.sync([], NOW)
    g.logout()
    assert fake.revoked and not g.connected and g.events == [] and not (tmp_path / "calendar_cache.json").exists()
    with pytest.raises(NotSignedIn):
        g._access_token(ME, NOW)


# ---------------------------------------------------------------- unticked boxes on Google's consent screen


def test_without_the_calendar_list_the_main_calendar_still_works(tmp_path):
    fake = FakeGoogle()
    fake.granted = ["openid", "https://www.googleapis.com/auth/userinfo.email",
                    "https://www.googleapis.com/auth/calendar.events"]  # "see your calendars" left unticked
    g, _ = signed_in(tmp_path, fake)
    fake.add(ME, "Dentist", "2026-11-23T09:00:00+01:00", "2026-11-23T10:00:00+01:00")
    assert g.sync([], NOW)
    assert [(c["id"], c["writable"]) for c in g.calendars] == [("primary", True)]
    assert [e["title"] for e in g.events] == ["Dentist"]
    assert "only the main calendar" in g.error and "sign in again" in g.error and not g.offline(NOW)
    ev = g.create({"calendar_key": cal_key(ME, "primary"), "title": "Lunch", "start": "2026-11-26T12:00",
                   "end": "2026-11-26T13:00"}, NOW)
    assert ev["title"] == "Lunch" and fake.events[ME][-1]["summary"] == "Lunch"


def test_a_sign_in_without_event_access_is_refused(tmp_path):
    fake = FakeGoogle()
    fake.granted = ["openid", "https://www.googleapis.com/auth/userinfo.email"]  # all calendar boxes unticked
    g = GoogleCalendar(tmp_path, TZ, http=fake)
    g.save_client(CLIENT)
    with pytest.raises(CalendarError, match="tick all boxes"):
        sign_in(g, fake, fake.code)
    assert not g.connected and fake.revoked  # nothing kept, Google's grant revoked again


def test_other_google_errors_are_not_reported_as_offline(tmp_path):
    g, fake = signed_in(tmp_path)
    fake.add(ME, "Dentist", "2026-11-23T09:00:00+01:00", "2026-11-23T10:00:00+01:00")
    g.sync([], NOW)
    week = (datetime(2026, 11, 23, tzinfo=TZ), datetime(2026, 11, 30, tzinfo=TZ))
    fake.fail_with = (500, "Backend Error")  # Google has a problem: reported as such, not as "offline"
    r = g.events_between(*week, [], NOW)
    assert r["offline"] is False and r["error"] == "Backend Error" and [e["title"] for e in r["events"]] == ["Dentist"]
    assert not g.sync([], NOW + timedelta(minutes=20)) and not g.offline(NOW + timedelta(minutes=20))
    fake.fail_with, fake.offline = None, True  # no internet: offline
    r = g.events_between(*week, [], NOW)
    assert r["offline"] is True and "not reachable" in r["error"]
