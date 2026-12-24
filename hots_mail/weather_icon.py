from PySide6.QtCore import QByteArray
from PySide6.QtGui import QPainter
from PySide6.QtSvgWidgets import QSvgWidget

from . import weather_icons

_BLANK_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"/>'


class WeatherIcon(QSvgWidget):
    """An animated weather picture. It animates only while visible (not on a hidden page, in the tray or minimised), so the program is not woken up 30 times a second; the last frame stays as a still image."""

    def __init__(self, kind: str, size: int, parent=None):
        super().__init__(parent)
        self._kind = kind
        self._live = None
        self._frozen = None
        self.setFixedSize(size, size)
        self.sync()

    def set_kind(self, kind: str):
        self._kind = kind
        if not kind:
            self._frozen = None
        self.sync()

    def setText(self, _text: str):
        self.set_kind("")

    def sync(self):
        window = self.window()
        can_see = self.isVisible() and not (window is not None and window.isMinimized())
        live = self._kind if can_see else ""
        if live == self._live:
            return
        if live:
            self._frozen = None
        else:
            self._frozen = self.grab() if (self._live and self._kind) else None
        self._live = live
        self.load(QByteArray(weather_icons.data(live)) if live else QByteArray(_BLANK_SVG))

    def paintEvent(self, e):
        if self._frozen is not None:
            QPainter(self).drawPixmap(0, 0, self._frozen)
        else:
            super().paintEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        self.sync()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.sync()
