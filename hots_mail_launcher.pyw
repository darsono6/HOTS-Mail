import sys, os, time, traceback, ctypes, logging
from pathlib import Path

if "--remove-data" in sys.argv:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from hots_mail.cleanup import remove_user_data
    remove_user_data()
    sys.exit(0)


log_path = Path(os.environ.get("APPDATA", Path.home())) / "HOTS Mail" / "error.log"
log_path.parent.mkdir(parents=True, exist_ok=True)
try:
    _log_mode = "w" if log_path.stat().st_size > 1_000_000 else "a"
except OSError:
    _log_mode = "a"
_log = open(log_path, _log_mode, encoding="utf-8", buffering=1)
sys.stderr = _log
sys.stdout = _log


def _stamp() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


logging.basicConfig(stream=sys.stderr, level=logging.WARNING,
                    format="%(asctime)s %(name)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S")


def _set_app_user_model_id():
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "Darsono.HOTSMail.1"
        )
    except Exception:
        pass

_set_app_user_model_id()

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateMutexW.restype = ctypes.c_void_p
_k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
_k32.CloseHandle.argtypes = [ctypes.c_void_p]

_ERROR_ALREADY_EXISTS = 183
_MUTEX_NAME = "Local\\HOTS_Mail_SingleInstance_Mutex"
_mutex_handle = None

def _acquire_single_instance_lock() -> bool:
    global _mutex_handle
    try:
        handle = _k32.CreateMutexW(None, False, _MUTEX_NAME)
        error = ctypes.get_last_error()
        if not handle:
            return True
        if error == _ERROR_ALREADY_EXISTS:
            _k32.CloseHandle(handle)
            return False
        _mutex_handle = handle
        return True
    except Exception:
        return True

def release_single_instance_lock():
    global _mutex_handle
    if _mutex_handle:
        try:
            _k32.CloseHandle(_mutex_handle)
        except Exception:
            pass
        _mutex_handle = None


_ACTIVATE_EVENT_NAME = "Local\\HOTSMail_ActivateEvent"

def _signal_running_instance() -> bool:
    try:
        EVENT_MODIFY_STATE = 0x0002
        SYNCHRONIZE = 0x00100000
        handle = ctypes.windll.kernel32.OpenEventW(
            EVENT_MODIFY_STATE | SYNCHRONIZE, False, _ACTIVATE_EVENT_NAME
        )
        if not handle:
            return False
        try:
            return bool(ctypes.windll.kernel32.SetEvent(handle))
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return False


def _focus_existing_instance():
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = user32.FindWindowW(None, "HOTS Mail")
        if not hwnd:
            prompt_title = _tr("pwd_prompt_title", "")
            hwnd = user32.FindWindowW(None, prompt_title) if prompt_title else 0
        if not hwnd:
            return

        SW_RESTORE = 9
        SW_SHOW = 5

        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        else:
            user32.ShowWindow(hwnd, SW_SHOW)

        fg_hwnd = user32.GetForegroundWindow()
        current_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        target_tid = user32.GetWindowThreadProcessId(hwnd, None)

        attached_fg = False
        attached_target = False
        try:
            if fg_tid and fg_tid != current_tid:
                attached_fg = bool(user32.AttachThreadInput(current_tid, fg_tid, True))
            if target_tid and target_tid != current_tid:
                attached_target = bool(user32.AttachThreadInput(current_tid, target_tid, True))

            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached_fg:
                user32.AttachThreadInput(current_tid, fg_tid, False)
            if attached_target:
                user32.AttachThreadInput(current_tid, target_tid, False)
    except Exception:
        pass

def _tr(key: str, fallback: str, **kw) -> str:
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        if here not in sys.path:
            sys.path.insert(0, here)
        from hots_mail.constants import load_settings
        from hots_mail.i18n import T, set_lang, pick_lang
        set_lang(pick_lang(load_settings()))
        return T(key, **kw)
    except Exception:
        return fallback.format(**kw)


_exit_code = 0
try:
    if not _acquire_single_instance_lock():
        _mailto = next((a for a in sys.argv[1:] if a.lower().startswith("mailto:")), "")
        if _mailto:
            try:
                (log_path.parent / "pending_mailto.txt").write_text(_mailto, encoding="utf-8")
            except OSError:
                pass
        _eml = next((a for a in sys.argv[1:] if a.lower().endswith(".eml") and os.path.isfile(a)), "")
        if _eml:
            try:
                (log_path.parent / "pending_eml.txt").write_text(os.path.abspath(_eml), encoding="utf-8")
            except OSError:
                pass
        if _signal_running_instance():
            print(f"{_stamp()} already running: activated the existing window", flush=True)
        else:
            print(f"{_stamp()} already running: activation event failed, used window focus", flush=True)
            _focus_existing_instance()
        sys.exit(0)

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

    import PySide6

    from hots_mail.__main__ import main
    print(f"{_stamp()} started ok (PySide6 {PySide6.__version__})", flush=True)
    main()

except SystemExit as _e:
    _exit_code = _e.code if isinstance(_e.code, int) else (0 if _e.code is None else 1)
except Exception:
    _exit_code = 1
    tb = traceback.format_exc()
    print(f"{_stamp()} startup error (sys.executable={sys.executable!r}, __file__={__file__!r})", flush=True)
    print(tb, flush=True)
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        app = QApplication.instance() or QApplication(sys.argv)
        try:
            from hots_mail.__main__ import _show_crash
            _show_crash(tb)
        except Exception:
            m = QMessageBox()
            m.setWindowTitle(_tr("startup_failed_title", "{app} — Startup Error", app="HOTS Mail"))
            m.setText(_tr("startup_failed_msg", "The program failed to start."))
            m.setInformativeText(_tr(
                "startup_failed_details",
                "Error details:\n{details}\n\nFull log: {path}",
                details=tb.strip().splitlines()[-1][:300],
                path=log_path,
            ))
            m.exec()
    except Exception as e2:
        print(f"messagebox failed: {e2}", flush=True)
finally:
    _log.flush()

sys.exit(_exit_code)
