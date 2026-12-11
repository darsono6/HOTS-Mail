import faulthandler
import os
import sys
import threading
import time
import traceback

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QApplication

from .constants import load_settings, setting_flag

_STALL_SECONDS = 3
_TICK_MS = 500
_DEBUG_STALL_SECONDS = 0.15     # "debug_stalls": true in settings.json - one short line per UI stall to error.log
_DEBUG_TICK_MS = 40
_DEBUG_FRAMES = 6
_SCROLL_IDLE_S = 0.4
_SLOW_FRAME_S = 0.034


class _FrameMeter(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self._last_wheel = 0.0
        self._frames = []
        self._started = 0.0

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Type.Wheel:
            now = time.monotonic()
            if not self._frames:
                self._started = now
            self._last_wheel = now
        elif kind == QEvent.Type.UpdateRequest and self._last_wheel:
            self._frames.append(time.monotonic())
        return False

    def poll(self):
        if not self._last_wheel or time.monotonic() - self._last_wheel < _SCROLL_IDLE_S:
            return
        frames, started = self._frames, self._started
        self._frames, self._last_wheel = [], 0.0
        if len(frames) < 3:
            return
        gaps = [b - a for a, b in zip(frames, frames[1:])]
        span = frames[-1] - started
        slow = sum(1 for g in gaps if g > _SLOW_FRAME_S)
        print(f"scroll: {len(frames)} frames in {int(span * 1000)} ms ({len(frames) / max(span, 0.001):.0f} fps), "
              f"max gap {int(max(gaps) * 1000)} ms, slow frames (>34 ms): {slow}", file=sys.stderr, flush=True)


class StallWatchdog:
    """Re-arms a timer from the UI thread; if the UI freezes for a few seconds, Python writes
    the stack of every thread to error.log (it works even when the GIL is held by a long call).

    Debug mode must not use faulthandler.dump_traceback_later: it walks the frames of a running thread
    without the GIL, so with a 0.15 s limit it eventually crashed the whole app with an access violation.
    A plain Python thread reads the main thread's frames safely instead."""

    def __init__(self, parent):
        self._stall = _STALL_SECONDS
        interval = _TICK_MS
        self._debug = False
        try:
            self._debug = setting_flag(load_settings(), "debug_stalls", False)
        except Exception:
            pass
        self._stopped = False
        self._timer = QTimer(parent)
        if self._debug:
            self._stall, interval = _DEBUG_STALL_SECONDS, _DEBUG_TICK_MS
            self._main_id = threading.get_ident()
            self._beat = time.monotonic()
            self._timer.timeout.connect(self._tick)
            self._meter = _FrameMeter(parent)
            QApplication.instance().installEventFilter(self._meter)
            threading.Thread(target=self._watch, name="StallWatchdog", daemon=True).start()
        else:
            self._timer.timeout.connect(self._arm)
            self._arm()
        self._timer.setInterval(interval)
        self._timer.start()

    def _tick(self):
        self._beat = time.monotonic()
        self._meter.poll()

    def _watch(self):
        reported = None
        while not self._stopped:
            time.sleep(_DEBUG_TICK_MS / 1000)
            beat = self._beat
            if beat == reported or time.monotonic() - beat < self._stall:
                continue
            reported = beat
            try:
                frame = sys._current_frames().get(self._main_id)
                if frame is None:
                    continue
                stack = traceback.extract_stack(frame)[-_DEBUG_FRAMES:]
                where = " <- ".join(f"{os.path.basename(f.filename)}:{f.lineno} {f.name}" for f in reversed(stack))
                print(f"UI stall > {int(self._stall * 1000)} ms: {where}", file=sys.stderr, flush=True)
            except Exception:
                pass

    def _arm(self):
        try:
            faulthandler.dump_traceback_later(self._stall, repeat=False, file=sys.stderr)
        except Exception:
            self._timer.stop()

    def stop(self):
        self._stopped = True
        self._timer.stop()
        if not self._debug:
            try:
                faulthandler.cancel_dump_traceback_later()
            except Exception:
                pass
