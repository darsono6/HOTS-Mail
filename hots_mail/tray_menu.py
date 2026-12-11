import ctypes

import shiboken6
from PySide6.QtCore import Qt, QRectF, QTimer
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QIcon, QPainter

from .widgets_qt import HOTSContextMenu

_MOUSE_BUTTONS = (0x01, 0x02, 0x04)  # left, right, middle (GetAsyncKeyState codes)


def _any_button_down() -> bool:
    try:
        user32 = ctypes.windll.user32
        return any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in _MOUSE_BUTTONS)
    except Exception:
        return False


def icon_with_dot(base: QIcon, color: str = "") -> QIcon:
    """`base` with a small dot of `color` in the bottom-right corner (just `base` when there is no color)."""
    if not color or base.isNull():
        return base
    out = QIcon()
    for size in (16, 20, 24, 32, 40, 48, 64):
        pm = base.pixmap(size, size)
        if pm.isNull():
            continue
        painter = QPainter(pm)
        painter.setRenderHint(QPainter.Antialiasing)
        d = max(6.0, pm.width() * 0.4)
        ring = max(1.0, pm.width() / 16)
        dot = QRectF(pm.width() - d, pm.height() - d, d, d)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(16, 22, 36, 235))     # dark rim, so the dot reads on any taskbar
        painter.drawEllipse(dot)
        painter.setBrush(QColor(color))
        painter.drawEllipse(dot.adjusted(ring, ring, -ring, -ring))
        painter.end()
        out.addPixmap(pm)
    return out


class TrayMenu(HOTSContextMenu):
    """The program's own menu for the tray icon (same look as every other menu in the app).

    It has no parent window, so it works while the main window is hidden. A click anywhere else on the
    screen closes it: the app's usual outside-click filter only sees clicks on the app's own windows,
    so the mouse buttons are polled instead.
    """

    def __init__(self, items: list):
        super().__init__(None, items)
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self._released = False
        self._watch = QTimer(self)
        self._watch.setInterval(40)
        self._watch.timeout.connect(self._check_outside_click)

    def popup_at_cursor(self):
        pos = QCursor.pos()
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self.adjustSize()
        x = min(pos.x(), area.right() - self.width() - 4)
        y = pos.y() - self.height() if pos.y() + self.height() > area.bottom() else pos.y()
        self.move(max(x, area.left()), max(y, area.top()))
        self.show()
        self.raise_()
        self.activateWindow()
        self._released = not _any_button_down()   # the click that opened the menu must not close it
        self._watch.start()

    def dismiss(self):
        if not shiboken6.isValid(self):
            return
        self._watch.stop()
        self.hide()
        self.deleteLater()

    def _check_outside_click(self):
        if not shiboken6.isValid(self) or not self.isVisible():
            return
        if not _any_button_down():
            self._released = True
        elif self._released and not self.geometry().contains(QCursor.pos()):
            self.dismiss()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.dismiss()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event):
        self._watch.stop()
        super().hideEvent(event)
