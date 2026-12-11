import ctypes
import sys

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QFont, QImage, QPainter

from . import log as _log
from . import win_icon
from .constants import SETTINGS_PATH
from .i18n import T

log = _log.get("badge")

_DIR = SETTINGS_PATH.parent / "badges"
_CLSID_TASKBAR_LIST = "{56FDF344-FD6D-11D0-958A-006097C9A090}"
_IID_TASKBAR_LIST3 = "{EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF}"
_VTBL_HR_INIT = 3
_VTBL_SET_OVERLAY_ICON = 18
_MAX_ERRORS = 3


class _GUID(ctypes.Structure):
    _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16),
                ("d4", ctypes.c_ubyte * 8)]


def _guid(text: str) -> _GUID:
    guid = _GUID()
    ctypes.oledll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(guid))
    return guid


def _create_taskbar_list():
    ole32 = ctypes.oledll.ole32
    try:
        ole32.CoInitialize(None)
    except OSError:
        pass
    ptr = ctypes.c_void_p()
    ole32.CoCreateInstance(ctypes.byref(_guid(_CLSID_TASKBAR_LIST)), None, 1,
                           ctypes.byref(_guid(_IID_TASKBAR_LIST3)), ctypes.byref(ptr))
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p)(vtbl[_VTBL_HR_INIT])(ptr)
    set_overlay = ctypes.WINFUNCTYPE(
        ctypes.HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p
    )(vtbl[_VTBL_SET_OVERLAY_ICON])
    return ptr, set_overlay


def _label(count: int) -> str:
    return str(count) if count <= 99 else "99+"


def _icon_file(label: str) -> str:
    _DIR.mkdir(parents=True, exist_ok=True)
    path = _DIR / f"badge_{label.replace('+', 'p')}.ico"
    if path.exists():
        return str(path)
    image = QImage(32, 32, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.TextAntialiasing, True)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#e5484d"))
    painter.drawEllipse(QRectF(1, 1, 30, 30))
    font = QFont("Segoe UI")
    font.setBold(True)
    font.setPixelSize({1: 20, 2: 16}.get(len(label), 12))
    painter.setFont(font)
    painter.setPen(QColor("white"))
    painter.drawText(QRectF(0, 0, 32, 32), Qt.AlignCenter, label)
    painter.end()
    if not image.save(str(path), "ICO"):
        raise OSError("Could not write the badge icon")
    return str(path)


class TaskbarBadge:
    """Unread-count overlay on the taskbar button (Windows only; silently does nothing elsewhere)."""

    def __init__(self):
        self._taskbar = None
        self._icons = {}
        self._applied = None
        self._errors = 0

    def set_count(self, hwnd: int, count: int, force: bool = False):
        if sys.platform != "win32" or not hwnd or self._errors >= _MAX_ERRORS:
            return
        count = max(0, int(count))
        if count == self._applied and not force:
            return
        try:
            if self._taskbar is None:
                self._taskbar = _create_taskbar_list()
            ptr, set_overlay = self._taskbar
            icon = self._icon(count) if count else None
            set_overlay(ptr, hwnd, icon, T("badge_unread", n=count) if count else "")
            self._applied = count
            self._errors = 0
        except Exception:
            self._errors += 1
            self._taskbar = None
            log.exception("Could not update the taskbar badge")

    def _icon(self, count: int):
        label = _label(count)
        if label not in self._icons:
            self._icons[label] = win_icon._load(win_icon._api(), _icon_file(label), 32, 32)
        return self._icons[label]
