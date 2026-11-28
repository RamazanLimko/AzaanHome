"""What a fresh install starts with: built-in settings, optional files in defaults/, the sample timetable."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from datetime import datetime
from zoneinfo import ZoneInfo

from azaan.audio import AudioManager
from azaan.service import DEFAULT_FILES, AzaanService, Paths, seed_defaults
from azaan.settings import settings_from_dict
from fakes import FakeBackend

REPO = Path(__file__).resolve().parent.parent
TZ = ZoneInfo("Europe/Vienna")
SAMPLE = REPO / "defaults" / "prayer_times_sample.csv"


def _root(tmp_path, *, defaults: dict | None = None):
    (tmp_path / "data" / "audio").mkdir(parents=True)
    (tmp_path / "data" / "sounds").mkdir(parents=True)
    shutil.copy(SAMPLE, tmp_path / "data" / "prayer_times.csv")
    if defaults is not None:
        (tmp_path / "defaults").mkdir()
        for name, data in defaults.items():
            (tmp_path / "defaults" / name).write_text(json.dumps(data), encoding="utf-8")
    return tmp_path


def test_fresh_install_starts_with_the_defaults(tmp_path):
    root = _root(tmp_path, defaults={"settings.json": {"prayers": {"fajr": {"label": "Sabah"}}},
                                     "audio_names.json": {"audio": {"x.mp3": "Nice name"}}})
    svc = AzaanService(Paths(root, program=root), AudioManager(FakeBackend()), TZ)
    assert svc.settings.prayers["fajr"].label == "Sabah"
    assert svc.audio_names.label("audio", "x.mp3") == "Nice name"
    assert (root / "config" / "settings.json").exists() and (root / "config" / "audio_names.json").exists()
    assert not (root / "config" / "alarms.json").exists()  # no default given: nothing invented


def test_existing_config_is_never_overwritten(tmp_path):
    root = _root(tmp_path, defaults={"settings.json": {"prayers": {"fajr": {"label": "From defaults"}}}})
    (root / "config").mkdir()
    (root / "config" / "settings.json").write_text(json.dumps({"prayers": {"fajr": {"label": "Mine"}}}))
    assert seed_defaults(Paths(root, program=root)) == []
    assert AzaanService(Paths(root, program=root), AudioManager(FakeBackend()), TZ).settings.prayers["fajr"].label == "Mine"


def test_no_defaults_folder_changes_nothing(tmp_path):
    root = _root(tmp_path)
    assert seed_defaults(Paths(root, program=root)) == []
    assert not (root / "config").exists() or not any((root / "config").iterdir())


# ---------------------------------------------------------------- what ships with the program


def test_program_ships_only_the_sample_timetable():
    """No personal settings in the repository: built-in defaults, the sample timetable, the default azaan
    recordings and AzaanHome's own sounds (made by tools/make_sounds.py)."""
    if not (REPO / ".git").exists():
        pytest.skip("only in a git checkout")
    tracked = subprocess.run(["git", "ls-files", "defaults", "data"], cwd=REPO, capture_output=True, text=True,
                             check=True).stdout.split()
    assert sorted(tracked) == ["data/audio/README.md", "data/sounds/README.md",
                               "defaults/audio/asr.mp3", "defaults/audio/dhuhr.mp3", "defaults/audio/fajr.mp3",
                               "defaults/audio/isha.mp3", "defaults/audio/maghrib.mp3", "defaults/audio/names.json",
                               "defaults/prayer_times_sample.csv",
                               "defaults/sounds/alarm.ogg", "defaults/sounds/names.json", "defaults/sounds/reminder.ogg",
                               "defaults/sounds/timer.ogg"]
    settings, warnings = settings_from_dict({})
    assert warnings == [] and settings.validate() == []


def test_fresh_install_shows_the_sample_with_a_warning(tmp_path):
    """Nothing uploaded yet: the sample timetable is shown (with a warning) and one hint about the audio."""
    root = tmp_path / "data-home"
    root.mkdir()
    svc = AzaanService(Paths(root), AudioManager(FakeBackend()), TZ)
    now = datetime(2026, 11, 8, 12, 0, tzinfo=TZ)
    snap = svc.snapshot(now)
    assert [e["time"] for e in snap["entries"] if e["key"] == "fajr"] == ["05:03"]
    codes = [b["code"] for b in snap["banners"]]
    assert codes.count("sample_csv") == 1 and codes.count("no_audio") == 1
    assert "audio" not in codes and "csv" not in codes  # no warning per prayer, no "file not found"
    assert not (root / "data" / "prayer_times.csv").exists()  # the sample is read from the program, not copied
    assert svc.csv_info()["sample"] is True and svc.csv_info()["days"] == 365
    # the user's own timetable and one recording: both hints disappear
    (root / "data" / "audio").mkdir(parents=True)
    shutil.copy(SAMPLE, root / "data" / "prayer_times.csv")
    (root / "data" / "audio" / "fajr.mp3").write_bytes(b"x")
    svc.reload()
    codes = [b["code"] for b in svc.snapshot(now)["banners"]]
    assert "sample_csv" not in codes and "no_audio" not in codes
    assert svc.csv_info()["sample"] is False
    assert "audio" in codes  # now the missing files of the other prayers are worth a warning
