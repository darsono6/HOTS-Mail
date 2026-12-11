import os
import re
import sys
from urllib.parse import unquote

from . import autostart, log
from .constants import SETTINGS_PATH

_log = log.get("mailto")

PENDING_PATH = SETTINGS_PATH.parent / "pending_mailto.txt"
PENDING_EML_PATH = SETTINGS_PATH.parent / "pending_eml.txt"

_PROG_ID = "HOTSMail.Url"
_CLASS_KEY = rf"Software\Classes\{_PROG_ID}"
_EML_PROG_ID = "HOTSMail.Eml"
_EML_CLASS_KEY = rf"Software\Classes\{_EML_PROG_ID}"
_EML_OPEN_WITH = r"Software\Classes\.eml\OpenWithProgids"
_CAPABILITIES_KEY = r"Software\HOTS Mail\Capabilities"
_REGISTERED_KEY = r"Software\RegisteredApplications"
_CHOICE_KEYS = (
    (r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\mailto\UserChoiceLatest\ProgId", "ProgId"),
    (r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\mailto\UserChoice", "ProgId"),
)
_APP_NAME = "HOTS Mail"
_MAX_BODY = 20000


def find_in_args(args) -> str:
    return next((a for a in args if a.lower().startswith("mailto:")), "")


def find_eml_in_args(args) -> str:
    for arg in args:
        if arg.lower().endswith(".eml") and os.path.isfile(arg):
            return os.path.abspath(arg)
    return ""


def _windows_path(path: str) -> str:
    """Backslashes and the long name (C:\\PROGRA~1\\x/y.ico -> C:\\Program Files\\x\\y.ico): Explorer does not
    reliably read icons from a path with forward slashes or an 8.3 short name."""
    path = os.path.normpath(path)
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.kernel32.GetLongPathNameW(path, buf, len(buf)):
            path = buf.value
    except Exception:
        pass
    return path


def _icon_location() -> str:
    if getattr(sys, "frozen", False) or "__compiled__" in globals():
        return f"{autostart._own_exe()},0"
    from .resource_utils import resource_path
    return _windows_path(resource_path("graphic/logo.ico"))


def _eml_icon_location() -> str:
    """The icon of .eml files: a document with an envelope, so it is not mistaken for the program itself."""
    from .resource_utils import resource_path
    path = resource_path("graphic/eml.ico")
    if os.path.isfile(path):
        return _windows_path(path)
    _log.warning("eml.ico not found at %s - .eml files will get the program icon", path)
    return _icon_location()


def refresh_eml_icon():
    """Points the .eml type at the current icon (called at start-up).

    Also repairs registrations made by older versions: if the program was registered for mailto: before .eml
    files were supported, the .eml type does not exist at all and Windows shows another program's icon, so it
    is registered now (only for a user who registered the program before - nobody is registered silently).
    """
    try:
        import winreg
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, _EML_CLASS_KEY))
        except OSError:
            if _key_exists(winreg, _CLASS_KEY) or _mailto_choice_is_ours():
                register()
            return
        path = rf"{_EML_CLASS_KEY}\DefaultIcon"
        wanted = _eml_icon_location()
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                current = winreg.QueryValueEx(key, "")[0]
        except OSError:
            current = None
        if current != wanted:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, wanted)
            _refresh_shell()
    except Exception as e:
        _log.warning("refresh_eml_icon failed: %s", log.explain(e))


def _claim_eml_extension(winreg):
    """Makes .eml files use this program's class (and so its icon) when the user has not picked another app."""
    try:
        winreg.CloseKey(winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.eml\UserChoice"))
        return          # the user chose an app for .eml in Windows: that choice stays
    except OSError:
        pass
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\.eml") as key:
        try:
            current = winreg.QueryValueEx(key, "")[0]
        except OSError:
            current = ""
        if not current:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, _EML_PROG_ID)


def _refresh_shell():
    try:
        import ctypes
        # SHCNE_ASSOCCHANGED, SHCNF_IDLIST | SHCNF_FLUSH (flush makes Explorer re-read the icons now)
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x1000, None, None)
    except Exception:
        pass


def parse(url: str) -> dict:
    if not url.lower().startswith("mailto:"):
        return {}
    head, _sep, query = url[7:].partition("?")
    fields = {"to": unquote(head), "cc": "", "bcc": "", "subject": "", "text": ""}
    for pair in query.split("&"):
        name, _eq, value = pair.partition("=")
        name = name.lower()
        value = unquote(value)
        if name == "to":
            fields["to"] = ", ".join(p for p in (fields["to"], value) if p)
        elif name in ("cc", "bcc"):
            fields[name] = value
        elif name == "subject":
            fields["subject"] = value.replace("\r", " ").replace("\n", " ")
        elif name == "body":
            fields["text"] = re.sub(r"\r\n?", "\n", value)[:_MAX_BODY]
    return {k: v.strip() if k != "text" else v for k, v in fields.items()}


def take_pending() -> str:
    try:
        url = PENDING_PATH.read_text(encoding="utf-8").strip()
        PENDING_PATH.unlink()
        return url
    except OSError:
        return ""


def take_pending_eml() -> str:
    try:
        path = PENDING_EML_PATH.read_text(encoding="utf-8").strip()
        PENDING_EML_PATH.unlink()
        return path
    except OSError:
        return ""


def register() -> bool:
    try:
        import winreg
        command = f'{autostart.command()} "%1"'
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _CLASS_KEY) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "HOTS Mail URL")
            winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{_CLASS_KEY}\shell\open\command") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _CAPABILITIES_KEY) as key:
            winreg.SetValueEx(key, "ApplicationName", 0, winreg.REG_SZ, _APP_NAME)
            winreg.SetValueEx(key, "ApplicationDescription", 0, winreg.REG_SZ, _APP_NAME)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{_CAPABILITIES_KEY}\URLAssociations") as key:
            winreg.SetValueEx(key, "mailto", 0, winreg.REG_SZ, _PROG_ID)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _EML_CLASS_KEY) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "E-mail (HOTS Mail)")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{_EML_CLASS_KEY}\DefaultIcon") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, _eml_icon_location())
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{_EML_CLASS_KEY}\shell\open\command") as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{_CAPABILITIES_KEY}\FileAssociations") as key:
            winreg.SetValueEx(key, ".eml", 0, winreg.REG_SZ, _EML_PROG_ID)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _EML_OPEN_WITH) as key:
            winreg.SetValueEx(key, _EML_PROG_ID, 0, winreg.REG_NONE, b"")
        _claim_eml_extension(winreg)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _REGISTERED_KEY) as key:
            winreg.SetValueEx(key, _APP_NAME, 0, winreg.REG_SZ, _CAPABILITIES_KEY)
        _refresh_shell()
        return True
    except Exception as e:
        _log.warning("Registering as the default mail program failed: %s", log.explain(e))
        return False


def unregister():
    try:
        import winreg
    except ImportError:
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _REGISTERED_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, _APP_NAME)
    except OSError:
        pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _EML_OPEN_WITH, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, _EML_PROG_ID)
    except OSError:
        pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\.eml", 0,
                            winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            if winreg.QueryValueEx(key, "")[0] == _EML_PROG_ID:
                winreg.DeleteValue(key, "")
    except OSError:
        pass
    for path in (rf"{_CAPABILITIES_KEY}\URLAssociations", rf"{_CAPABILITIES_KEY}\FileAssociations", _CAPABILITIES_KEY,
                 rf"{_CLASS_KEY}\shell\open\command", rf"{_CLASS_KEY}\shell\open", rf"{_CLASS_KEY}\shell", _CLASS_KEY,
                 rf"{_EML_CLASS_KEY}\shell\open\command", rf"{_EML_CLASS_KEY}\shell\open", rf"{_EML_CLASS_KEY}\shell",
                 rf"{_EML_CLASS_KEY}\DefaultIcon", _EML_CLASS_KEY):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
        except OSError:
            pass


def _key_exists(winreg, path: str) -> bool:
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, path))
        return True
    except OSError:
        return False


def _mailto_choice_is_ours() -> bool:
    """Windows still remembers HOTS Mail as the chosen app for mailto: (even if its registry classes are gone)."""
    try:
        import winreg
    except ImportError:
        return False
    for path, name in _CHOICE_KEYS:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                return winreg.QueryValueEx(key, name)[0] == _PROG_ID
        except OSError:
            continue
    return False


def is_default() -> bool:
    """True only when the program is the chosen mail app AND its registry classes (mailto: and .eml) exist.

    A remembered choice without the classes (an old registration, a cleaned registry) used to count as
    "default", which hid the button that registers the program again.
    """
    try:
        import winreg
    except ImportError:
        return False
    return (_mailto_choice_is_ours() and _key_exists(winreg, _CLASS_KEY) and _key_exists(winreg, _EML_CLASS_KEY))


def open_default_apps_settings():
    try:
        os.startfile(f"ms-settings:defaultapps?registeredAppUser={_APP_NAME.replace(' ', '%20')}")
    except Exception:
        try:
            os.startfile("ms-settings:defaultapps")
        except Exception:
            pass
