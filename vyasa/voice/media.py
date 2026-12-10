"""Is music or a video playing, and "ducking": turning it down while Vyasa listens and talks.

After jarvis (MIT, Muhammad / Theycallmeinsane). Vyasa reads each app's live audio level from the Windows
volume mixer (pycaw, already a Vyasa dependency) instead of the media-session API, so no new packages are
needed: an app counts as playing when its meter shows sound. Only apps Vyasa turned down are turned back
up, and an app whose volume you changed yourself in the meantime is left alone.

Everything here is a no-op off Windows or without pycaw, so tests and text mode never touch audio.
"""
from __future__ import annotations

import contextlib
import logging
import os
import threading

log = logging.getLogger("vyasa.media")
PEAK = 0.01                 # meter level that counts as "making sound"


@contextlib.contextmanager
def _com():
    import comtypes
    comtypes.CoInitialize()
    try:
        yield
    finally:
        comtypes.CoUninitialize()


def _sessions() -> list[tuple[int, object, float]]:
    """(pid, ISimpleAudioVolume, current peak) for every other app with an audio session."""
    from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
    out = []
    me = os.getpid()
    for s in AudioUtilities.GetAllSessions():
        if s.Process is None or s.SimpleAudioVolume is None or s.Process.pid == me:
            continue
        try:
            meter = s._ctl.QueryInterface(IAudioMeterInformation)
            peak = float(meter.GetPeakValue())
        except Exception:
            peak = 0.0
        out.append((s.Process.pid, s.SimpleAudioVolume, peak))
    return out


def available() -> bool:
    try:
        import comtypes  # noqa: F401
        import pycaw  # noqa: F401
        return os.name == "nt"
    except Exception:
        return False


def media_playing() -> bool:
    if not available():
        return False
    try:
        with _com():
            return any(peak > PEAK for _, _, peak in _sessions())
    except Exception:
        log.debug("media check failed", exc_info=True)
        return False


class MediaWatch:
    """Checks every few seconds in a background thread, so the wake word loop only reads a bool."""

    def __init__(self, check=media_playing, every_s: float = 2.0) -> None:
        self.check, self.every_s = check, every_s
        self.playing = False
        self._stop = threading.Event()

    def start(self) -> None:
        if not available():
            return
        threading.Thread(target=self._loop, daemon=True, name="vyasa-media").start()

    def _loop(self) -> None:
        while not self._stop.wait(self.every_s):
            self.playing = bool(self.check())

    def stop(self) -> None:
        self._stop.set()


class Ducker:
    """duck() lowers every app that is making sound to `level` of its volume; restore() puts back
    exactly what it changed."""

    def __init__(self, level: float = 0.3) -> None:
        self.level = level
        self._saved: dict[int, tuple[float, float]] = {}    # pid -> (original, what we set)
        self._lock = threading.Lock()
        self.enabled = available() and level < 1

    @property
    def active(self) -> bool:
        return bool(self._saved)

    def duck(self) -> None:
        if not self.enabled:
            return
        try:
            with self._lock, _com():
                if self._saved:
                    return
                for pid, vol, peak in _sessions():
                    if peak <= PEAK:
                        continue
                    original = vol.GetMasterVolume()
                    lowered = original * self.level
                    vol.SetMasterVolume(lowered, None)
                    self._saved[pid] = (original, lowered)
        except Exception:
            log.debug("ducking failed", exc_info=True)

    def restore(self) -> None:
        if not self.enabled:
            return
        try:
            with self._lock, _com():
                for pid, vol, _ in _sessions():
                    if pid in self._saved:
                        original, lowered = self._saved[pid]
                        if abs(vol.GetMasterVolume() - lowered) < 0.02:     # untouched since we lowered it
                            vol.SetMasterVolume(original, None)
                self._saved.clear()
        except Exception:
            log.debug("restoring volume failed", exc_info=True)
            self._saved.clear()

