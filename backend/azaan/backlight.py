"""Screen backlight for night mode, through ``/sys/class/backlight/*/brightness``.

Works with displays that expose a backlight device (e.g. the official Raspberry Pi touch display); the udev
rule in ``deploy/udev/`` makes it writable for the desktop user. Other screens (most HDMI panels) have no
backlight control - then ``available`` is False and the page dims itself with a dark overlay instead.
"""

from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger("azaan.backlight")


class Backlight:
    def __init__(self, base: str | Path = "/sys/class/backlight"):
        self.device: Path | None = None
        self.max = 0
        self._last: int | None = None
        try:
            for dev in sorted(Path(base).iterdir()):
                bright, mx = dev / "brightness", dev / "max_brightness"
                if bright.exists() and mx.exists():
                    self.device, self.max = dev, int(mx.read_text().strip() or 0)
                    break
        except (OSError, ValueError):
            self.device = None

    @property
    def available(self) -> bool:
        if self.device is None or self.max <= 0:
            return False
        try:
            with open(self.device / "brightness", "a"):
                return True
        except OSError:
            return False

    def set_percent(self, percent: int) -> bool:
        """Set brightness (0-100 %). Only writes when the value changes. Returns True on success."""
        if self.device is None or self.max <= 0:
            return False
        value = max(1, round(self.max * max(0, min(100, percent)) / 100))  # never fully black
        if value == self._last:
            return True
        try:
            (self.device / "brightness").write_text(str(value))
        except OSError as exc:
            log.warning("cannot set backlight: %s", exc)
            return False
        self._last = value
        return True
