import io
import json
import shutil
import zipfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from azaan.audio import AudioManager
from azaan.server import create_app
from azaan.service import AzaanService, Paths
from azaan.timesync import SystemClock
from fakes import FakeBackend
from test_timesync import SHOW, ZONES, FakeRunner

TZ = ZoneInfo("Europe/Vienna")
SAMPLE = Path(__file__).resolve().parent.parent / "defaults" / "prayer_times_sample.csv"
LOCAL = ("127.0.0.1", 50000)
REMOTE = ("192.168.1.50", 50000)


@pytest.fixture
def env(tmp_path):
    (tmp_path / "data" / "audio").mkdir(parents=True)
    (tmp_path / "data" / "sounds").mkdir(parents=True)
    shutil.copy(SAMPLE, tmp_path / "data" / "prayer_times.csv")
    for n in ("fajr", "dhuhr", "asr", "maghrib", "isha"):
        (tmp_path / "data" / "audio" / f"{n}.mp3").write_bytes(b"x")
    svc = AzaanService(Paths(tmp_path), AudioManager(FakeBackend()), TZ)
    runner = FakeRunner({"timedatectl show": SHOW, "timedatectl list-timezones": ZONES})
    app = create_app(svc, SystemClock(runner), run_loop=False,
                     now=lambda: datetime(2026, 11, 8, 10, 0, tzinfo=TZ))
    return app, svc, runner, tmp_path


@pytest.fixture
def local(env):
    with TestClient(env[0], client=LOCAL) as c:
        yield c


@pytest.fixture
def remote(env):
    with TestClient(env[0], client=REMOTE) as c:
        yield c


# ---------------------------------------------------------------- auth


def test_touch_screen_needs_no_pin(local):
    assert local.get("/api/auth").json() == {"local": True, "pin_set": False, "authenticated": True}
    assert local.get("/api/settings").status_code == 200


def test_remote_needs_pin(remote):
    assert remote.get("/api/settings").status_code == 401
    assert remote.get("/api/state").status_code == 200  # home screen stays readable
    assert remote.post("/api/audio/stop").status_code == 200  # Stop is allowed for everyone


def test_first_visit_creates_pin_then_login(env, remote):
    assert remote.post("/api/auth/pin", json={"pin": "12"}).status_code == 422
    assert remote.post("/api/auth/pin", json={"pin": "4711"}).status_code == 200
    assert remote.get("/api/settings").status_code == 200  # creator is logged in
    remote.post("/api/auth/logout")
    assert remote.get("/api/settings").status_code == 401
    # once a PIN exists, nobody else may set a new one without logging in
    assert remote.post("/api/auth/pin", json={"pin": "0000"}).status_code == 401
    assert remote.post("/api/auth/login", json={"pin": "0000"}).status_code == 401
    assert remote.post("/api/auth/login", json={"pin": "4711"}).status_code == 200
    assert remote.get("/api/settings").status_code == 200
    stored = json.loads((env[3] / "config" / "auth.json").read_text())
    assert "4711" not in json.dumps(stored)


def test_lockout_after_wrong_pins(env, remote, local):
    local.post("/api/auth/pin", json={"pin": "4711"})
    for _ in range(5):
        assert remote.post("/api/auth/login", json={"pin": "1111"}).json()["detail"] == "Wrong PIN"
    r = remote.post("/api/auth/login", json={"pin": "4711"})
    assert r.status_code == 401 and "Too many" in r.json()["detail"]


# ---------------------------------------------------------------- settings


def test_get_and_put_settings(local, env):
    s = local.get("/api/settings").json()
    s["prayers"]["fajr"]["label"] = "الفجر"
    s["prayers"]["fajr"]["volume"] = 40
    s["hijri"]["method"] = "tabular_civil"
    r = local.put("/api/settings", json=s)
    assert r.status_code == 200
    assert env[1].settings.prayers["fajr"].label == "الفجر"
    saved = json.loads((env[3] / "config" / "settings.json").read_text())
    assert saved["prayers"]["fajr"]["volume"] == 40
    assert local.get("/api/state").json()["entries"][0]["label"] == "الفجر"


def test_put_settings_rejects_invalid(local, env):
    s = local.get("/api/settings").json()
    s["prayers"]["isha"]["volume"] = 150
    r = local.put("/api/settings", json=s)
    assert r.status_code == 422
    assert "isha: volume must be between 0 and 100" in r.json()["detail"]["errors"]
    s["prayers"]["isha"]["volume"] = "loud"
    assert local.put("/api/settings", json=s).status_code == 422
    assert env[1].settings.prayers["isha"].volume == 80


def test_meta(local):
    m = local.get("/api/meta").json()
    assert m["custom_fajr_today"] == {"fajr": "05:03", "sunrise": "06:50", "gap": 107,
                                      "fajr_minutes": 303, "sunrise_minutes": 410}
    assert m["csv"]["days"] == 365 and m["csv"]["dst_shifts"] == 2
    assert m["csv"]["custom_fajr_year_limit"] == 102
    assert [f["stem"] for f in m["audio_files"]] == ["asr", "dhuhr", "fajr", "isha", "maghrib"]
    assert len(m["hijri_methods"]) == 3


def test_hijri_preview(local):
    a = local.get("/api/hijri/preview", params={"method": "umm_al_qura", "adjust": 0}).json()
    b = local.get("/api/hijri/preview", params={"method": "umm_al_qura", "adjust": 1}).json()
    assert b["day"] == a["day"] + 1 or b["day"] == 1


# ---------------------------------------------------------------- CSV upload


def test_csv_upload_valid_and_normalised(local, env):
    text = SAMPLE.read_text()
    r = local.post("/api/csv", params={"normalize": "true"}, content=text.encode())
    assert r.status_code == 200 and r.json()["normalized"]
    assert r.json()["csv"]["dst_shifts"] == 0
    assert list((env[3] / "config" / "backups").glob("prayer_times-*.csv"))
    assert local.get("/api/csv").text.startswith("date,fajr")


def test_csv_upload_invalid_keeps_old(local, env):
    r = local.post("/api/csv", content=b"date,fajr\nJan 1,05:00\n")
    assert r.status_code == 422 and r.json()["detail"]["errors"]
    assert env[1].table is not None and len(env[1].table.rows) == 365


# ---------------------------------------------------------------- audio files


def test_upload_list_delete_audio(local, env):
    r = local.post("/api/files/audio", params={"filename": "Mishary Fajr.mp3"}, content=b"ID3data")
    assert r.status_code == 200 and r.json()["id"] == "Mishary Fajr.mp3" and r.json()["label"] == "Mishary Fajr.mp3"
    assert "Mishary Fajr.mp3" in [f["name"] for f in r.json()["files"]]
    assert (env[3] / "data" / "audio" / "Mishary Fajr.mp3").read_bytes() == b"ID3data"
    assert local.delete("/api/files/audio/Mishary Fajr.mp3").status_code == 200
    assert not (env[3] / "data" / "audio" / "Mishary Fajr.mp3").exists()


@pytest.mark.parametrize("name", ["x.exe", "", "noextension"])
def test_upload_rejects_bad_names(local, name):
    r = local.post("/api/files/sounds", params={"filename": name}, content=b"x")
    assert r.status_code == 422


@pytest.mark.parametrize("name,file_id", [(".hidden.mp3", "hidden.mp3"), ("a\x00.mp3", "a.mp3"),
                                          ("Azan – Makkah's.mp3", "Azan _ Makkah_s.mp3")])
def test_upload_odd_names_get_a_safe_id(local, env, name, file_id):
    r = local.post("/api/files/sounds", params={"filename": name}, content=b"x")
    assert r.status_code == 200 and r.json()["id"] == file_id
    on_disk = [p.name for p in (env[3] / "data" / "sounds").iterdir()]
    assert on_disk == [file_id] and not any(n.startswith(".") or "\x00" in n for n in on_disk)


def test_upload_strips_directories(local, env):
    r = local.post("/api/files/sounds", params={"filename": "../../evil.mp3"}, content=b"x")
    assert r.status_code == 200
    assert (env[3] / "data" / "sounds" / "evil.mp3").exists()
    assert not (env[3] / "evil.mp3").exists() and not (env[3] / "data" / "evil.mp3").exists()


def test_upload_updates_missing_file_banner(local, env):
    (env[3] / "data" / "audio" / "isha.mp3").unlink()
    env[1].reload_audio_check()
    assert any(b["code"] == "audio" for b in local.get("/api/state").json()["banners"])
    local.post("/api/files/audio", params={"filename": "isha.ogg"}, content=b"x")
    assert not any(b["code"] == "audio" for b in env[1].snapshot(datetime(2026, 11, 8, 10, 0, tzinfo=TZ))["banners"])


def test_test_playback(local, env):
    state = local.post("/api/audio/test", json={"kind": "azaan", "key": "fajr"}).json()
    assert state["playing"]["kind"] == "test"
    (env[3] / "data" / "sounds" / "beep.wav").write_bytes(b"x")
    local.post("/api/audio/test", json={"kind": "sound", "file": "beep.wav", "volume": 30})
    assert env[1].audio.backend.started[-1] == ("beep.wav", "auto", 30)


# ---------------------------------------------------------------- time


def test_time_status_and_timezone(local, env):
    t = local.get("/api/time").json()
    assert t["timezone"] == "Europe/Vienna" and t["synchronized"] is False
    assert "Europe/Berlin" in t["timezones"]
    assert local.post("/api/time/timezone", json={"name": "Europe/Berlin"}).status_code == 200
    assert ["sudo", "-n", "timedatectl", "set-timezone", "Europe/Berlin"] in env[2].calls
    assert str(env[1].tz) == "Europe/Berlin"
    assert local.post("/api/time/timezone", json={"name": "Mars/Base"}).status_code == 422


def test_manual_time(local, env):
    assert local.post("/api/time/set", json={"local": "2026-11-08T10:15"}).status_code == 200
    assert ["sudo", "-n", "timedatectl", "set-time", "2026-11-08 10:15:00"] in env[2].calls
    assert local.post("/api/time/set", json={"local": "yesterday"}).status_code == 422


def test_sync_now(local, env):
    assert local.post("/api/time/sync").status_code == 200
    assert ["sudo", "-n", "systemctl", "restart", "systemd-timesyncd"] in env[2].calls


# ---------------------------------------------------------------- backup


def test_backup_and_restore(local, env):
    s = local.get("/api/settings").json()
    s["prayers"]["asr"]["label"] = "Asr (Hanafi)"
    local.put("/api/settings", json=s)
    data = local.get("/api/backup", params={"audio": "true"}).content
    names = set(zipfile.ZipFile(io.BytesIO(data)).namelist())
    assert {"settings.json", "prayer_times.csv", "audio/fajr.mp3"} <= names
    s["prayers"]["asr"]["label"] = "changed"
    local.put("/api/settings", json=s)
    (env[3] / "data" / "audio" / "fajr.mp3").unlink()
    r = local.post("/api/backup", content=data)
    assert r.status_code == 200 and r.json()["audio_files"] == 5
    assert env[1].settings.prayers["asr"].label == "Asr (Hanafi)"
    assert (env[3] / "data" / "audio" / "fajr.mp3").exists()


def test_restore_rejects_bad_files(local):
    assert local.post("/api/backup", content=b"not a zip").status_code == 422
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("other.txt", "x")
    assert local.post("/api/backup", content=buf.getvalue()).status_code == 422
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("settings.json", json.dumps({"audio": {"master_volume": 500}}))
    assert local.post("/api/backup", content=buf.getvalue()).status_code == 422


def test_log(local):
    local.post("/api/time/sync")
    entries = local.get("/api/log").json()
    assert entries[0]["message"] == "time sync requested"


# ---------------------------------------------------------------- bell: azaan on/off per prayer


def _row(state, key):
    return next(e for e in state["entries"] if e["key"] == key)


def test_bell_turns_azaan_off_and_on(local, env):
    svc = env[1]
    state = local.post("/api/prayers/fajr/azaan", json={"enabled": False}).json()
    assert _row(state, "fajr")["azaan"] is False and svc.settings.prayers["fajr"].azaan_enabled is False
    state = local.post("/api/prayers/fajr/azaan", json={"enabled": True}).json()
    assert _row(state, "fajr")["azaan"] is True
    # saved to settings.json: a fresh start sees it
    local.post("/api/prayers/asr/azaan", json={"enabled": False})
    again = AzaanService(Paths(env[3]), AudioManager(FakeBackend()), TZ)
    assert again.settings.prayers["asr"].azaan_enabled is False and again.settings.prayers["fajr"].azaan_enabled


def test_bell_cannot_turn_on_without_azaan_file(local, env):
    svc = env[1]
    assert svc.settings.prayers["sunrise"].azaan_enabled is False  # default; no sunrise.mp3 in the fixture
    r = local.post("/api/prayers/sunrise/azaan", json={"enabled": True})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "no_audio" and detail["key"] == "sunrise" and "sunrise" in detail["message"]
    assert svc.settings.prayers["sunrise"].azaan_enabled is False  # nothing changed
    # a file deleted after setup is caught the same way (checked live, not from a cache)
    (env[3] / "data" / "audio" / "isha.mp3").unlink()
    local.post("/api/prayers/isha/azaan", json={"enabled": False})
    assert local.post("/api/prayers/isha/azaan", json={"enabled": True}).status_code == 409
    # turning off always works, even without a file
    (env[3] / "data" / "audio" / "sunrise.mp3").write_bytes(b"x")
    assert local.post("/api/prayers/sunrise/azaan", json={"enabled": True}).status_code == 200
    (env[3] / "data" / "audio" / "sunrise.mp3").unlink()
    assert local.post("/api/prayers/sunrise/azaan", json={"enabled": False}).status_code == 200


def test_bell_unknown_prayer_and_pin(local, remote):
    assert local.post("/api/prayers/brunch/azaan", json={"enabled": False}).status_code == 404
    assert local.post("/api/prayers/fajr/azaan", json={}).status_code == 422
    assert remote.post("/api/prayers/fajr/azaan", json={"enabled": False}).status_code == 401


# ---------------------------------------------------------------- display names for audio files


def _files(local, kind="audio"):
    return {f["name"]: f["label"] for f in local.get(f"/api/files/{kind}").json()}


def test_same_name_upload_keeps_both_files(local, env):
    first = local.post("/api/files/sounds", params={"filename": "Beep.mp3"}, content=b"one").json()
    second = local.post("/api/files/sounds", params={"filename": "Beep.mp3"}, content=b"two").json()
    assert first["id"] == "Beep.mp3" and second["id"] != "Beep.mp3" and second["id"].endswith(".mp3")
    assert (first["label"], second["label"]) == ("Beep.mp3", "Beep.mp3 (2)")
    sounds = env[3] / "data" / "sounds"
    assert (sounds / "Beep.mp3").read_bytes() == b"one" and (sounds / second["id"]).read_bytes() == b"two"


def test_rename_changes_only_the_display_name(local, env):
    svc = env[1]
    # a prayer and an alarm that use the files
    s = local.get("/api/settings").json()
    s["prayers"]["maghrib"]["audio_file"] = "maghrib.mp3"
    assert local.put("/api/settings", json=s).status_code == 200
    up = local.post("/api/files/sounds", params={"filename": "Wake up.mp3"}, content=b"x").json()
    alarm = {"label": "Morning", "kind": "clock", "time": "06:00", "repeat": "days", "days": [0, 1, 2, 3, 4],
             "sound": up["id"]}
    a = local.post("/api/alarms", json=alarm).json()

    r = local.patch("/api/files/audio/maghrib.mp3", json={"label": "Maghrib – Sheikh Ali"})
    assert r.status_code == 200 and {f["name"]: f["label"] for f in r.json()}["maghrib.mp3"] == "Maghrib – Sheikh Ali"
    assert local.patch(f"/api/files/sounds/{up['id']}", json={"label": "  Gentle   chime "}).status_code == 200
    assert _files(local, "sounds")[up["id"]] == "Gentle chime"  # whitespace tidied

    # nothing on disk or in the settings changed, and nothing is reported missing
    assert (env[3] / "data" / "audio" / "maghrib.mp3").exists()
    assert svc.settings.prayers["maghrib"].audio_file == "maghrib.mp3"
    assert next(x for x in local.get("/api/alarms").json() if x["id"] == a["id"])["sound"] == up["id"]
    fresh_state = svc.snapshot(datetime(2026, 11, 8, 10, 0, tzinfo=TZ))  # recomputed, not the cached /api/state
    assert not [b for b in fresh_state["banners"] if b["code"] == "audio"]
    assert local.post("/api/audio/test", json={"kind": "azaan", "key": "maghrib"}).status_code == 200
    # the menus show the new names
    meta = local.get("/api/meta").json()
    assert {f["name"]: f["label"] for f in meta["audio_files"]}["maghrib.mp3"] == "Maghrib – Sheikh Ali"
    # kept after a restart (a fresh app reads config/audio_names.json)
    app2 = create_app(AzaanService(Paths(env[3]), AudioManager(FakeBackend()), TZ), None, run_loop=False)
    with TestClient(app2, client=LOCAL) as fresh:
        assert _files(fresh)["maghrib.mp3"] == "Maghrib – Sheikh Ali"


def test_rename_validation(local, env):
    local.post("/api/files/sounds", params={"filename": "a.mp3"}, content=b"x")
    local.post("/api/files/sounds", params={"filename": "b.mp3"}, content=b"x")
    assert local.patch("/api/files/sounds/a.mp3", json={"label": "   "}).status_code == 422
    assert local.patch("/api/files/sounds/a.mp3", json={"label": "x" * 81}).status_code == 422
    r = local.patch("/api/files/sounds/a.mp3", json={"label": "B.MP3"})
    assert r.status_code == 409 and r.json()["detail"] == "Another file is already called 'b.mp3'"  # any case
    assert local.patch("/api/files/sounds/nope.mp3", json={"label": "c"}).status_code == 404
    assert local.patch("/api/files/nowhere/a.mp3", json={"label": "c"}).status_code == 404
    assert local.patch("/api/files/sounds/a.mp3", json={"label": "أذان الفجر"}).status_code == 200  # any script
    # renaming back to the file name is allowed and drops the entry
    assert local.patch("/api/files/sounds/a.mp3", json={"label": "a.mp3"}).status_code == 200
    names = json.loads((env[3] / "config" / "audio_names.json").read_text(encoding="utf-8"))
    assert "a.mp3" not in names["sounds"]


def test_delete_removes_the_display_name(local, env):
    up = local.post("/api/files/sounds", params={"filename": "Tick.mp3"}, content=b"x").json()
    local.patch(f"/api/files/sounds/{up['id']}", json={"label": "Ticking"})
    assert local.delete(f"/api/files/sounds/{up['id']}").status_code == 200
    names = json.loads((env[3] / "config" / "audio_names.json").read_text(encoding="utf-8"))
    assert up["id"] not in names["sounds"]


def test_backup_restores_display_names(local, env):
    local.patch("/api/files/audio/fajr.mp3", json={"label": "Fajr – Makkah"})
    raw = local.get("/api/backup").content
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        assert json.loads(z.read("audio_names.json"))["audio"] == {"fajr.mp3": "Fajr – Makkah"}
    local.patch("/api/files/audio/fajr.mp3", json={"label": "Something else"})
    assert local.post("/api/backup", content=raw).status_code == 200
    assert _files(local)["fajr.mp3"] == "Fajr – Makkah"
    # an older backup without display names leaves the current ones alone
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(buf, "w") as dst:
        for n in src.namelist():
            if n != "audio_names.json":
                dst.writestr(n, src.read(n))
    assert local.post("/api/backup", content=buf.getvalue()).status_code == 200
    assert _files(local)["fajr.mp3"] == "Fajr – Makkah"


def test_default_prayer_file_still_found_after_upload(local, env):
    (env[3] / "data" / "audio" / "asr.mp3").unlink()
    up = local.post("/api/files/audio", params={"filename": "asr.mp3"}, content=b"x").json()
    assert up["id"] == "asr.mp3"  # free name kept, so the default "asr" matches again
    assert not [b for b in local.get("/api/state").json()["banners"] if "Asr" in b["message"]]


def test_display_names_used_in_messages_and_playback(local, env):
    svc, root = env[1], env[3]
    # test playback: the Stop card shows the display name
    local.patch("/api/files/audio/fajr.mp3", json={"label": "Fajr – Makkah"})
    state = local.post("/api/audio/test", json={"kind": "audio", "file": "fajr.mp3", "volume": 50}).json()
    assert state["playing"]["label"] == "Fajr – Makkah"
    # a renamed file that disappears (deleted by hand): the warning quotes its display name
    up = local.post("/api/files/sounds", params={"filename": "chime.mp3"}, content=b"x").json()
    local.patch(f"/api/files/sounds/{up['id']}", json={"label": "Morning chime"})
    local.post("/api/alarms", json={"label": "Wake", "kind": "clock", "time": "06:00", "repeat": "days",
                                    "days": [0], "sound": up["id"]})
    (root / "data" / "sounds" / up["id"]).unlink()
    svc.reload_audio_check()
    fresh_state = svc.snapshot(datetime(2026, 11, 8, 10, 0, tzinfo=TZ))
    msgs = [b["message"] for b in fresh_state["banners"] if b["code"] == "audio"]
    assert "alarm sound 'Morning chime' for 'Wake' not found" in msgs
    # the bell dialog names the azaan file by its display name (here: referenced as "fajr", renamed, then gone)
    local.post("/api/prayers/fajr/azaan", json={"enabled": False})
    (root / "data" / "audio" / "fajr.mp3").unlink()
    r = local.post("/api/prayers/fajr/azaan", json={"enabled": True})
    assert r.status_code == 409 and "'Fajr – Makkah' is missing" in r.json()["detail"]["message"]


def test_meta_reports_the_automatic_timer_sound(local, env):
    assert local.get("/api/meta").json()["timer_auto_sound"] is None  # no sounds yet
    local.post("/api/files/sounds", params={"filename": "zz.mp3"}, content=b"x")
    local.post("/api/files/sounds", params={"filename": "my-alarm.mp3"}, content=b"x")
    assert local.get("/api/meta").json()["timer_auto_sound"] == "my-alarm.mp3"  # name contains "alarm"


# ---------------------------------------------------------------- weather


def test_weather_api(local, remote, env, monkeypatch):
    import azaan.api as api_mod
    from test_weather import raw
    svc = env[1]
    svc.weather._fetch = lambda lat, lon: raw(temp=6.4, code=3)
    assert local.get("/api/weather").json()["available"] is False  # nothing fetched yet
    svc.weather.refresh(svc.settings.weather, datetime(2026, 11, 21, 12, 0, tzinfo=TZ))
    f = remote.get("/api/weather").json()  # open to every device, like the home screen
    assert f["available"] and f["current"]["temperature"] == 6.4 and f["current"]["text"] == "Overcast"
    assert f["location"] == "Vienna" and len(f["daily"]) >= 1 and "Open-Meteo" in f["source"]
    assert local.get("/api/state").json()["weather"]["temperature"] == 6.4
    # place search: PIN for other devices; errors are reported
    monkeypatch.setattr(api_mod, "search_places", lambda q: [{"name": q, "label": q, "latitude": 1, "longitude": 2}])
    assert remote.get("/api/weather/search", params={"q": "Wien"}).status_code == 401
    assert local.get("/api/weather/search", params={"q": "Wien"}).json()[0]["name"] == "Wien"

    def offline(q):
        raise api_mod.WeatherError("weather service not reachable (no internet?)")
    monkeypatch.setattr(api_mod, "search_places", offline)
    r = local.get("/api/weather/search", params={"q": "Wien"})
    assert r.status_code == 502 and "no internet" in r.json()["detail"]


# ---------------------------------------------------------------- connect from another device


def test_network_addresses_for_other_devices(env, local, remote, monkeypatch):
    from azaan import netinfo
    monkeypatch.setattr(netinfo, "local_addresses", lambda: [
        {"interface": "wlan0", "address": "192.168.1.20", "kind": "lan"},
        {"interface": "tailscale0", "address": "100.70.1.2", "kind": "vpn"}])
    monkeypatch.setattr(netinfo, "mdns_name", lambda: "azaan.local")
    assert remote.get("/api/network").status_code == 401  # part of the settings: PIN on other devices
    env[0].state.listen = ("0.0.0.0", 8080)  # what run_server records
    r = local.get("/api/network").json()
    assert r["port"] == 8080 and not r["only_this_device"]
    assert [a["url"] for a in r["addresses"]] == ["http://192.168.1.20:8080", "http://100.70.1.2:8080"]
    assert r["name"] == {"name": "azaan.local", "url": "http://azaan.local:8080"}
    env[0].state.listen = ("0.0.0.0", 80)  # no port in the address on port 80
    assert local.get("/api/network").json()["addresses"][0]["url"] == "http://192.168.1.20"
    env[0].state.listen = ("192.168.1.20", 9000)  # bound to one address: only that one works
    r = local.get("/api/network").json()
    assert [a["url"] for a in r["addresses"]] == ["http://192.168.1.20:9000"]
    env[0].state.listen = ("127.0.0.1", 8080)  # started for this device only
    r = local.get("/api/network").json()
    assert r["only_this_device"] and r["addresses"] == [] and r["name"] is None
    del env[0].state.listen  # not started by run_server (tests): the port of the request
    assert local.get("/api/network").json()["port"] == 80


# ---------------------------------------------------------------- prayer times for the calendar


def test_prayer_times_for_a_date_range(local, remote, env):
    svc = env[1]
    days = remote.get("/api/prayer-times", params={"start": "2026-11-13", "end": "2026-11-15"}).json()  # open
    assert [d["date"] for d in days] == ["2026-11-13", "2026-11-14"]
    fri = {e["key"]: e for e in days[0]["entries"]}
    assert fri["fajr"]["time"] == "05:10" and fri["dhuhr"]["time"] == "11:39" and fri["isha"]["label"] == "Isha"
    assert fri["fajr"]["at"].startswith("2026-11-13T05:10:00+01:00")
    assert "custom_fajr" not in fri and "jumuah" not in fri  # hidden by default
    # visible Custom Fajr and Jumu'ah appear (Jumu'ah only on Fridays); FullCalendar's datetime strings are accepted
    s = svc.settings
    s.prayers["custom_fajr"].visible = s.prayers["jumuah"].visible = True
    svc.apply_settings(s)
    days = local.get("/api/prayer-times", params={"start": "2026-11-13T00:00:00+01:00", "end": "2026-11-15T00:00:00+01:00"}).json()
    assert {"custom_fajr", "jumuah"} <= {e["key"] for e in days[0]["entries"]}
    assert "jumuah" not in {e["key"] for e in days[1]["entries"]}
    one = local.get("/api/prayer-times", params={"start": "2026-07-01"}).json()  # a single day; summer time
    assert len(one) == 1 and one[0]["entries"][0]["at"].endswith("+02:00")
    assert local.get("/api/prayer-times", params={"start": "2026-01-01", "end": "2026-04-01"}).status_code == 422
    assert local.get("/api/prayer-times", params={"start": "soon"}).status_code == 422


def test_hijri_days_match_the_home_screen(local, remote, env):
    svc = env[1]
    s = svc.settings
    s.hijri.adjust_days = 1
    s.hijri.month_names = [f"M{i}" for i in range(1, 13)]
    svc.apply_settings(s)
    days = remote.get("/api/hijri", params={"start": "2026-11-08", "end": "2026-11-10"}).json()  # open
    assert [d["date"] for d in days] == ["2026-11-08", "2026-11-09"]
    # before Maghrib the home screen shows the day's date; from Maghrib on, the date given in from_maghrib
    morning = svc.snapshot(datetime(2026, 11, 8, 10, 0, tzinfo=TZ))
    assert days[0]["text"] == morning["hijri"] and days[0]["month_name"] == morning["hijri_parts"]["month"]
    after = days[0]["from_maghrib"]
    maghrib = datetime.fromisoformat(after["at"])
    assert svc.snapshot(maghrib)["hijri"] == after["text"] == days[1]["text"]
    assert after["time"] == svc.format_time(maghrib)
    # the adjustment moves every day by the same amount as on the home screen
    s.hijri.adjust_days = 0
    svc.apply_settings(s)
    plain = local.get("/api/hijri", params={"start": "2026-11-09"}).json()
    assert len(plain) == 1 and plain[0]["text"] == days[0]["text"]
    # without "change at Maghrib" the day only changes at midnight
    s.hijri.change_at_maghrib = False
    svc.apply_settings(s)
    day = local.get("/api/hijri", params={"start": "2026-11-08"}).json()[0]
    assert day["from_maghrib"] is None
    assert svc.snapshot(maghrib)["hijri"] == day["text"]
    assert local.get("/api/hijri", params={"start": "2026-01-01", "end": "2026-06-01"}).status_code == 422
    assert local.get("/api/hijri", params={"start": "soon"}).status_code == 422


# ---------------------------------------------------------------- Google Calendar


def test_calendar_sign_in_privacy_and_events(local, remote, env):
    import urllib.parse as up
    from fake_google import FakeGoogle
    svc = env[1]
    fake = FakeGoogle()
    svc.gcal.http = fake
    now = datetime(2026, 11, 8, 10, 0, tzinfo=TZ)  # the app's clock in these tests
    fake.add("user@example.com", "Dentist Dr. Huber", "2026-11-08T11:00:00+01:00", "2026-11-08T12:00:00+01:00",
             location="Hütteldorfer Str.")

    # everything under /api/calendar needs the PIN from other devices (except Google's redirect target)
    for method, path in (("GET", "/api/calendar/status"), ("POST", "/api/calendar/login"),
                         ("GET", "/api/calendar/events?start=2026-11-08&end=2026-11-09"), ("POST", "/api/calendar/logout")):
        assert remote.request(method, path).status_code == 401, path
    assert local.get("/api/calendar/status").json()["client_configured"] is False
    assert local.post("/api/calendar/login").status_code == 422  # no client yet
    assert local.post("/api/calendar/client", json={"web": {"client_id": "x.apps.googleusercontent.com",
                                                            "client_secret": "y"}}).status_code == 422
    st = local.post("/api/calendar/client", json={"installed": {"client_id": "1-a.apps.googleusercontent.com",
                                                                "client_secret": "s"}}).json()
    assert st["client_configured"] and not st["connected"]

    # sign in on the touch screen: Google redirects to 127.0.0.1 -> the callback finishes it
    r = local.post("/api/calendar/login").json()
    assert r["redirect_uri"].startswith("http://127.0.0.1:") and r["redirect_uri"].endswith("/api/calendar/oauth/callback")
    q = up.parse_qs(up.urlparse(r["url"]).query)
    fake.challenge = q["code_challenge"][0]
    page = local.get("/api/calendar/oauth/callback", params={"code": "good-code", "state": q["state"][0]})
    assert page.status_code == 200 and "Signed in to Google Calendar as user@example.com" in page.text
    assert local.get("/api/calendar/oauth/callback", params={"code": "x", "state": "forged"}).status_code == 400
    svc.gcal.sync([], now)

    # privacy: the touch screen sees the event, another device without the PIN only "Busy"
    mine = local.get("/api/state").json()["calendar"]["next"]
    theirs = remote.get("/api/state").json()["calendar"]["next"]
    assert mine["title"] == "Dentist Dr. Huber" and mine["when"] == "Today · 11:00"
    assert theirs["title"] == "Busy" and theirs["location"] == "" and theirs["when"] == "Today · 11:00"
    assert mine["title"] and local.get("/api/state").json()["calendar"]["show_next"] is True
    s = svc.settings
    s.calendar.show_next = False  # switched off: no next event, and the home screen hides the bar
    svc.apply_settings(s)
    off = svc.snapshot(now)["calendar"]
    assert off["show_next"] is False and off["next"] is None
    s.calendar.show_next = True
    svc.apply_settings(s)
    with remote.websocket_connect("/ws") as ws:
        assert ws.receive_json()["calendar"]["next"]["title"] == "Busy"
    with local.websocket_connect("/ws") as ws:
        assert ws.receive_json()["calendar"]["next"]["title"] == "Dentist Dr. Huber"

    # events for the calendar view, and creating one
    evs = local.get("/api/calendar/events", params={"start": "2026-11-08T00:00:00+01:00",
                                                     "end": "2026-11-15T00:00:00+01:00"}).json()
    assert [e["title"] for e in evs["events"]] == ["Dentist Dr. Huber"] and evs["offline"] is False
    made = local.post("/api/calendar/events", json={"title": "Iftar", "start": "2026-11-09T16:30", "end": "2026-11-09T17:30"})
    assert made.status_code == 200 and made.json()["calendar_key"] == "user@example.com|user@example.com"  # default: primary
    assert local.post("/api/calendar/events", json={"title": "", "start": "2026-11-09T16:30"}).status_code == 422
    assert local.get("/api/calendar/events", params={"start": "2026-01-01", "end": "2026-12-31"}).status_code == 422
    ev_id = made.json()["id"]
    key = up.quote("user@example.com|user@example.com", safe="")
    assert local.delete(f"/api/calendar/events/{key}/{ev_id}").status_code == 200

    # sign out
    assert local.delete("/api/calendar/client").status_code == 409  # signed in: sign out first
    st = local.post("/api/calendar/logout").json()
    assert not st["connected"] and fake.revoked and local.get("/api/state").json()["calendar"]["next"] is None
    assert local.delete("/api/calendar/client").json()["client_configured"] is False


# ---------------------------------------------------------------- restart / shut down


def test_restart_and_shut_down(env, local, remote, monkeypatch):
    from azaan import power as power_mod
    import os
    calls, later, main_pid = [], [], ["0"]
    answers = {"CanReboot": '"yes"', "CanPowerOff": '"challenge"'}

    def run(args, timeout=0):
        calls.append(args)
        if args[0] == "busctl":
            return 0, f"s {answers[args[-1]]}"
        if args[:3] == ["sudo", "-n", "-l"]:
            return (0, "") if args[-1] == "poweroff" else (1, "")
        if args[:3] == ["systemctl", "--user", "show"]:
            return 0, main_pid[0]
        return 0, ""

    monkeypatch.setattr(power_mod.shutil, "which", lambda name: "/usr/bin/busctl")
    env[1].power = power_mod.Power(run=run, delay=0, later=lambda s, fn: later.append(fn))
    assert remote.post("/api/system/reboot").status_code == 401  # PIN on other devices
    assert local.post("/api/system/reboot").json() == {"ok": True, "action": "reboot"}
    later.pop()()
    assert calls[-1] == ["systemctl", "reboot"]  # logind allows it: no sudo
    local.post("/api/system/poweroff")
    later.pop()()
    assert calls[-1] == ["sudo", "-n", "/usr/bin/systemctl", "poweroff"]  # only via the sudoers rule
    answers["CanReboot"] = '"challenge"'
    r = local.post("/api/system/reboot")
    assert r.status_code == 409 and "run the installer again" in r.json()["detail"] and not later
    assert local.post("/api/system/restart-app").status_code == 409  # not the azaan service's process
    main_pid[0] = str(os.getpid())
    assert local.post("/api/system/restart-app").status_code == 200
    later.pop()()
    assert calls[-1] == ["systemctl", "--user", "restart", "azaan"]
    assert local.post("/api/system/explode").status_code == 404
