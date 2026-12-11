import ctypes
import sys
from pathlib import Path

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_VALUE = "HOTS Mail"


def _own_exe() -> str:
    buf = ctypes.create_unicode_buffer(32768)
    ctypes.windll.kernel32.GetModuleFileNameW(None, buf, len(buf))
    return buf.value


def command() -> str:
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return f'"{_own_exe()}" --tray'
    launcher = Path(__file__).resolve().parent.parent / "hots_mail_launcher.pyw"
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    interpreter = pythonw if pythonw.exists() else Path(sys.executable)
    if launcher.exists():
        return f'"{interpreter}" "{launcher}" --tray'
    return f'"{interpreter}" -m hots_mail --tray'


def is_enabled() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            winreg.QueryValueEx(key, _VALUE)
        return True
    except Exception:
        return False


def set_enabled(enabled: bool) -> bool:
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            if enabled:
                winreg.SetValueEx(key, _VALUE, 0, winreg.REG_SZ, command())
            else:
                try:
                    winreg.DeleteValue(key, _VALUE)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False
