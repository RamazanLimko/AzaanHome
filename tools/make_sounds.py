#!/usr/bin/env python3
"""Compose and render AzaanHome's default sounds (original works, CC0 – free for any use).

    python3 tools/make_sounds.py            # writes defaults/sounds/*.ogg (needs oggenc: sudo apt install vorbis-tools)

- alarm.ogg     "Morning Light": a warm marimba melody over soft chords in D major, gently rising (loops)
- timer.ogg     "Bright Bells": a bright bell arpeggio in G major (loops)
- reminder.ogg  "Chime": three soft bell notes, for the reminder before an azaan

Pure Python additive synthesis (no samples): mallet and bell tones from inharmonic partials with exponential
decay, a soft pad, and a small Schroeder reverb.
"""

from __future__ import annotations

import math
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from array import array
from pathlib import Path

RATE = 44100
OUT = Path(__file__).resolve().parent.parent / "defaults" / "sounds"


def freq(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


# ---------------------------------------------------------------------- instruments

def mallet(buf: array, start: float, midi: float, vel: float, length: float = 1.6) -> None:
    """Marimba-like: strong fundamental, quickly fading overtones (ratios of a struck bar)."""
    f = freq(midi)
    parts = ((1.0, 1.0, 2.2), (3.93, 0.35, 9.0), (9.2, 0.12, 18.0), (2.0, 0.08, 4.0))
    _strike(buf, start, f, vel, length, parts, attack=0.003)


def bell(buf: array, start: float, midi: float, vel: float, length: float = 3.2) -> None:
    """Soft bell/celesta: harmonic-ish partials with slow decay and a little shimmer."""
    f = freq(midi)
    parts = ((1.0, 1.0, 1.1), (2.0, 0.45, 1.8), (3.01, 0.22, 2.6), (4.18, 0.12, 3.6), (5.43, 0.06, 5.0),
             (0.5, 0.10, 1.3))
    _strike(buf, start, f, vel, length, parts, attack=0.002)


def pad(buf: array, start: float, midi: float, vel: float, length: float) -> None:
    """Warm sustained tone (sine + soft octave) with slow attack and release."""
    f = freq(midi)
    n0, n = int(start * RATE), int(length * RATE)
    att, rel = int(0.35 * RATE), int(0.6 * RATE)
    w1, w2 = 2 * math.pi * f / RATE, 2 * math.pi * 2 * f / RATE
    for i in range(n):
        env = min(1.0, i / att) * (min(1.0, (n - i) / rel) if i > n - rel else 1.0)
        k = n0 + i
        if k >= len(buf):
            break
        buf[k] += vel * env * (0.8 * math.sin(w1 * i) + 0.15 * math.sin(w2 * i + 0.3))


def _strike(buf, start, f, vel, length, parts, attack):
    n0, n = int(start * RATE), int(length * RATE)
    att = max(1, int(attack * RATE))
    for ratio, amp, decay in parts:
        if f * ratio > RATE / 2.2:
            continue
        w = 2 * math.pi * f * ratio / RATE
        d = math.exp(-decay / RATE)
        e = vel * amp
        for i in range(n):
            k = n0 + i
            if k >= len(buf):
                break
            a = e * (i / att if i < att else 1.0)
            buf[k] += a * math.sin(w * i)
            e *= d
            if e < 1e-5:
                break


# ---------------------------------------------------------------------- mixing

def reverb(dry: array, mix: float = 0.22) -> array:
    """Small room: four parallel comb filters and two all-pass filters (Schroeder)."""
    n = len(dry)
    wet = array("f", bytes(4 * n))
    for delay, fb in ((1557, 0.80), (1617, 0.79), (1491, 0.81), (1422, 0.78)):
        line = array("f", bytes(4 * delay))
        j = 0
        for i in range(n):
            y = line[j]
            line[j] = dry[i] + y * fb
            wet[i] += y * 0.25
            j = j + 1 if j + 1 < delay else 0
    for delay, g in ((225, 0.5), (556, 0.5)):
        line = array("f", bytes(4 * delay))
        j = 0
        for i in range(n):
            x = wet[i]
            y = line[j]
            line[j] = x + y * g
            wet[i] = y - g * x
            j = j + 1 if j + 1 < delay else 0
    return array("f", (dry[i] * (1 - mix) + wet[i] * mix for i in range(n)))


def finish(buf: array, peak: float = 0.89, fade: float = 0.04) -> array:
    """Soft limiter, normalise, tiny fades so the loop does not click."""
    m = max(abs(x) for x in buf) or 1.0
    out = array("f", (math.tanh(1.3 * x / m) for x in buf))
    m = max(abs(x) for x in out) or 1.0
    f = int(fade * RATE)
    for i in range(len(out)):
        g = peak / m
        if i < f:
            g *= i / f
        elif i > len(out) - f:
            g *= (len(out) - i) / f
        out[i] *= g
    return out


def write(buf: array, name: str) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "sound.wav"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, x)) * 32767)) for x in buf))
        target = OUT / name
        subprocess.run(["oggenc", "-Q", "-q", "4", "-o", str(target), str(wav)], check=True)
    print(f"{target} ({target.stat().st_size // 1024} KB, {len(buf) / RATE:.1f} s)")
    return target


# ---------------------------------------------------------------------- compositions

D4, E4, Fs4, G4, A4, B4 = 62, 64, 66, 67, 69, 71
D5, E5, Fs5, G5, A5, B5, D6 = 74, 76, 78, 79, 81, 83, 86


def morning_light() -> array:
    """D major, 96 bpm, 8 bars: melody on marimba, chords on a pad, bass mallet, bell accents."""
    beat = 60 / 96
    bars = 8
    buf = array("f", bytes(4 * int((bars * 4 * beat + 2.5) * RATE)))
    chords = [(50, (62, 66, 69)), (47, (62, 66, 71)), (43, (62, 67, 71)), (45, (61, 64, 69))] * 2  # D Bm G A
    for bar, (bass, notes) in enumerate(chords):
        t = bar * 4 * beat
        lift = 0.75 + 0.25 * bar / (bars - 1)  # gently rising
        for m in notes:
            pad(buf, t, m, 0.045 * lift, 4 * beat + 0.4)
        mallet(buf, t, bass, 0.16 * lift, 2.0)
        mallet(buf, t + 2 * beat, bass + 7, 0.10 * lift, 1.5)
    melody = [  # (beat, midi, length in beats)
        (0, Fs5, 1), (1, A5, 1), (2, D6, 1.5), (3.5, A5, 0.5),
        (4, B5, 1), (5, A5, 0.5), (5.5, Fs5, 0.5), (6, E5, 2),
        (8, G5, 1), (9, B5, 1), (10, D6, 1), (11, B5, 1),
        (12, A5, 1), (13, Fs5, 1), (14, E5, 1), (15, A4, 1),
        (16, Fs5, 1), (17, A5, 1), (18, D6, 1.5), (19.5, E5 + 12, 0.5),
        (20, D6, 1), (21, B5, 0.5), (21.5, A5, 0.5), (22, B5, 2),
        (24, G5, 0.5), (24.5, A5, 0.5), (25, B5, 1), (26, D6, 1), (27, E5 + 12, 1),
        (28, Fs5 + 12, 1.5), (29.5, E5 + 12, 0.5), (30, D6, 2),
    ]
    for b, m, length in melody:
        lift = 0.8 + 0.2 * b / 32
        mallet(buf, b * beat, m, 0.42 * lift, max(1.2, length * beat + 0.6))
    for b, m in ((0, D6 + 12), (16, D6 + 12), (30, A5 + 12)):
        bell(buf, b * beat, m, 0.07, 3.0)
    return finish(reverb(buf, 0.25))


def bright_bells() -> array:
    """G major arpeggios on bells, 112 bpm, 4 bars – sparkling but soft."""
    beat = 60 / 112
    buf = array("f", bytes(4 * int((16 * beat + 3.0) * RATE)))
    G4_, B4_, D5_, G5_, C5, E5_, A4_, Fs5_ = 67, 71, 74, 79, 72, 76, 69, 78
    bars = [(55, (G4_, B4_, D5_, G5_)), (52, (C5, E5_, G5_, 84)), (57, (A4_, C5, E5_, A4_ + 12)),
            (50, (Fs5_ - 12, A4_, D5_, Fs5_))]  # G C Am D
    for i, (bass, arp) in enumerate(bars):
        t = i * 4 * beat
        pad(buf, t, bass, 0.06, 4 * beat + 0.5)
        pad(buf, t, bass + 12, 0.03, 4 * beat + 0.5)
        for j, m in enumerate(arp + arp[::-1]):
            bell(buf, t + j * beat / 2, m, 0.20 if j % 4 == 0 else 0.13, 2.4)
    bell(buf, 15 * beat, 91, 0.08, 3.0)
    return finish(reverb(buf, 0.28))


def chime() -> array:
    """Three rising soft bell notes (E5, G5, B5) for the reminder before the azaan."""
    buf = array("f", bytes(4 * int(3.6 * RATE)))
    for i, m in enumerate((76, 79, 83)):
        bell(buf, 0.05 + i * 0.42, m, 0.30, 3.0)
    return finish(reverb(buf, 0.3), peak=0.7)


def main() -> int:
    if not shutil.which("oggenc"):
        print("oggenc is missing: sudo apt install vorbis-tools", file=sys.stderr)
        return 1
    write(morning_light(), "alarm.ogg")
    write(bright_bells(), "timer.ogg")
    write(chime(), "reminder.ogg")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
