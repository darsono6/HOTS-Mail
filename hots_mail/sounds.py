"""Soft notification sounds.

"drop", "bell", "soft" and "sent" are synthesised once into the settings folder; "calm", "crystal" and "note"
are WAV files shipped in graphic/sounds. Played with QSoundEffect, falling back to winsound.
"""
import math
import os
import struct
import wave

from .constants import SETTINGS_PATH, load_settings
from .resource_utils import resource_path
from . import log as _log

log = _log.get("sounds")

_SYNTH = ("drop", "bell", "soft", "sent")
_SHIPPED = ("calm", "crystal", "note")
TONES = _SYNTH + _SHIPPED
_RATE = 44100
_DIR = SETTINGS_PATH.parent / "sounds"
_VERSION = 1
_effects = {}


def _note(freq, length, gain=0.5, attack=0.006, decay=6.0, partials=((1.0, 1.0), (2.0, 0.25))):
    out = []
    for i in range(int(_RATE * length)):
        t = i / _RATE
        env = min(1.0, t / attack) * math.exp(-decay * t)
        s = sum(a * math.sin(2 * math.pi * freq * m * t) for m, a in partials)
        out.append(gain * env * s)
    return out


def _mix(parts):
    total = max(start + len(samples) for start, samples in parts)
    buf = [0.0] * total
    for start, samples in parts:
        for i, s in enumerate(samples):
            buf[start + i] += s
    return buf


def _after(seconds):
    return int(_RATE * seconds)


def _build(name):
    if name == "drop":
        return _note(1174.7, 0.45, 0.45, decay=9.0)
    if name == "bell":
        bell = ((1.0, 1.0), (2.76, 0.18), (5.4, 0.06))
        return _mix([(0, _note(659.3, 0.9, 0.35, decay=5.0, partials=bell)),
                     (_after(0.13), _note(987.8, 0.9, 0.35, decay=5.0, partials=bell))])
    if name == "soft":
        return _mix([(0, _note(440.0, 0.8, 0.3, attack=0.02, decay=5.0)),
                     (0, _note(659.3, 0.8, 0.22, attack=0.02, decay=5.5))])
    if name == "sent":
        return _mix([(0, _note(783.99, 0.25, 0.28, decay=14.0)),
                     (_after(0.07), _note(1046.5, 0.3, 0.28, decay=12.0))])
    raise ValueError(name)


def _write(path, samples):
    peak = max(1e-9, max(abs(s) for s in samples))
    scale = min(1.0, 0.8 / peak) * 32767
    fade = int(_RATE * 0.01)
    frames = bytearray()
    for i, s in enumerate(samples):
        if i >= len(samples) - fade:
            s *= (len(samples) - i) / fade
        frames += struct.pack("<h", int(s * scale))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(_RATE)
        w.writeframes(bytes(frames))


def _shipped_path(name):
    return resource_path(os.path.join("graphic", "sounds", f"{name}.wav"))


def available_tones():
    return tuple(t for t in TONES if t in _SYNTH or os.path.exists(_shipped_path(t)))


def _path(name):
    if name in _SHIPPED:
        if not os.path.exists(_shipped_path(name)):
            raise FileNotFoundError(_shipped_path(name))
        return _shipped_path(name)
    path = _DIR / f"{name}_v{_VERSION}.wav"
    if not path.exists():
        _DIR.mkdir(parents=True, exist_ok=True)
        _write(path, _build(name))
    return path


def _volume() -> float:
    try:
        return max(0, min(100, int(load_settings().get("sound_volume", 70)))) / 100
    except (TypeError, ValueError):
        return 0.7


def play(name: str, tone: str = "", volume: float = None):
    """name: "new" or "sent" (both use the chosen tone, "sent" falls back to the "sent" tone) or a tone name."""
    if name in ("new", "sent"):
        name = tone if tone in available_tones() else (TONES[0] if name == "new" else "sent")
    if volume is None:
        volume = _volume()
    try:
        path = _path(name)
    except Exception:
        log.exception("Could not prepare the sound")
        return
    try:
        from PySide6.QtCore import QUrl
        from PySide6.QtMultimedia import QSoundEffect
        effect = _effects.get(name)
        if effect is None:
            effect = QSoundEffect()
            effect.setSource(QUrl.fromLocalFile(str(path)))
            _effects[name] = effect
        effect.setVolume(volume)
        effect.play()
        return
    except Exception:
        log.info("QSoundEffect unavailable, falling back to winsound")
    try:
        import winsound
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
    except Exception:
        log.exception("Could not play the sound")
