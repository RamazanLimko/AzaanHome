"""Display names for the audio files in data/audio (azaan) and data/sounds (reminders, alarms, timer).

Each file's *stored file name* is its permanent id: settings and alarms refer to it, and it never changes
after the upload. What the app shows is a separate display name, kept in ``config/audio_names.json``:

    {"audio": {"fajr-3fa2c1.mp3": "Fajr – Makkah"}, "sounds": {}}

Files without an entry (old uploads, files copied in by hand) show their file name, so nothing needs migrating.
Renaming only changes the display name, which is why it can never break a setting or an alarm.
"""

from __future__ import annotations

import json
import re
import secrets
import unicodedata
from pathlib import Path

KINDS = ("audio", "sounds")
MAX_LABEL = 80
_UNSAFE = re.compile(r"[^\w\-. ()]", re.UNICODE)  # same characters safe_audio_name() accepts


class LabelError(ValueError):
    pass


def clean_label(label: str) -> str:
    """A display name as typed: trimmed, inner whitespace collapsed; any language, no control characters."""
    text = " ".join(str(label or "").split())
    if not text:
        raise LabelError("The name must not be empty")
    if len(text) > MAX_LABEL:
        raise LabelError(f"The name can have at most {MAX_LABEL} characters")
    if any(unicodedata.category(c) == "Cc" for c in text):
        raise LabelError("The name contains invalid characters")
    return text


def make_file_id(original: str, folder: Path) -> str:
    """Stored name for a new upload: the original name made safe for the disk, unique in ``folder``.

    Keeps the original name when it is free (so the default prayer files "fajr", "dhuhr" … still match),
    otherwise adds a short random suffix. An existing file is never overwritten.
    """
    p = Path(Path(original or "").name.strip())
    ext = p.suffix.lower()
    stem = re.sub(r"_+", "_", _UNSAFE.sub("_", p.stem)).strip(" ._-")[:60] or "audio"
    candidate = f"{stem}{ext}"
    while (folder / candidate).exists():
        candidate = f"{stem}-{secrets.token_hex(3)}{ext}"
    return candidate


class AudioNames:
    def __init__(self, path: Path):
        self.path = path
        self._data: dict[str, dict[str, str]] = {k: {} for k in KINDS}
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self._data = self._sanitize(raw)

    @staticmethod
    def _sanitize(raw) -> dict[str, dict[str, str]]:
        out: dict[str, dict[str, str]] = {k: {} for k in KINDS}
        if not isinstance(raw, dict):
            return out
        for kind in KINDS:
            entries = raw.get(kind)
            if not isinstance(entries, dict):
                continue
            for file_id, label in entries.items():
                try:
                    out[kind][str(file_id)] = clean_label(label)
                except LabelError:
                    continue
        return out

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    # ------------------------------------------------------------------ queries

    def label(self, kind: str, file_id: str) -> str:
        return self._data[kind].get(file_id, file_id)

    def label_for_ref(self, kind: str, ref: str) -> str:
        """Like ``label`` for a reference that may be a bare stem ("fajr" for "fajr.mp3"), e.g. of a missing file."""
        if ref in self._data[kind]:
            return self._data[kind][ref]
        return next((v for k, v in self._data[kind].items() if Path(k).stem == ref), ref)

    def taken(self, kind: str, file_ids, exclude: str | None = None) -> set[str]:
        """Display names (case-insensitive) used by the given files, except ``exclude``."""
        return {self.label(kind, f).casefold() for f in file_ids if f != exclude}

    def unique(self, kind: str, wanted: str, file_ids) -> str:
        """``wanted``, or ``wanted (2)``, ``wanted (3)`` … if another file already shows that name."""
        used = self.taken(kind, file_ids)
        label, n = wanted, 2
        while label.casefold() in used:
            label = f"{wanted} ({n})"
            n += 1
        return label

    def to_dict(self) -> dict[str, dict[str, str]]:
        return {k: dict(v) for k, v in self._data.items()}

    # ------------------------------------------------------------------ changes

    def set(self, kind: str, file_id: str, label: str) -> None:
        if label == file_id:
            self._data[kind].pop(file_id, None)  # the default needs no entry
        else:
            self._data[kind][file_id] = label
        self._save()

    def remove(self, kind: str, file_id: str) -> None:
        if self._data[kind].pop(file_id, None) is not None:
            self._save()

    def replace(self, raw) -> None:
        """Restore from a backup."""
        self._data = self._sanitize(raw)
        self._save()
