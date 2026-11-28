import pytest

from azaan.audio import AudioError, AudioManager, Sound, parse_device_list, resolve_audio_file
from fakes import FakeBackend


@pytest.fixture
def files(tmp_path):
    for name in ("azaan.mp3", "alarm.mp3", "chime.ogg", "test.wav"):
        (tmp_path / name).write_bytes(b"x")
    return tmp_path


def snd(files, kind, name, ref="", volume=80):
    return Sound(kind, files / name, volume, label=name, ref=ref)


def test_volume_uses_master(files):
    be = FakeBackend()
    am = AudioManager(be, device="pulse/usb", master_volume=50)
    am.play(snd(files, "azaan", "azaan.mp3", volume=80))
    assert be.started == [("azaan.mp3", "pulse/usb", 40)]


def test_missing_file(files):
    with pytest.raises(AudioError):
        AudioManager(FakeBackend()).play(Sound("azaan", files / "nope.mp3", 50))


def test_azaan_interrupts_alarm_and_alarm_resumes(files):
    be = FakeBackend()
    am = AudioManager(be)
    assert am.play(snd(files, "alarm", "alarm.mp3", "a1")) == "playing"
    assert am.play(snd(files, "azaan", "azaan.mp3")) == "playing"
    assert am.playing.kind == "azaan"
    assert [s.ref for s in am.held] == ["a1"]
    be.finish_all()
    am.poll()
    assert am.playing.kind == "alarm"
    assert [s[0] for s in be.started] == ["alarm.mp3", "azaan.mp3", "alarm.mp3"]


def test_alarm_during_azaan_is_held(files):
    am = AudioManager(FakeBackend())
    am.play(snd(files, "azaan", "azaan.mp3"))
    assert am.play(snd(files, "alarm", "alarm.mp3", "a1")) == "held"
    assert am.playing.kind == "azaan"


def test_reminder_during_azaan_is_dropped(files):
    am = AudioManager(FakeBackend())
    am.play(snd(files, "azaan", "azaan.mp3"))
    assert am.play(snd(files, "reminder", "chime.ogg")) == "dropped"
    assert am.held == []


def test_stop_button_resumes_held_alarm(files):
    am = AudioManager(FakeBackend())
    am.play(snd(files, "azaan", "azaan.mp3"))
    am.play(snd(files, "alarm", "alarm.mp3", "a1"))
    stopped = am.stop()
    assert stopped.kind == "azaan" and am.playing.kind == "alarm"


def test_dismissed_alarm_is_removed(files):
    am = AudioManager(FakeBackend())
    am.play(snd(files, "azaan", "azaan.mp3"))
    am.play(snd(files, "alarm", "alarm.mp3", "a1"))
    am.stop_ref("alarm", "a1")
    assert am.held == [] and am.playing.kind == "azaan"


def test_stop_all(files):
    am = AudioManager(FakeBackend())
    am.play(snd(files, "azaan", "azaan.mp3"))
    am.play(snd(files, "alarm", "alarm.mp3", "a1"))
    am.stop_all()
    assert am.playing is None and am.held == []


def test_resolve_audio_file(files):
    assert resolve_audio_file(files, "azaan") == files / "azaan.mp3"
    assert resolve_audio_file(files, "chime.ogg") == files / "chime.ogg"
    assert resolve_audio_file(files, "missing") is None
    assert resolve_audio_file(files, "") is None


def test_parse_device_list():
    out = """List of detected audio devices:
  'auto' (Autoselect device)
  'pulse/alsa_output.usb-Generic_USB_Audio-00.analog-stereo' (USB Audio Analog Stereo)
  'alsa/hdmi:CARD=vc4hdmi0,DEV=0' (vc4-hdmi-0, MAI PCM i2s-hifi-0/HDMI)
"""
    devices = parse_device_list(out)
    assert [d.id for d in devices][:2] == ["auto", "pulse/alsa_output.usb-Generic_USB_Audio-00.analog-stereo"]
    assert devices[1].description == "USB Audio Analog Stereo"
    assert len(devices) == 3
