"""Audio playback with priorities, played by the backend through ``mpv``.

One sound plays at a time. Priorities: test > azaan > alarm > reminder.
- A higher-priority sound interrupts a lower one. An interrupted alarm is *held* and resumes
  (from the start) when the higher sound ends, so "azaan has priority, alarm continues afterwards".
- A lower- or equal-priority request while something plays: alarms are held, reminders are dropped.
- A test (Test button) always plays and replaces whatever is playing.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

AUDIO_EXTENSIONS = (".mp3", ".ogg", ".wav", ".flac", ".m4a", ".opus")

PRIORITY = {"reminder": 1, "alarm": 2, "azaan": 3, "test": 4}

_DEVICE_RE = re.compile(r"^\s*'([^']+)'\s+\((.*)\)\s*$")


class AudioError(RuntimeError):
    pass


@dataclass(frozen=True)
class AudioDevice:
    id: str
    description: str


@dataclass
class Sound:
    kind: str  # "azaan", "alarm", "reminder", "test"
    file: Path
    volume: int  # 0-100, before master volume
    label: str = ""
    ref: str = ""  # caller's id, e.g. prayer key or alarm id
    loop: bool = False  # repeat until stopped (alarms)
    fade_in: int = 0  # seconds of gradual volume increase


class Backend(Protocol):
    def start(self, file: Path, device: str, volume: int, *, loop: bool = False, fade_in: int = 0) -> object: ...
    def is_playing(self, handle: object) -> bool: ...
    def stop(self, handle: object) -> None: ...
    def list_devices(self) -> list[AudioDevice]: ...


class MpvBackend:
    def __init__(self, binary: str = "mpv"):
        self.binary = binary

    def available(self) -> bool:
        return shutil.which(self.binary) is not None

    def start(self, file: Path, device: str, volume: int, *, loop: bool = False,
              fade_in: int = 0) -> subprocess.Popen:
        cmd = [self.binary, "--no-video", "--no-terminal", "--really-quiet",
               f"--volume={volume}", f"--audio-device={device or 'auto'}"]
        if loop:
            cmd.append("--loop-file=inf")
        if fade_in > 0:
            cmd.append(f"--af=lavfi=[afade=t=in:d={int(fade_in)}]")
        cmd.append(str(file))
        try:
            return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
        except OSError as exc:
            raise AudioError(f"cannot start {self.binary}: {exc}") from exc

    def is_playing(self, handle: subprocess.Popen) -> bool:
        return handle.poll() is None

    def stop(self, handle: subprocess.Popen) -> None:
        if handle.poll() is None:
            handle.terminate()
            try:
                handle.wait(timeout=2)
            except subprocess.TimeoutExpired:
                handle.kill()

    def list_devices(self) -> list[AudioDevice]:
        try:
            out = subprocess.run([self.binary, "--audio-device=help"], capture_output=True, text=True,
                                 timeout=10, check=False).stdout
        except (OSError, subprocess.SubprocessError):
            return [AudioDevice("auto", "System default")]
        return parse_device_list(out) or [AudioDevice("auto", "System default")]


def parse_device_list(output: str) -> list[AudioDevice]:
    """Parse ``mpv --audio-device=help`` output."""
    devices = []
    for line in output.splitlines():
        if m := _DEVICE_RE.match(line):
            devices.append(AudioDevice(m.group(1), m.group(2)))
    return devices


def resolve_audio_file(directory: Path, name: str) -> Path | None:
    """Find ``name`` in ``directory``: exact file name, or a stem with any supported extension."""
    if not name:
        return None
    exact = directory / name
    if exact.suffix.lower() in AUDIO_EXTENSIONS and exact.is_file():
        return exact
    for ext in AUDIO_EXTENSIONS:
        candidate = directory / f"{name}{ext}"
        if candidate.is_file():
            return candidate
    return None


@dataclass
class _Playing:
    sound: Sound
    handle: object


@dataclass
class AudioManager:
    backend: Backend
    device: str = "auto"
    master_volume: int = 100
    current: _Playing | None = None
    held: list[Sound] = field(default_factory=list)

    def effective_volume(self, volume: int) -> int:
        return max(0, min(100, round(volume * self.master_volume / 100)))

    def play(self, sound: Sound) -> str:
        """Request a sound. Returns "playing", "held" or "dropped"."""
        if not sound.file or not Path(sound.file).is_file():
            raise AudioError(f"audio file not found: {sound.file}")
        self.poll()
        if self.current is not None:
            cur = self.current.sound
            if sound.kind != "test" and PRIORITY[sound.kind] <= PRIORITY[cur.kind]:
                if sound.kind == "alarm":
                    self.held.append(sound)
                    return "held"
                return "dropped"
            self.backend.stop(self.current.handle)
            if cur.kind == "alarm":
                self.held.insert(0, cur)
            self.current = None
        self._start(sound)
        return "playing"

    def _start(self, sound: Sound) -> None:
        handle = self.backend.start(Path(sound.file), self.device, self.effective_volume(sound.volume),
                                    loop=sound.loop, fade_in=sound.fade_in)
        self.current = _Playing(sound, handle)

    def poll(self) -> None:
        """Call regularly: clears finished sounds and resumes held alarms."""
        if self.current is not None and not self.backend.is_playing(self.current.handle):
            self.current = None
        if self.current is None and self.held:
            self._start(self.held.pop(0))

    def stop(self) -> Sound | None:
        """Stop what is playing now (the Stop button). A held alarm then resumes."""
        stopped = None
        if self.current is not None:
            self.backend.stop(self.current.handle)
            stopped, self.current = self.current.sound, None
        self.poll()
        return stopped

    def stop_ref(self, kind: str, ref: str) -> None:
        """Stop/remove one specific sound, e.g. a dismissed alarm (playing or held)."""
        self.held = [s for s in self.held if not (s.kind == kind and s.ref == ref)]
        if self.current is not None and self.current.sound.kind == kind and self.current.sound.ref == ref:
            self.backend.stop(self.current.handle)
            self.current = None
            self.poll()

    def stop_all(self) -> None:
        self.held.clear()
        if self.current is not None:
            self.backend.stop(self.current.handle)
            self.current = None

    @property
    def playing(self) -> Sound | None:
        return self.current.sound if self.current else None
