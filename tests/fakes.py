from pathlib import Path

from azaan.audio import AudioDevice


class FakeBackend:
    """Records started sounds; a sound plays until finish() or stop()."""

    def __init__(self):
        self.started = []  # (file name, device, volume)
        self.options = []  # {"loop", "fade_in"} per start
        self.active = set()
        self._n = 0

    def start(self, file: Path, device: str, volume: int, *, loop: bool = False, fade_in: int = 0):
        self._n += 1
        self.started.append((Path(file).name, device, volume))
        self.options.append({"loop": loop, "fade_in": fade_in})
        self.active.add(self._n)
        return self._n

    def is_playing(self, handle):
        return handle in self.active

    def stop(self, handle):
        self.active.discard(handle)

    def finish_all(self):
        self.active.clear()

    def list_devices(self):
        return [AudioDevice("auto", "System default")]
