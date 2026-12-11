"""Small notification window for new mail, in the style of a Windows toast: sender, subject and three
quick actions (Reply, Flag, Delete), plus a button that copies a sign-in code when the mail has one. It never takes the keyboard focus from whatever the user is typing in."""
import math

from PySide6.QtCore import Qt, QPropertyAnimation, QRectF, QSize, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from .constants import IS_LIGHT_THEME
from .contact_photo import ACCOUNT_AVATAR, account_avatar_hq
from .i18n import T
from .icons import FIF
from .widgets_qt import attach_fluent_tip, colored_svg_icon

_WIDTH = 372
_MARGIN = 14          # distance from the screen edges
_SHOW_MS = 8000
_AFTER_HOVER_MS = 3000
_AVATAR = 64
_TEXT_WIDTH = _WIDTH - 2 * 16 - _AVATAR - 2 - 14
_FOOTER_ICON_GAP = 6

if IS_LIGHT_THEME:
    _FG, _FG2, _FG3, _HEADER = "#1b1b1f", "#4a4a52", "#6b6b75", "#55555c"
    _BG, _EDGE, _TINT = QColor(250, 250, 252, 248), QColor(0, 0, 0, 40), "0,0,0"
else:
    _FG, _FG2, _FG3, _HEADER = "#ffffff", "#b8b8c0", "#8a8a94", "#d0d0d6"
    _BG, _EDGE, _TINT = QColor(36, 36, 42, 248), QColor(255, 255, 255, 30), "255,255,255"


def _font(size: float, weight=QFont.Normal) -> QFont:
    """Segoe UI Variable (Windows 11) reads better at small sizes than plain Segoe UI; the latter is the fallback."""
    font = QFont()
    font.setFamilies(["Segoe UI Variable Text", "Segoe UI"])
    font.setPointSizeF(size)
    font.setWeight(weight)
    font.setStyleStrategy(QFont.PreferAntialias)
    return font


class _ActionButton(QToolButton):
    def __init__(self, icon, text: str):
        super().__init__()
        self.setIcon(colored_svg_icon(icon, QColor(_FG), sizes=(18,)))
        self.setIconSize(QSize(18, 18))
        self.setText(text)
        self.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedHeight(58)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setStyleSheet(
            f"QToolButton {{ background: rgba({_TINT},0.07); border: none; border-radius: 6px;"
            f" color: {_FG}; font-size: 9pt; padding-top: 6px; }}"
            f"QToolButton:hover {{ background: rgba({_TINT},0.13); }}"
            f"QToolButton:pressed {{ background: rgba({_TINT},0.05); }}")


class _HeaderButton(QToolButton):
    def __init__(self, text: str = "", icon=None):
        super().__init__()
        if icon is not None:
            self.setIcon(colored_svg_icon(icon, QColor(_HEADER), sizes=(12,)))
            self.setIconSize(QSize(12, 12))
        self.setText(text)
        self.setFixedSize(34, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setStyleSheet(
            f"QToolButton {{ background: transparent; border: none; border-radius: 5px; color: {_HEADER};"
            f" font-size: 13pt; padding-bottom: 4px; }}"
            f"QToolButton:hover {{ background: rgba({_TINT},0.12); }}")


class NotificationPopup(QWidget):
    open_requested = Signal()
    reply_requested = Signal()
    flag_requested = Signal()
    delete_requested = Signal()
    code_requested = Signal()
    quiet_requested = Signal()

    def __init__(self, app_icon: QIcon):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedWidth(_WIDTH)
        self.setFont(_font(9.5))            # everything inside takes the family from here
        self._menu_open = False
        self._code = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 16)
        root.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        logo = QLabel()
        logo.setPixmap(app_icon.pixmap(18, 18))
        logo.setStyleSheet("background: transparent;")
        title = QLabel("HOTS Mail")
        title.setStyleSheet(f"color: {_FG}; font-size: 9pt; background: transparent;")
        head.addWidget(logo)
        head.addWidget(title)
        head.addStretch()
        more = _HeaderButton("···")
        more.clicked.connect(self._show_menu)
        close = _HeaderButton(icon=FIF.CLOSE)
        close.clicked.connect(self.dismiss)
        head.addWidget(more)
        head.addWidget(close)
        root.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(14)
        self._avatar = QLabel()
        self._avatar.setFixedSize(_AVATAR + 2, _AVATAR + 2)
        self._avatar.setAlignment(Qt.AlignCenter)
        self._avatar.setStyleSheet("background: transparent;")
        body.addWidget(self._avatar, 0, Qt.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        self._title = QLabel()
        self._subject = QLabel()
        self._footer = QLabel()
        for label, color, size, weight in ((self._title, _FG, 13, QFont.DemiBold),
                                           (self._subject, _FG2, 10.5, QFont.Normal),
                                           (self._footer, _FG3, 9.5, QFont.Normal)):
            label.setFont(_font(size, weight))
            label.setStyleSheet(f"color: {color}; background: transparent;")
        for label in (self._title, self._subject):
            texts.addWidget(label)
        texts.addSpacing(6)
        self._footer_icon = QLabel()
        self._footer_icon.setAlignment(Qt.AlignCenter)
        self._footer_icon.setStyleSheet("background: transparent;")
        self._footer_icon.hide()
        self._footer_row = QWidget()
        footer_lay = QHBoxLayout(self._footer_row)
        footer_lay.setContentsMargins(0, 0, 0, 0)
        footer_lay.setSpacing(_FOOTER_ICON_GAP)
        footer_lay.addWidget(self._footer_icon)
        footer_lay.addWidget(self._footer, 1)
        texts.addWidget(self._footer_row)
        texts.addStretch()
        body.addLayout(texts, 1)
        root.addLayout(body)

        self._code_btn = QToolButton()
        self._code_btn.setIcon(colored_svg_icon(FIF.COPY, QColor(_FG), sizes=(16,)))
        self._code_btn.setIconSize(QSize(16, 16))
        self._code_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self._code_btn.setCursor(Qt.PointingHandCursor)
        self._code_btn.setFocusPolicy(Qt.NoFocus)
        self._code_btn.setFixedHeight(34)
        self._code_btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._code_btn.setStyleSheet(
            f"QToolButton {{ background: rgba({_TINT},0.10); border: none; border-radius: 6px;"
            f" color: {_FG}; font-size: 10pt; font-weight: 600; }}"
            f"QToolButton:hover {{ background: rgba({_TINT},0.17); }}")
        self._code_btn.clicked.connect(self._copy_code)
        self._code_btn.hide()
        root.addWidget(self._code_btn)

        self._actions = QWidget()
        actions = QHBoxLayout(self._actions)
        actions.setContentsMargins(0, 8, 0, 0)
        actions.setSpacing(8)
        for icon, text, signal in ((FIF.RETURN, T("mail_reply"), self.reply_requested),
                                   (FIF.STAR, T("mail_ctx_flag"), self.flag_requested),
                                   (FIF.DELETE, T("mail_delete"), self.delete_requested)):
            btn = _ActionButton(icon, text)
            btn.clicked.connect(lambda _c=False, s=signal: self._act(s))
            actions.addWidget(btn, 1)
        root.addWidget(self._actions)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._timeout)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(160)

    # ------------------------------------------------------------------ content
    def show_mail(self, avatar: QPixmap, title: str, subject: str, footer: str, with_actions: bool = True,
                  wrap_subject: bool = False, code: str = "", copied: bool = False, footer_account: str = ""):
        """Shows (or refreshes, if already visible) the notification.

        `wrap_subject` lets a longer plain message run over several lines instead of being cut with "…".
        `footer_account` is the address of the account the mail came to; its small round picture is shown before the footer text."""
        self._avatar.setPixmap(avatar)
        self._set_elided(self._title, title)
        self._subject.setWordWrap(wrap_subject)
        if wrap_subject:
            self._subject.setText(" ".join(subject.split()))
            attach_fluent_tip(self._subject, "")
            self._subject.setFixedWidth(_TEXT_WIDTH)
        else:
            self._subject.setMinimumWidth(0)
            self._subject.setMaximumWidth(16777215)
            self._set_elided(self._subject, subject)
        icon = None
        if footer and footer_account:
            screen = QGuiApplication.primaryScreen()       # where the notification is shown
            icon = account_avatar_hq(footer_account, ACCOUNT_AVATAR, screen.devicePixelRatio() if screen else 2.0)
        if icon is not None:
            self._footer_icon.setPixmap(icon)
            size = icon.deviceIndependentSize()     # rounded up: a fractional size (125% scaling) must not be cut off
            self._footer_icon.setFixedSize(math.ceil(size.width()), math.ceil(size.height()))
        self._footer_icon.setVisible(icon is not None)
        room = _TEXT_WIDTH - (self._footer_icon.width() + _FOOTER_ICON_GAP if icon is not None else 0)
        self._set_elided(self._footer, footer, room)
        self._footer_row.setVisible(bool(footer))
        self._actions.setVisible(with_actions)
        self._show_code(code if with_actions else "", copied)
        self.adjustSize()
        self._place()
        if not self.isVisible():
            self.setWindowOpacity(0.0)
            self.show()
            self._fade.stop()
            self._fade.setStartValue(0.0)
            self._fade.setEndValue(1.0)
            self._fade.start()
        self._timer.start(_SHOW_MS)

    def has_code(self) -> bool:
        return bool(self._code)

    def set_code(self, code: str, copied: bool = False):
        self._show_code(code, copied)
        self.adjustSize()
        self._place()

    def _show_code(self, code: str, copied: bool):
        self._code = code
        self._code_btn.setText(T("code_copied" if copied else "code_copy", code=code))
        self._code_btn.setVisible(bool(code))

    def _copy_code(self):
        self.code_requested.emit()
        self._code_btn.setText(T("code_copied", code=self._code))

    @staticmethod
    def _set_elided(label: QLabel, text: str, width: int = _TEXT_WIDTH):
        text = " ".join(text.split())
        label.setText(QFontMetrics(label.font()).elidedText(text, Qt.ElideRight, width))
        attach_fluent_tip(label, text, width=300 if len(text) > 50 else 0)

    def _place(self):
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        self.move(area.right() - self.width() - _MARGIN + 1, area.bottom() - self.height() - _MARGIN + 1)

    # ------------------------------------------------------------------ behaviour
    def _act(self, signal):
        self.dismiss()
        signal.emit()

    def dismiss(self):
        self._timer.stop()
        self.hide()

    def _timeout(self):
        if self._menu_open or self.underMouse():
            self._timer.start(_AFTER_HOVER_MS)
            return
        self.dismiss()

    def _show_menu(self):
        menu = QMenu(self)
        menu.addAction(T("tray_quiet")).triggered.connect(lambda: (self.dismiss(), self.quiet_requested.emit()))
        self._menu_open = True
        try:
            menu.exec(self.cursor().pos())
        finally:
            self._menu_open = False

    def enterEvent(self, e):
        super().enterEvent(e)
        self._timer.stop()

    def leaveEvent(self, e):
        super().leaveEvent(e)
        if self.isVisible():
            self._timer.start(_AFTER_HOVER_MS)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.dismiss()
            self.open_requested.emit()
        super().mouseReleaseEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(_EDGE, 1))
        p.setBrush(_BG)
        p.drawRoundedRect(rect, 9, 9)
