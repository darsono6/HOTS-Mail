from PySide6.QtCore import QEvent, QObject, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QToolButton

from .constants import DARK, toast_style
from .i18n import T

_BOTTOM_GAP = 100
_ANCHOR_GAP = 8


class UndoToast(QFrame):
    undo_clicked = Signal()

    def __init__(self, parent, anchor=None):   # anchor() gives a global QRect to sit left of, or None
        super().__init__(parent)
        self._anchor = anchor
        self.setObjectName("undoToast")
        self.setFocusPolicy(Qt.NoFocus)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 8, 8, 8)
        lay.setSpacing(12)
        self._text = QLabel()
        lay.addWidget(self._text)
        self._button = QToolButton()
        self._button.setCursor(Qt.PointingHandCursor)
        self._button.setFocusPolicy(Qt.NoFocus)
        self._button.clicked.connect(self.undo_clicked)
        lay.addWidget(self._button)
        self._fx = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._fx)
        self._anim = QPropertyAnimation(self._fx, b"opacity", self)
        self._anim.setDuration(160)
        self._anim.finished.connect(self._faded)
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

    def dismiss(self):
        if self.isHidden():
            return
        if self.isVisible():
            self._fade(0.0)
        else:
            self._anim.stop()
            self._fx.setOpacity(0.0)
            self.hide()

    def show_text(self, text: str):
        bg, border, fg, tint = toast_style()
        self.setStyleSheet(f"#undoToast {{ background-color: {bg}; border: 1px solid {border}; border-radius: 9px; }}")
        self._text.setStyleSheet(f"color: {fg}; font-size: 10pt; background: transparent;")
        self._button.setStyleSheet(
            f"QToolButton {{ color: {DARK['accent']}; font-size: 10pt; font-weight: 700; border: none; "
            f"border-radius: 5px; padding: 4px 10px; background: transparent; }}"
            f"QToolButton:hover {{ background: rgba({tint},0.12); }}")
        self._text.setText(text)
        self._button.setText(T("mail_undo"))
        self.adjustSize()
        self._place()
        if not self.isVisible():
            self._fx.setOpacity(0.0)
        self.show()
        self.raise_()
        self._fade(1.0)

    def reposition(self):
        if self.isVisible():
            QTimer.singleShot(0, self._place)

    def _place(self):
        parent = self.parentWidget()
        rect = self._anchor() if self._anchor is not None else None
        if rect is not None:
            pos = parent.mapFromGlobal(rect.topLeft())
            self.move(pos.x() - self.width() - _ANCHOR_GAP, pos.y() + (rect.height() - self.height()) // 2)
        else:
            self.move((parent.width() - self.width()) // 2, parent.height() - self.height() - _BOTTOM_GAP)

    def eventFilter(self, obj: QObject, event):
        if event.type() == QEvent.Type.Resize:
            self.reposition()
        return False
