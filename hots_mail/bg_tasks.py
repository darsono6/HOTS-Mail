import os
import threading
import time
from typing import Optional

_lock = threading.Lock()
_active_threads = []
_active_qthreads = []
_wakeups = []
_aborts = []
_shutting_down = threading.Event()
_EXIT_GRACE = 2.0

def is_shutting_down() -> bool:
    return _shutting_down.is_set()

def start_bg_thread(target, *args, **kwargs) -> Optional[threading.Thread]:
    def _wrapper():
        try:
            target(*args, **kwargs)
        finally:
            with _lock:
                try:
                    _active_threads.remove(threading.current_thread())
                except ValueError:
                    pass

    t = threading.Thread(target=_wrapper, daemon=True)
    with _lock:
        if _shutting_down.is_set():
            return None
        _active_threads.append(t)
    t.start()
    return t

def start_bg_timer(interval, target, *args, **kwargs) -> Optional[threading.Timer]:
    def _wrapper():
        try:
            if is_shutting_down():
                return
            target(*args, **kwargs)
        finally:
            with _lock:
                try:
                    _active_threads.remove(t)
                except ValueError:
                    pass

    t = threading.Timer(interval, _wrapper)
    t.daemon = True
    with _lock:
        if _shutting_down.is_set():
            return None
        _active_threads.append(t)
    t.start()
    return t

def register_wakeup(callback) -> None:
    with _lock:
        _wakeups.append(callback)

def register_abort(callback) -> None:
    """Callbacks that cut network connections at exit - run only after the threads had a moment to finish."""
    with _lock:
        _aborts.append(callback)

def register_qthread(qthread) -> None:
    with _lock:
        _active_qthreads.append(qthread)

    def _unregister():
        with _lock:
            try:
                _active_qthreads.remove(qthread)
            except ValueError:
                pass

    qthread.finished.connect(_unregister)

def _cancel_stall_dump() -> None:
    try:
        import faulthandler
        faulthandler.cancel_dump_traceback_later()
    except Exception:
        pass


def begin_shutdown_and_wait(total_timeout: float = 2.0,
                             qthread_timeout: float = 2.0) -> None:
    started = time.monotonic()
    _shutting_down.set()
    _cancel_stall_dump()        # waiting for network threads freezes the window on purpose: not a stall to report

    with _lock:
        wakeups = list(_wakeups)
        threads = list(_active_threads)
        qthreads = list(_active_qthreads)

    for cb in wakeups:
        try:
            cb()
        except Exception:
            pass

    # A mark-as-read or a move still being sent should reach the server, so the threads get a short grace period;
    # whatever is still waiting for a slow server after that has its connection cut.
    grace_end = time.monotonic() + _EXIT_GRACE
    for qt_thread in qthreads:
        try:
            if qt_thread.isRunning():
                qt_thread.wait(max(0, int((grace_end - time.monotonic()) * 1000)))
        except Exception:
            pass
    with _lock:
        aborts = list(_aborts)
    for cb in aborts:
        try:
            cb()
        except Exception:
            pass

    deadline = time.monotonic() + total_timeout
    for t in threads:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            t.join(timeout=remaining)
        except Exception:
            pass

    qt_deadline = time.monotonic() + qthread_timeout
    waited_for = []
    for qt_thread in qthreads:
        remaining = qt_deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            if qt_thread.isRunning():
                waited_for.append(type(qt_thread).__name__)
                qt_thread.wait(int(remaining * 1000))
        except Exception:
            pass

    stuck = []
    for qt_thread in qthreads:
        try:
            if qt_thread.isRunning():
                stuck.append(type(qt_thread).__name__)
        except Exception:
            pass
    if stuck:
        try:
            from . import log as _log
            _log.get("shutdown").info("Closing took %.1f s; exiting without: %s", time.monotonic() - started, ", ".join(stuck))
        except Exception:
            pass
        os._exit(0)

    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            for _ in range(5):
                app.processEvents()
    except Exception:
        pass
    _cancel_stall_dump()        # the watchdog timer may have re-armed itself while the events were processed
    elapsed = time.monotonic() - started
    if elapsed > 0.5:
        try:
            from . import log as _log
            _log.get("shutdown").info("Closing took %.1f s; waited for: %s", elapsed, ", ".join(waited_for) or "timers only")
        except Exception:
            pass
