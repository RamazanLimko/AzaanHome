import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from azaan.audio import AudioManager
from azaan.server import create_app
from azaan.service import AzaanService, Paths
from fakes import FakeBackend

TZ = ZoneInfo("Europe/Vienna")
SAMPLE = Path(__file__).resolve().parent.parent / "defaults" / "prayer_times_sample.csv"


@pytest.fixture
def client(tmp_path):
    (tmp_path / "data" / "audio").mkdir(parents=True)
    shutil.copy(SAMPLE, tmp_path / "data" / "prayer_times.csv")
    for n in ("fajr", "dhuhr", "asr", "maghrib", "isha"):
        (tmp_path / "data" / "audio" / f"{n}.mp3").write_bytes(b"x")
    svc = AzaanService(Paths(tmp_path), AudioManager(FakeBackend()), TZ)
    clock = {"now": datetime(2026, 11, 8, 11, 37, 59, tzinfo=TZ)}
    app = create_app(svc, None, run_loop=False, now=lambda: clock["now"])
    with TestClient(app) as c:
        c.svc, c.clock = svc, clock
        yield c


def test_index_and_static(client):
    r = client.get("/")
    assert r.status_code == 200 and "AzaanHome" in r.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/app.css").status_code == 200


def test_state(client):
    s = client.get("/api/state").json()
    assert s["next"]["key"] == "dhuhr" and s["next"]["seconds"] == 1
    assert s["clock"] == {"hm": "11:37", "s": "59", "ampm": ""}
    assert s["hijri_parts"] == {"day": 28, "month": "Jumada al-Ula", "year": 1448}
    assert len(s["entries"]) == 6


def test_tick_plays_azaan_and_stop(client):
    hub = client.app.state.hub
    hub.step()
    client.clock["now"] = datetime(2026, 11, 8, 11, 38, 0, tzinfo=TZ)
    state = hub.step()
    assert state["playing"] == {"kind": "azaan", "label": "Dhuhr"}
    state = client.post("/api/audio/stop").json()
    assert state["playing"] is None


def test_websocket_sends_snapshot(client):
    with client.websocket_connect("/ws") as ws:
        data = ws.receive_json()
        assert data["next"]["key"] == "dhuhr"
        assert "banners" in data
