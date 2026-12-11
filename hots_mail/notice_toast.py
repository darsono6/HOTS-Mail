import re

from PySide6.QtCore import QEvent, QObject, QPropertyAnimation, Qt, QTimer
from PySide6.QtWidgets import QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel

from .constants import toast_style

_BOTTOM_GAP = 28
_MAX_WIDTH = 520
_SHOW_MS = 4000


class NoticeToast(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("noticeToast")
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        bg, border, fg, _tint = toast_style()
        self.setStyleSheet(f"#noticeToast {{ background-color: {bg}; border: 1px solid {border}; border-radius: 9px; }}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 9, 16, 9)
        self._text = QLabel()
        self._text.setWordWrap(True)
        self._text.setStyleSheet(f"color: {fg}; background: transparent;")
        font = self._text.font()
        font.setPointSize(10)
        self._text.setFont(font)
        lay.addWidget(self._text)
        self._fx = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._fx)
        self._anim = QPropertyAnimation(self._fx, b"opacity", self)
        self._anim.setDuration(160)
        self._anim.finished.connect(self._faded)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_SHOW_MS)
        self._timer.timeout.connect(lambda: self._fade(0.0))
        parent.installEventFilter(self)
        self.hide()

    def _fade(self, end: float):
        self._anim.stop()
        self._anim.setStartValue(self._fx.opacity())
        self._anim.setEndValue(end)
        self._anim.start()

    def _faded(self):
        if self._fx.opacity() == 0:
            self.hide()

    def show_text(self, text: str, sticky: bool = False):
        width = max(160, min(_MAX_WIDTH, self.parentWidget().width() - 80))
        rect = self._text.fontMetrics().boundingRect(0, 0, width, 0, Qt.TextWordWrap, re.sub(r"\d+%", "100%", text))
        size_w, size_h = rect.width() + 4, rect.height() + 2
        if sticky and self.isVisible():     # a progress that only changes its number must not move the text
            size_w = max(size_w, self._text.width())
        self._text.setFixedSize(size_w, size_h)
        self._text.setText(text)
        self.adjustSize()
        self._place()
        if not self.isVisible():
            self._fx.setOpacity(0.0)
        self.show()
        self.raise_()
        if self._fx.opacity() < 1.0:
            self._fade(1.0)
        if sticky:
            self._timer.stop()
        else:
            self._timer.start()

    def dismiss(self):
        if self.isHidden():
            return
        self._timer.stop()
        if self.isVisible():
            self._fade(0.0)
        else:
            self._anim.stop()
            self._fx.setOpacity(0.0)
            self.hide()

    def _place(self):
        parent = self.parentWidget()
        self.move((parent.width() - self.width()) // 2, parent.height() - self.height() - _BOTTOM_GAP)

    def eventFilter(self, obj: QObject, event):
        if event.type() == QEvent.Type.Resize and self.isVisible():
            self._place()
        return False
