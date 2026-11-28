import json
from datetime import time

import pytest

from azaan.day_times import CUSTOM_FAJR, ENTRY_ORDER, JUMUAH, CustomFajrMode
from azaan.hijri import HijriMethod
from azaan.settings import AppSettings, SettingsError, SettingsStore, settings_from_dict, to_dict


def test_defaults():
    s = AppSettings()
    assert list(s.prayers) == list(ENTRY_ORDER)
    assert s.prayers[CUSTOM_FAJR].audio_file == "fajr"
    assert not s.prayers[CUSTOM_FAJR].visible and not s.prayers[CUSTOM_FAJR].azaan_enabled
    assert not s.prayers[JUMUAH].visible
    assert not s.prayers["sunrise"].azaan_enabled and s.prayers["sunrise"].visible
    assert all(s.prayers[k].azaan_enabled for k in ("fajr", "dhuhr", "asr", "maghrib", "isha"))
    assert s.times.forbidden.after_sunrise_minutes == 15
    assert s.validate() == []


def test_roundtrip_through_json():
    s = AppSettings()
    s.prayers["fajr"].label = "الفجر"
    s.prayers["fajr"].volume = 35
    s.times.custom_fajr.mode = CustomFajrMode.BEFORE_SUNRISE
    s.times.jumuah.fixed_time = time(13, 30)
    s.times.forbidden.before_dhuhr_minutes = None
    s.hijri.method = HijriMethod.TABULAR_CIVIL
    data = json.loads(json.dumps(to_dict(s)))
    again, warnings = settings_from_dict(data)
    assert warnings == []
    assert again == s


def test_partial_and_invalid_values_fall_back_to_defaults():
    data = {"prayers": {"fajr": {"volume": "loud", "label": "Subh"}, "unknown": {}},
            "times": {"dst_enabled": True, "custom_fajr": {"mode": "sideways"}},
            "hijri": {"month_names": ["a"]}, "extra_key": 1}
    s, warnings = settings_from_dict(data)
    assert s.prayers["fajr"].label == "Subh" and s.prayers["fajr"].volume == 80
    assert set(s.prayers) == set(ENTRY_ORDER)
    assert s.times.dst_enabled is True
    assert s.times.custom_fajr.mode is CustomFajrMode.AFTER_FAJR
    assert len(s.hijri.month_names) == 12
    assert any("prayers.fajr.volume" in w for w in warnings)
    assert any("times.custom_fajr.mode" in w for w in warnings)


def test_validation_messages():
    s = AppSettings()
    s.prayers["isha"].volume = 120
    s.prayers["asr"].label = " "
    s.hijri.adjust_days = 5
    errs = s.validate()
    assert "isha: volume must be between 0 and 100" in errs
    assert "asr: label must not be empty" in errs
    assert "Hijri adjustment must be between -3 and 3" in errs


def test_times_settings_derivation():
    s = AppSettings()
    assert not s.times_settings().custom_fajr.enabled
    s.prayers[CUSTOM_FAJR].azaan_enabled = True  # played but hidden still needs the time
    s.prayers[JUMUAH].visible = True
    ts = s.times_settings()
    assert ts.custom_fajr.enabled and ts.jumuah.enabled


def test_store_creates_saves_and_backs_up(tmp_path):
    store = SettingsStore(tmp_path)
    s = store.load()
    assert (tmp_path / "settings.json").exists() and store.backups() == []
    s.prayers["fajr"].volume = 10
    store.save(s)
    s.prayers["fajr"].volume = 20
    store.save(s)
    assert len(store.backups()) == 2
    assert store.load().prayers["fajr"].volume == 20
    assert not list(tmp_path.glob(".settings-*.tmp"))


def test_store_rejects_invalid(tmp_path):
    store = SettingsStore(tmp_path)
    s = store.load()
    s.audio.master_volume = 101
    with pytest.raises(SettingsError):
        store.save(s)
    assert store.load().audio.master_volume == 100


def test_store_keeps_only_20_backups(tmp_path):
    store = SettingsStore(tmp_path)
    s = store.load()
    for i in range(25):
        s.prayers["fajr"].volume = i
        store.save(s)
    assert len(store.backups()) == 20


def test_store_restores_backup_when_corrupt(tmp_path):
    store = SettingsStore(tmp_path)
    s = store.load()
    s.prayers["fajr"].volume = 42
    store.save(s)
    store.save(s)  # backup now holds volume 42
    (tmp_path / "settings.json").write_text("{ broken")
    restored = store.load()
    assert restored.prayers["fajr"].volume == 42
    assert "restored backup" in store.warnings[0]


def test_store_corrupt_without_backup(tmp_path):
    (tmp_path / "settings.json").write_text("[]")
    store = SettingsStore(tmp_path)
    assert store.load() == AppSettings()
    assert "defaults used" in store.warnings[0]
