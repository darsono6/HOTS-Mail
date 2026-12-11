import re
import os
import random
import time
from datetime import date

import shiboken6
from PySide6.QtCore import Qt, QByteArray, QEvent, QAbstractAnimation, QSize, QTimer, QDate, QDateTime, QTime, QLocale, Signal, QPropertyAnimation, QEasingCurve, Property, QRect, QRectF
from PySide6.QtGui import QPainter, QPixmap, QColor, QLinearGradient, QIcon, QPen, QFont, QImageReader, QGuiApplication
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import QWidget, QLayout, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame, QGraphicsOpacityEffect, QScrollArea

from . import quotes, sender_icons, weather, weather_icons
from .bg_tasks import register_qthread
from .constants import (DARK, USER_WALLPAPER_DIR, load_settings, save_settings, setting_flag,
                        wallpaper_minutes)
from .contact_photo import ACCOUNT_AVATAR, account_avatar
from .i18n import T, current_lang
from .icons import FIF
from .resource_utils import resource_path
from .widgets_qt import HOTSContextMenu, SmoothWheel, colored_svg_icon, attach_fluent_tip

_IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")
_FADE_MS = 900
_VISIBLE_ROWS = 5
_ROW_BATCH = 12
_ROW_H = 38
_ROW_GAP = 4
_RESIZE_SETTLE_MS = 120
_ROWS_W = 640
_ROWS_PAD = 14
_BAR_W = 10
_STEP = _ROW_H + _ROW_GAP
_SIDE_MARGIN = 36
_WEATHER_EVERY = 900     # seconds between weather updates
_WEATHER_RETRY = 120     # after a failed update
_LIST_FULL_H = _VISIBLE_ROWS * _ROW_H + (_VISIBLE_ROWS - 1) * _ROW_GAP
_LINK_H = 30
# What the page gives up when the window is short, tried in this order until it fits:
# (top margin, bottom margin, hide quote + weather details, hide the whole weather block)
_FIT_LEVELS = ((60, 28, False, False), (52, 18, True, False), (52, 10, True, True))
_FIT_HYSTERESIS = 8     # px of extra room a richer level needs before it comes back while the window grows
_NAME_W = 130
_TIME_W = 70
_TAG_W = 70
_FILTERS = (
    ("people", FIF.PERSON),
    ("newsletters", FIF.NEWS),
    ("notifications", FIF.ALERT),
    ("all", FIF.MAIL_MULTIPLE),
)

def _background_paths() -> list:
    folders = [resource_path("graphic/backgrounds"), str(USER_WALLPAPER_DIR)]
    paths = []
    for folder in folders:
        if os.path.isdir(folder):
            paths += [os.path.join(folder, n) for n in sorted(os.listdir(folder))
                      if n.lower().endswith(_IMAGE_EXT)]
    return paths


def _load_wallpaper(path: str) -> QPixmap:
    """The picture, decoded no bigger than the largest screen needs: a 4K photo on a Full HD screen is decoded
    at a fraction of the cost (the decoder shrinks it while reading) and the UI does not stall."""
    reader = QImageReader(path)
    size = reader.size()
    screens = QGuiApplication.screens()
    if size.isValid() and screens:
        need_w = max(int(s.size().width() * s.devicePixelRatio()) for s in screens)
        need_h = max(int(s.size().height() * s.devicePixelRatio()) for s in screens)
        scale = max(need_w / size.width(), need_h / size.height())
        if scale < 1:
            reader.setScaledSize(QSize(max(1, round(size.width() * scale)), max(1, round(size.height() * scale))))
    image = reader.read()
    return QPixmap.fromImage(image) if not image.isNull() else QPixmap(path)


def _cover(pix: QPixmap, w: int, h: int, fast: bool = False) -> QPixmap:
    if pix.isNull() or w <= 0 or h <= 0:
        return QPixmap()
    mode = Qt.FastTransformation if fast else Qt.SmoothTransformation
    scaled = pix.scaled(w, h, Qt.KeepAspectRatioByExpanding, mode)
    return scaled.copy((scaled.width() - w) // 2, (scaled.height() - h) // 2, w, h)


def _initials(name: str) -> str:
    words = [] if "@" in name else re.findall(r"[^\W_]+", name)
    return "".join(w[0] for w in words[:2]).upper() if len(words) > 1 else name[:1].upper()


def avatar(name: str, size: int = 22) -> QPixmap:
    colors = ("#e57373", "#64b5f6", "#81c784", "#ffb74d", "#ba68c8", "#4db6ac")
    pix = QPixmap(size * 2, size * 2)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(colors[sum(map(ord, name)) % len(colors)]))
    p.setPen(Qt.NoPen)
    p.drawEllipse(0, 0, size * 2, size * 2)
    p.setPen(QColor("white"))
    letters = _initials(name) if size >= 32 else name[:1].upper()
    f = p.font()
    f.setBold(True)
    f.setPixelSize(round(size * (0.8 if len(letters) > 1 else 1.0)))
    p.setFont(f)
    p.drawText(pix.rect(), Qt.AlignCenter, letters)
    p.end()
    pix.setDevicePixelRatio(2)
    return pix


def row_auth(row) -> int:
    """1 verified, 0 not verified, -1 unknown (see sync._authenticated) for a message row."""
    try:
        return int(row["auth"])
    except (KeyError, IndexError, TypeError, ValueError):
        return -1


def avatar_for(name: str, address: str, size: int = 22, auth: int = -1) -> QPixmap:
    return sender_icons.icon_pixmap(address, size, auth) or avatar(name or "?", size)


_ACCOUNT_COLORS = ("#e57373", "#64b5f6", "#81c784", "#ffb74d", "#ba68c8", "#4db6ac")


def account_color(email: str) -> str:
    return _ACCOUNT_COLORS[sum(map(ord, email.lower())) % len(_ACCOUNT_COLORS)]


_QUOTE_W = 640


def _format_time(ts: int) -> str:
    if not ts:
        return ""
    loc = QLocale(current_lang())
    dt = QDateTime.fromSecsSinceEpoch(ts)
    today = QDate.currentDate()
    if dt.date() == today:
        return loc.toString(dt.time(), QLocale.ShortFormat)
    return loc.toString(dt.date(), "d MMM" if dt.date().year() == today.year() else "d MMM yyyy")


_QUOTE_MARKS = {"en": ("“", "”"), "pl": ("„", "”"), "fr": ("« ", " »"), "de": ("„", "“"), "es": ("«", "»")}


class Elided(QLabel):
    def __init__(self, text: str = ""):
        super().__init__()
        self._full = text
        self.setMinimumWidth(0)
        self._apply()

    def set_full(self, text: str):
        self._full = text
        attach_fluent_tip(self, text, width=360 if len(text) > 50 else 0)
        self._apply()

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 4, super().sizeHint().height())

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply()

    def _apply(self):
        self.setText(self.fontMetrics().elidedText(self._full, Qt.ElideRight, max(0, self.width())))


class _MailRow(QFrame):
    clicked = Signal()
    delete_clicked = Signal()

    def __init__(self, sender: str, subject: str, unread: bool, address: str = "", account: str = "", ts: int = 0,
                 auth: int = -1):
        super().__init__()
        self.setFixedHeight(_ROW_H)
        self.setCursor(Qt.PointingHandCursor)
        self._hover = False
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 0, 8, 0)
        lay.setSpacing(10)

        ava = QLabel()
        ava.setPixmap(avatar_for(sender, address, 26, auth))
        ava.setFixedSize(28, 28)
        ava.setAlignment(Qt.AlignCenter)
        ava.setStyleSheet("background: transparent;")
        lay.addWidget(ava)

        weight = "700" if unread else "500"
        name = Elided(sender)
        name.setFixedWidth(_NAME_W)
        name.setStyleSheet(f"color: white; font-size: 9.5pt; font-weight: {weight}; background: transparent;")
        lay.addWidget(name)

        alpha = "1.0" if unread else "0.85"
        subj = Elided(subject or T("reader_no_subject"))
        subj.setStyleSheet(f"color: rgba(255,255,255,{alpha}); font-size: 9.5pt; font-weight: {weight}; background: transparent;")
        lay.addWidget(subj, 1)

        stamp = QLabel(_format_time(ts))
        stamp.setFixedWidth(_TIME_W)
        stamp.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        stamp.setStyleSheet("color: rgba(255,255,255,0.75); font-size: 8.5pt; background: transparent;")
        lay.addWidget(stamp)

        if account:
            lay.addSpacing(6)
            mine = account_avatar(account, ACCOUNT_AVATAR)
            if mine is not None:
                tag = QLabel()
                tag.setPixmap(mine)
                tag.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                tag.setStyleSheet("background: transparent;")
            else:
                tag = Elided(account.partition("@")[0])
                tag.setStyleSheet(
                    f"color: {account_color(account)}; font-size: 8.5pt; font-weight: 600; background: transparent;")
            tag.setFixedWidth(ACCOUNT_AVATAR + 2 if mine is not None else _TAG_W)
            attach_fluent_tip(tag, account)
            lay.addWidget(tag)

        dot = QLabel()
        dot.setFixedSize(8, 8)
        if unread:
            dot.setStyleSheet(f"background: {DARK['accent']}; border-radius: 4px;")
        else:
            dot.setStyleSheet("background: transparent;")
        lay.addWidget(dot)

        # The slot is always reserved, so rows don't shift when the bin appears on hover.
        self._del = QPushButton()
        self._del.setFixedSize(26, 26)
        self._del.setIconSize(QSize(15, 15))
        self._del.setIcon(colored_svg_icon(FIF.DELETE, QColor("#ff5a5f"), sizes=(16,)))
        self._del.setCursor(Qt.PointingHandCursor)
        self._del.setFocusPolicy(Qt.NoFocus)
        self._del.setStyleSheet(
            "QPushButton { background: transparent; border: none; border-radius: 13px; }"
            "QPushButton:hover { background: rgba(255,90,95,0.22); }")
        policy = self._del.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self._del.setSizePolicy(policy)
        attach_fluent_tip(self._del, T("mail_delete"))
        self._del.clicked.connect(self.delete_clicked)
        self._del.setVisible(False)
        lay.addWidget(self._del)

    def enterEvent(self, e):
        super().enterEvent(e)
        self._hover = True
        self._del.setVisible(True)
        self.update()

    def leaveEvent(self, e):
        super().leaveEvent(e)
        self._hover = False
        self._del.setVisible(False)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(255, 255, 255, 46), 1))
        p.setBrush(QColor(16, 22, 36, 190 if self._hover else 160))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()


class _CircleButton(QPushButton):
    def __init__(self, icon, tip: str):
        super().__init__()
        self.setFixedSize(36, 36)
        self.setCursor(Qt.PointingHandCursor)
        self._icon = QIcon(colored_svg_icon(icon, QColor("white"), sizes=(16,)))
        self._icon_auto = QIcon(colored_svg_icon(icon, QColor("#ff4d4d"), sizes=(16,)))
        self._auto = False
        self._hover = False
        self._on = False
        attach_fluent_tip(self, tip)

    def set_on(self, on: bool, auto: bool = False):
        auto = on and auto
        if on != self._on or auto != self._auto:
            self._on, self._auto = on, auto
            self.update()

    def enterEvent(self, e):
        super().enterEvent(e)
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        super().leaveEvent(e)
        self._hover = False
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(255, 255, 255, 190 if self._on else 95), 1))
        p.setBrush(QColor(255, 255, 255, 120 if self._on else (70 if self._hover else 38)))
        p.drawEllipse(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5))
        (self._icon_auto if self._auto else self._icon).paint(p, QRect(10, 10, 16, 16))


class _PillButton(QPushButton):
    """A rounded, semi-transparent button drawn by hand so its edge stays smooth."""

    def __init__(self, text: str, fill: QColor, hover_fill: QColor, weight=QFont.Normal,
                 on_fill: QColor = None):
        super().__init__(text)
        self._on_fill = on_fill or hover_fill
        self._on = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(34)
        font = self.font()
        font.setPointSizeF(10)
        font.setWeight(weight)
        self.setFont(font)
        self._fill, self._hover_fill, self._hover = fill, hover_fill, False

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + 52, 34)

    def set_on(self, on: bool):
        self._on = on
        self.update()

    def enterEvent(self, e):
        super().enterEvent(e)
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        super().leaveEvent(e)
        self._hover = False
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(255, 255, 255, 170 if self._on else 70), 1))
        p.setBrush(self._on_fill if self._on else self._hover_fill if self._hover else self._fill)
        p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        p.setPen(QColor("white"))
        p.setFont(self.font())
        p.drawText(self.rect(), Qt.AlignCenter, self.text())


class _SnapScroll(QScrollArea):
    """Scrolls the mail list by whole rows, so a capsule is never left cut in half."""

    def __init__(self):
        super().__init__()
        self._acc = 0
        bar = self.verticalScrollBar()
        bar.setSingleStep(_STEP)
        bar.sliderReleased.connect(lambda: self._go(bar.value()))
        self._glide = SmoothWheel(self, wheel=False)

    def _go(self, value):
        bar = self.verticalScrollBar()
        self._glide.glide_to(max(0, min(bar.maximum(), round(value / _STEP) * _STEP)))

    def wheelEvent(self, e):
        bar = self.verticalScrollBar()
        if bar.maximum() <= 0:
            e.ignore()
            return
        dy = e.angleDelta().y()
        if self._acc * dy < 0:
            self._acc = 0
        self._acc += dy
        steps = int(self._acc / 120)
        if steps:
            self._acc -= steps * 120
            base = bar.value() if self._glide.target is None else self._glide.target
            self._go(base - steps * _STEP)
        e.accept()


_BLANK_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"/>'


class _WeatherIcon(QSvgWidget):
    """An animated weather picture. It moves only while it can be seen: for a hidden page, a window hidden in the tray
    or a minimised one the animation is stopped, so the program is not woken up 30 times a second. The last picture
    stays where it is (as a still image), so nothing blinks when the window comes back."""

    def __init__(self, kind: str, size: int, parent=None):
        super().__init__(parent)
        self._kind = kind       # what should be shown
        self._live = None       # what is running now ("" = nothing is running)
        self._frozen = None     # the still image shown while the animation is stopped
        self.setFixedSize(size, size)
        self.sync()

    def set_kind(self, kind: str):
        self._kind = kind
        if not kind:
            self._frozen = None     # nothing to show any more: not even the still picture
        self.sync()

    def setText(self, _text: str):          # "nothing to show": the same call the text labels of the block get
        self.set_kind("")

    def sync(self):
        window = self.window()
        can_see = self.isVisible() and not (window is not None and window.isMinimized())
        live = self._kind if can_see else ""
        if live == self._live:
            return
        if live:
            self._frozen = None
        else:       # stopping: the picture that is on screen now stays (unless there is nothing to show)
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


class _IconRow(QWidget):
    """A line of text with small animated weather pictures between the words."""

    def __init__(self, style: str, icon_px: int, parent=None):
        super().__init__(parent)
        self._style, self._icon_px = style, icon_px
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(5)

    def set_parts(self, parts: list):
        """`parts`: texts, and ("icon", kind) for a picture."""
        while self._lay.count():
            widget = self._lay.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        for part in parts:
            if isinstance(part, tuple):
                label = _WeatherIcon(part[1], self._icon_px)
            else:
                label = QLabel(part)
                label.setStyleSheet(self._style)
            self._lay.addWidget(label, 0, Qt.AlignVCenter)
        self._lay.addStretch(1)

    def setText(self, text: str):
        self.set_parts([text])


class HomePage(QWidget):
    _watched_window = None

    backdrop_dark = Signal(bool)
    unread_toggled = Signal(bool)
    mark_all_read = Signal()
    compose = Signal()
    focus_toggled = Signal()
    filter_changed = Signal(str)
    open_message = Signal(str, int)
    delete_message = Signal(str, int)

    def __init__(self, parent=None, filter_key: str = "people"):
        super().__init__(parent)
        self.setObjectName("mainWidget")

        self._rows_data, self._rows_multi, self._rows_built = [], False, 0
        self._shown_key = None
        self._paths = []
        self._path = ""
        self._dark_backdrop = True
        self._random = True
        self._paused = False
        self._read_wallpaper_settings(load_settings())
        self._cur_src = QPixmap()
        self._prev_src = QPixmap()
        self._cur = QPixmap()
        self._prev = QPixmap()
        self._fade = 1.0
        self._anim = QPropertyAnimation(self, b"fade", self)
        self._anim.setDuration(_FADE_MS)
        self._anim.setEasingCurve(QEasingCurve.InOutQuad)

        self._filter = filter_key if filter_key in dict(_FILTERS) else "people"
        self._focus = False
        self._unread_only = False
        self._greeting = ""
        self._name = ""
        self._weather_key = None        # (city, unit) the data on screen was asked for
        self._weather_ts = 0.0
        self._weather_data = None       # last good answer for that key; stays on screen when a refresh fails
        self._weather_forecast = False
        self._fetcher = None
        self._stale = False
        self._bg_due = False
        self._build()
        self._set_background(self._start_path(), animate=False)

        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(_RESIZE_SETTLE_MS)
        self._settle.timeout.connect(self._rescale)

        self._clock = QTimer(self)
        self._clock.setSingleShot(True)
        self._clock.timeout.connect(self._refresh_clock)
        self._refresh_clock()

        self._rotate = QTimer(self)
        self._rotate.timeout.connect(self._rotate_background)
        self._sync_rotation()

        self._last = None
        self._redraw = QTimer(self)
        self._redraw.setSingleShot(True)
        self._redraw.setInterval(400)
        self._redraw.timeout.connect(lambda: self._last and self.set_data(*self._last))
        sender_icons.hub.changed.connect(self._icons_changed)

    def minimumSizeHint(self):
        # The size limit of the window belongs to the main window (MIN_WINDOW_SIZE); a page that reports
        # its content's height here would stop the window from shrinking back after it was stretched.
        return QSize(0, 0)

    @property
    def filter_key(self) -> str:
        return "people" if self._focus else self._filter

    @property
    def unread_only(self) -> bool:
        return self._unread_only

    def _toggle_unread(self):
        self._unread_only = not self._unread_only
        self._unread_btn.set_on(self._unread_only)
        self.unread_toggled.emit(self._unread_only)

    def set_focus(self, on: bool, auto: bool = False):
        self._focus_btn.set_on(on, auto)
        if on == self._focus:
            return
        self._focus = on
        self._filter_btn.setVisible(not on)
        if self._last:
            self.set_data(*self._last)

    def _get_fade(self) -> float:
        return self._fade

    def _set_fade(self, value: float):
        self._fade = value
        self.update()

    fade = Property(float, _get_fade, _set_fade)

    def _rotate_background(self):
        if self._daily and load_settings().get("wallpaper_day") == date.today().isoformat():
            return
        if self.isVisible():
            if getattr(self.window(), "_in_sizemove", False):   # the window is being dragged: not now
                QTimer.singleShot(1000, self._rotate_background)
                return
            self._set_background(self._pick_path(), animate=True)
        else:
            self._bg_due = True

    def _pick_path(self, current=None) -> str:
        if not self._paths:
            return ""
        current = self._path if current is None else current
        if self._random:
            return random.choice([p for p in self._paths if p != current] or self._paths)
        try:
            index = self._paths.index(current)
        except ValueError:
            index = -1
        return self._paths[(index + 1) % len(self._paths)]

    def _start_path(self) -> str:
        settings = load_settings()
        last = next((p for p in self._paths if os.path.basename(p) == settings.get("wallpaper_last")), "")
        if self._daily and last and settings.get("wallpaper_day") == date.today().isoformat():
            return last
        return self._pick_path(last)

    def _read_wallpaper_settings(self, settings: dict):
        self._paths = _background_paths()
        self._random = setting_flag(settings, "wallpaper_random", True)
        self._paused = setting_flag(settings, "wallpaper_paused", False)
        minutes = wallpaper_minutes(settings)
        self._daily = minutes == 1440
        self._interval_ms = 3_600_000 if self._daily else minutes * 60_000

    def _sync_rotation(self):
        if self._paused or len(self._paths) < 2 or not self._interval_ms:
            self._rotate.stop()
            self._bg_due = False
        elif not self._rotate.isActive() or self._rotate.interval() != self._interval_ms:
            self._rotate.start(self._interval_ms)
        self._update_play_btn()

    def _toggle_wallpaper(self):
        self._paused = not self._paused
        fresh = load_settings()
        fresh["wallpaper_paused"] = self._paused
        save_settings(fresh)
        self._sync_rotation()

    def _update_play_btn(self):
        icon = FIF.PLAY if self._paused else FIF.PAUSE
        self._play_btn.setIcon(colored_svg_icon(icon, QColor(255, 255, 255, 190), sizes=(16,)))
        attach_fluent_tip(self._play_btn, T("home_wallpaper_play" if self._paused else "home_wallpaper_pause"))

    def _set_background(self, path: str, animate: bool):
        if not path or path == self._path:
            return
        self._path = path
        fresh = load_settings()
        fresh["wallpaper_last"] = os.path.basename(path)
        fresh["wallpaper_day"] = date.today().isoformat()
        save_settings(fresh)
        self._prev_src, self._cur_src = self._cur_src, _load_wallpaper(path)
        self._prev = self._cur      # already scaled to the window: no need to scale the old picture again
        self._cur = _cover(self._cur_src, self.width(), self.height())
        self._update_backdrop()
        self.update()
        if animate and not self._prev.isNull():
            self._anim.stop()
            self._anim.setStartValue(0.0)
            self._anim.setEndValue(1.0)
            self._anim.start()
        else:
            self._set_fade(1.0)

    def _rescale(self, fast: bool = False):
        self._cur = _cover(self._cur_src, self.width(), self.height(), fast)
        self._prev = _cover(self._prev_src, self.width(), self.height(), fast)
        self._update_backdrop()
        self.update()

    def is_backdrop_dark(self) -> bool:
        return self._dark_backdrop

    def _update_backdrop(self):
        if self._cur.isNull():
            return
        corner = self._cur.copy(max(0, self._cur.width() - 150), 0, 150, 40)
        c = corner.toImage().scaled(1, 1, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).pixelColor(0, 0)
        dark = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue() < 140
        if dark != self._dark_backdrop:
            self._dark_backdrop = dark
            self.backdrop_dark.emit(dark)

    def _apply_extras(self):
        quote = self._quote_on and not self._compact
        # The caption stands in for the quote only when the quotes are switched off; a window that is just
        # too short for the quote gets nothing in its place.
        self._title.setVisible(not self._quote_on)
        self._quote_box.setVisible(quote)
        self._author.setVisible(quote)
        has = self._weather_has
        detail = self._detail_wanted if has else True
        days = self._days_wanted if has else self._weather_forecast
        self._weather_detail.setVisible(self._weather_wanted and detail and not self._compact)
        self._weather_days.setVisible(self._weather_wanted and days and not self._compact)
        self._weather_box.setVisible(self._weather_wanted and not self._tiny)

    def _set_weather_shown(self, on: bool):
        """Whether there is any weather to show at all (the block is still hidden when the window is too short)."""
        if on == self._weather_has:
            return
        self._weather_has = on
        if not on:
            for label in (self._weather_icon, self._weather_lbl, self._weather_detail, self._weather_days):
                label.setText("\u00a0")
        self._apply_extras()
        QTimer.singleShot(0, self._fit_height)

    def _set_level(self, index: int):
        top, bottom, compact, tiny = _FIT_LEVELS[index]
        self._compact, self._tiny = compact, tiny
        self._apply_extras()
        self._root.setContentsMargins(_SIDE_MARGIN, top, _SIDE_MARGIN, bottom)
        # Hiding a widget does not reset the cached sizes of the layouts nested above it at once,
        # so without this a level is judged by the previous level's numbers.
        for lay in self._fit_layouts:
            lay.invalidate()
        self._root.activate()
        return self._root.minimumSize().height()

    def _fit_height(self):
        """Picks the richest level that fits the page and remembers where its limits are, so that
        resizing inside one level costs nothing (see _fit_if_needed)."""
        if self._fitting:
            return
        self._fitting = True
        try:
            needs = {}
            chosen = len(_FIT_LEVELS) - 1
            for index in range(len(_FIT_LEVELS)):
                needs[index] = self._set_level(index)
                if needs[index] <= self.height():
                    chosen = index
                    break
            self._level = chosen
            self._level_need = needs[chosen]
            self._richer_need = needs.get(chosen - 1)       # None at the richest level
        finally:
            self._fitting = False

    def _fit_if_needed(self):
        height = self.height()
        if height < self._level_need or (
                self._richer_need is not None and height >= self._richer_need + _FIT_HYSTERESIS):
            self._fit_height()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._rescale(fast=True)
        self._settle.start()
        self._fit_widths()
        self._place_play_btn()
        self._fit_if_needed()

    def _place_play_btn(self):
        self._play_btn.move(self.width() - self._play_btn.width() - 16,
                            self.height() - self._play_btn.height() - 14)
        self._play_btn.raise_()

    def wallpaper_button(self):
        return self._play_btn

    def _fit_rows(self, *_):
        # Keep the capsules in the same place whether or not the scrollbar is shown.
        bar = self._scroll.verticalScrollBar()
        self._rows_lay.setContentsMargins(
            _ROWS_PAD, 0, _ROWS_PAD - (_BAR_W if bar.maximum() > 0 else 0), 0)

    def _fit_widths(self):
        avail = max(240, self.width() - 2 * _SIDE_MARGIN)
        self._scroll.setFixedWidth(min(_ROWS_W + 2 * _ROWS_PAD, avail))
        self._list_area.setFixedWidth(self._scroll.width())
        self._empty_lbl.setFixedWidth(min(_ROWS_W, avail))
        width = min(_QUOTE_W, avail)
        self._quote.setFixedWidth(width)
        self._quote.ensurePolished()
        height = self._quote.heightForWidth(width)
        if height > 0:
            self._quote_box.setFixedSize(width, height)
            self._quote.setGeometry(0, 0, width, height)

    def paintEvent(self, e):
        p = QPainter(self)
        if self._cur.isNull():
            g = QLinearGradient(0, 0, 0, self.height())
            g.setColorAt(0, QColor("#1d2840"))
            g.setColorAt(1, QColor("#0e1424"))
            p.fillRect(self.rect(), g)
        else:
            if not self._prev.isNull() and self._fade < 1.0:
                p.drawPixmap(0, 0, self._prev)
            p.setOpacity(self._fade)
            p.drawPixmap(0, 0, self._cur)
            p.setOpacity(1.0)
        shade = QLinearGradient(0, 0, 0, self.height())
        shade.setColorAt(0.0, QColor(0, 0, 0, 90))
        shade.setColorAt(0.5, QColor(0, 0, 0, 40))
        shade.setColorAt(1.0, QColor(0, 0, 0, 130))
        p.fillRect(self.rect(), shade)

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(_SIDE_MARGIN, 60, _SIDE_MARGIN, 28)
        root.setSpacing(0)
        self._root = root
        # The window's minimum size is set by the main window; the layout must not raise it by itself,
        # otherwise a page that is a few pixels too tall for it could never get back to the original size.
        root.setSizeConstraint(QLayout.SetNoConstraint)
        self._compact = False
        self._tiny = False
        self._weather_has = False
        self._weather_wanted = False
        self._weather_missing = None
        self._level = 0
        self._level_need = 10 ** 6      # forces the first fit
        self._richer_need = None
        self._fitting = False
        self._quote_on = True
        self._detail_wanted = False
        self._days_wanted = False

        top = QHBoxLayout()
        top.setSpacing(10)

        clock_col = QVBoxLayout()
        clock_col.setSpacing(0)
        self._date_lbl = QLabel()
        self._date_lbl.setStyleSheet("color: rgba(255,255,255,0.92); font-size: 15pt; font-weight: 500; background: transparent;")
        self._time_lbl = QLabel()
        self._time_lbl.setStyleSheet("color: white; font-size: 32pt; font-weight: 300; background: transparent;")
        clock_col.addWidget(self._date_lbl)
        clock_col.addWidget(self._time_lbl)
        self._weather_box = QWidget()
        self._weather_box.setStyleSheet("background: transparent;")
        box_lay = QVBoxLayout(self._weather_box)
        box_lay.setContentsMargins(0, 0, 0, 0)
        box_lay.setSpacing(0)
        weather_row = QWidget()
        weather_lay = QHBoxLayout(weather_row)
        weather_lay.setContentsMargins(0, 0, 0, 0)
        weather_lay.setSpacing(8)
        self._weather_icon = _WeatherIcon("", 60)
        self._weather_lbl = QLabel()
        self._weather_lbl.setStyleSheet(
            "color: rgba(255,255,255,0.92); font-size: 12pt; background: transparent;")
        weather_lay.addWidget(self._weather_icon)
        weather_lay.addWidget(self._weather_lbl)
        weather_lay.addStretch(1)
        box_lay.addWidget(weather_row)
        small = "color: rgba(255,255,255,0.82); font-size: 10pt; background: transparent;"
        self._weather_detail = _IconRow(small, 18, self)      # today's high / low and chance of rain
        self._weather_days = _IconRow(small, 34, self)        # the next three days (optional)
        for label in (self._weather_detail, self._weather_days):
            label.setVisible(False)
            box_lay.addWidget(label)
        for label in (self._weather_icon, self._weather_lbl, self._weather_detail, self._weather_days):
            label.setText("\u00a0")
        self._weather_box.setVisible(False)
        clock_col.addWidget(self._weather_box)
        top.addLayout(clock_col)
        top.addStretch(1)
        self._fit_layouts = [clock_col, box_lay, top]

        self._filter_btn = QPushButton()
        self._filter_btn.setCursor(Qt.PointingHandCursor)
        self._filter_btn.setStyleSheet(
            "QPushButton { color: white; background: transparent; border: 1px solid transparent; font-size: 9.5pt; padding: 6px 10px; }"
            "QPushButton:hover { background: rgba(255,255,255,0.12); border-radius: 8px; }"
        )
        self._filter_btn.clicked.connect(self._open_filter_menu)
        top.addWidget(self._filter_btn)

        self._focus_btn = _CircleButton(FIF.BRIGHTNESS, T("nav_focus"))
        self._focus_btn.clicked.connect(self.focus_toggled)
        top.addWidget(self._focus_btn)

        compose = _CircleButton(FIF.EDIT, T("mail_new"))
        compose.clicked.connect(self.compose)
        top.addWidget(compose)
        root.addLayout(top)

        root.addStretch(2)

        self._hero = QWidget()
        self._hero.setStyleSheet("background: transparent;")
        hero_lay = QVBoxLayout(self._hero)
        hero_lay.setContentsMargins(0, 0, 0, 0)
        hero_lay.setSpacing(0)

        self._hello = QLabel(T("home_hello"))
        self._hello.setAlignment(Qt.AlignCenter)
        self._hello.setStyleSheet("color: white; font-size: 30pt; font-weight: 700; background: transparent;")
        hero_lay.addWidget(self._hello)
        hero_lay.addSpacing(8)
        self._title = QLabel(T("home_inbox_title"))
        self._title.setAlignment(Qt.AlignCenter)
        self._title.setStyleSheet(
            "color: rgba(255,255,255,0.92); font-size: 20pt; font-weight: 300; background: transparent;")
        hero_lay.addWidget(self._title)
        hero_lay.addSpacing(16)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)
        self._unread_btn = _PillButton(T("home_btn_unread"), QColor(255, 255, 255, 71), QColor(255, 255, 255, 97),
                                       on_fill=QColor(255, 255, 255, 140))
        self._unread_btn.clicked.connect(self._toggle_unread)
        buttons.addWidget(self._unread_btn)
        buttons.addStretch(1)
        hero_lay.addLayout(buttons)
        hero_lay.addSpacing(34)

        self._summary_lbl = QLabel("\u00a0")
        self._summary_lbl.setAlignment(Qt.AlignCenter)
        self._summary_lbl.setStyleSheet("color: rgba(255,255,255,0.92); font-size: 9.5pt; background: transparent;")
        hero_lay.addWidget(self._summary_lbl)
        hero_lay.addSpacing(10)

        self._rows_box = QWidget()
        self._rows_box.setStyleSheet("background: transparent;")
        self._rows_lay = QVBoxLayout(self._rows_box)
        self._rows_lay.setContentsMargins(0, 0, 0, 0)
        self._rows_lay.setSpacing(_ROW_GAP)
        # Stands in for the rows not built yet, so the scroll range (and the thumb) stays the same
        # while they are added; see _add_rows.
        self._tail = QWidget()
        self._tail.setStyleSheet("background: transparent;")
        self._tail.setVisible(False)
        self._rows_lay.addWidget(self._tail)
        self._rows_lay.addStretch(1)

        self._scroll = _SnapScroll()
        self._scroll.setWidget(self._rows_box)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setFixedWidth(_ROWS_W + 2 * _ROWS_PAD)
        self._scroll.viewport().setAutoFillBackground(False)
        self._scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollBar:vertical { background: rgba(255,255,255,0.10); width: 10px; margin: 0; border-radius: 5px; }"
            "QScrollBar::handle:vertical { background: rgba(255,255,255,0.55); border-radius: 3px; margin: 2px; min-height: 28px; }"
            "QScrollBar::handle:vertical:hover { background: rgba(255,255,255,0.80); }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
        )
        self._scroll.setVisible(False)
        self._scroll.verticalScrollBar().rangeChanged.connect(self._fit_rows)
        self._scroll.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self._fit_rows()

        self._empty_lbl = QLabel(T("home_all_read"))
        self._empty_lbl.setAlignment(Qt.AlignCenter)
        self._empty_lbl.setFixedHeight(56)
        self._empty_lbl.setStyleSheet(
            "color: white; font-size: 12pt; background: rgba(16,22,36,0.63); border-radius: 14px;")
        self._empty_lbl.setVisible(False)

        self._mark_all = QPushButton(T("home_mark_all"))
        self._mark_all.setCursor(Qt.PointingHandCursor)
        self._mark_all.setStyleSheet(
            "QPushButton { color: rgba(255,255,255,0.92); background: transparent; border: none;"
            " font-size: 9.5pt; padding: 5px 12px; }"
            "QPushButton:hover { color: white; background: rgba(255,255,255,0.14); border-radius: 9px; }")
        self._mark_all.clicked.connect(self.mark_all_read)
        self._mark_all.setFixedHeight(_LINK_H)
        self._mark_all.setVisible(False)

        # Room for a full list plus the link, whatever is shown, so the saying below stays put.
        self._list_area = QWidget()
        self._list_area.setFixedHeight(_LIST_FULL_H + 4 + _LINK_H)
        area = QVBoxLayout(self._list_area)
        area.setContentsMargins(0, 0, 0, 0)
        area.setSpacing(0)
        area.addWidget(self._scroll, 0, Qt.AlignHCenter)
        area.addWidget(self._empty_lbl, 0, Qt.AlignHCenter)
        area.addSpacing(4)
        area.addWidget(self._mark_all, 0, Qt.AlignHCenter)
        area.addStretch(1)
        hero_lay.addWidget(self._list_area, 0, Qt.AlignHCenter)
        hero_lay.addSpacing(10)

        # A word-wrapped QLabel makes every layout above it, up to the window itself, "height depends on width"
        # while it is visible, and a window like that cannot be shrunk freely. The label therefore lives in a
        # plain box of fixed size that _fit_widths keeps in step with the text.
        self._quote_box = QWidget()
        self._quote_box.setFixedSize(_QUOTE_W, 60)
        self._quote = QLabel(self._quote_box)
        self._quote.setWordWrap(True)
        self._quote.setAlignment(Qt.AlignCenter)
        self._quote.setFixedWidth(_QUOTE_W)
        hero_lay.addWidget(self._quote_box, 0, Qt.AlignHCenter)
        hero_lay.addSpacing(6)
        self._author = QLabel()
        self._author.setAlignment(Qt.AlignCenter)
        self._author.setStyleSheet("color: rgba(255,255,255,0.8); font-size: 10pt; background: transparent;")
        hero_lay.addWidget(self._author)
        hero_lay.addStretch(1)

        root.addWidget(self._hero)
        self._fit_layouts += [hero_lay, self._root]

        root.addStretch(3)
        self._refresh_filter_text()

        self._play_btn = QPushButton(self)
        self._play_btn.setFixedSize(30, 30)
        self._play_btn.setIconSize(QSize(16, 16))
        self._play_btn.setCursor(Qt.PointingHandCursor)
        self._play_btn.setFocusPolicy(Qt.NoFocus)
        self._play_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; border-radius: 15px; }"
            "QPushButton:hover { background: rgba(255,255,255,0.16); }")
        self._play_btn.clicked.connect(self._toggle_wallpaper)
        self._place_play_btn()

    def showEvent(self, e):
        super().showEvent(e)
        window = self.window()
        if window is not self._watched_window:      # a minimised window stops the weather pictures
            self._watched_window = window
            window.installEventFilter(self)
        self._apply_settings()
        if self._bg_due:
            self._bg_due = False
            self._set_background(self._pick_path(), animate=False)
        if self._stale and self._last:
            self.set_data(*self._last)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.WindowStateChange and obj is self._watched_window:
            for icon in self.findChildren(_WeatherIcon):
                icon.sync()
        return super().eventFilter(obj, event)

    def settled(self) -> bool:
        """Nothing is still being fetched for this page (the weather), so it can be shown complete."""
        f = self._fetcher
        return not (f is not None and shiboken6.isValid(f) and f.isRunning())

    def _refresh_clock(self):
        loc = QLocale(current_lang())
        today = loc.toString(QDate.currentDate(), "dddd, d MMMM")
        self._date_lbl.setText(today[:1].upper() + today[1:])
        now = QTime.currentTime()
        self._time_lbl.setText(loc.toString(now, QLocale.ShortFormat))
        self._update_hello()
        if self.isVisible():
            self._refresh_weather()
        self._clock.start(60_000 - now.second() * 1000 - now.msec() + 50)

    def _update_hello(self):
        hour = QTime.currentTime().hour()
        greeting = self._greeting or (T("home_hello_morning") if 5 <= hour < 12
                                      else T("home_hello_evening") if 18 <= hour < 22 else T("home_hello"))
        greeting = greeting.strip().lstrip("¡").rstrip(" !")
        self._hello.setText(T("home_with_name", greeting=greeting, name=self._name) if self._name
                            else T("home_greeting_only", greeting=greeting))

    def _apply_settings(self):
        settings = load_settings()
        self._read_wallpaper_settings(settings)
        self._sync_rotation()
        if not self._path and self._paths:
            self._set_background(self._start_path(), animate=False)
        self._greeting = str(settings.get("home_greeting") or "").strip()
        self._name = str(settings.get("home_name") or "").strip()
        self._update_hello()
        self._show_quote(setting_flag(settings, "home_quotes", True))
        self._refresh_weather(settings)

    def _show_quote(self, on: bool):
        self._quote_on = on
        self._apply_extras()
        QTimer.singleShot(0, self._fit_height)       # the quote changes how much room the page needs
        if not on:
            self._title.setText(T("home_inbox_title"))
            return
        text, author = quotes.today(current_lang())
        opening, closing = _QUOTE_MARKS.get(current_lang(), ("“", "”"))
        self._quote.setText(f"{opening}{text}{closing}")
        self._quote.setStyleSheet(
            "color: rgba(255,255,255,0.95); font-size: 15pt; font-weight: 300; font-style: italic;"
            " background: transparent;")
        self._author.setText(f"— {author}")
        self._fit_widths()

    def _refresh_weather(self, settings: dict = None):
        """Called when the page is shown and every minute while it is: fetches the weather when the city or unit
        changed or the data is older than 15 minutes, otherwise just redraws it (the forecast switch)."""
        settings = settings if settings is not None else load_settings()
        city = str(settings.get("weather_city") or "").strip()
        self._weather_forecast = setting_flag(settings, "weather_forecast", False)
        key = (city, "F" if setting_flag(settings, "weather_fahrenheit", False) else "C")
        wanted = bool(setting_flag(settings, "weather_on", False) and city and key != self._weather_missing)
        if wanted != self._weather_wanted:
            self._weather_wanted = wanted
            self._apply_extras()
            self._fit_height()
        if not (setting_flag(settings, "weather_on", False) and city):
            self._weather_key = self._weather_data = None
            self._set_weather_shown(False)
            return
        if key != self._weather_key:
            self._weather_data = None           # another city or unit: what is shown would be wrong
            self._set_weather_shown(False)
            self._fetch_weather(settings, key)
        elif time.time() - self._weather_ts > _WEATHER_EVERY:
            self._fetch_weather(settings, key)
        else:
            self._show_weather()

    def _fetch_weather(self, settings: dict, key: tuple):
        if self._fetcher is not None and shiboken6.isValid(self._fetcher) and self._fetcher.isRunning():
            return
        city, unit = key
        self._weather_key = key
        self._weather_ts = time.time()
        cached = settings.get("weather_geo2_for") == city
        self._fetcher = weather.WeatherFetcher(
            city, current_lang(), settings.get("weather_lat") if cached else None,
            settings.get("weather_lon") if cached else None, str(settings.get("weather_place") or ""), unit, self)
        self._fetcher.done.connect(lambda data, k=key: self._on_weather(k, data))
        self._fetcher.finished.connect(self._fetcher.deleteLater)
        register_qthread(self._fetcher)
        self._fetcher.start()

    def _on_weather(self, key: tuple, data):
        if key != self._weather_key:
            return
        if not data:
            # No network or a server error: what is on the screen stays, and the next try comes in 2 minutes.
            self._weather_ts = time.time() - _WEATHER_EVERY + _WEATHER_RETRY
            return
        if data.get("missing"):                 # the city does not exist: asking again would not help
            self._weather_data = None
            self._weather_missing = key
            self._weather_wanted = False
            self._set_weather_shown(False)
            self._apply_extras()
            self._fit_height()
            return
        fresh = load_settings()
        fresh.update(weather_geo2_for=key[0], weather_lat=data["lat"], weather_lon=data["lon"],
                     weather_place=data["place"])
        save_settings(fresh)
        self._weather_data = data
        self._show_weather()

    def _show_weather(self):
        data = self._weather_data
        if not data:
            self._set_weather_shown(False)
            return
        self._weather_icon.set_kind(data["kind"])
        self._weather_lbl.setText(f"{data['temp']}°{data['unit']}  ·  {data['place']}")
        detail = []
        if data["hi"] is not None and data["lo"] is not None:
            detail.append(f"↑ {data['hi']}°  ↓ {data['lo']}°")
        if data["rain"] is not None:
            detail += ["·", ("icon", "drop"), f"{data['rain']}%"] if detail else [("icon", "drop"), f"{data['rain']}%"]
        self._weather_detail.set_parts(detail)
        self._detail_wanted = bool(detail)
        days = self._forecast_parts(data) if self._weather_forecast else []
        self._weather_days.set_parts(days)
        self._days_wanted = bool(days)
        self._weather_has = True
        self._apply_extras()
        QTimer.singleShot(0, self._fit_height)

    @staticmethod
    def _forecast_parts(data) -> list:
        loc = QLocale(current_lang())
        parts = []
        for iso, kind, high, low in data["days"]:
            day = QDate.fromString(str(iso), "yyyy-MM-dd")
            if not day.isValid():
                continue
            name = loc.dayName(day.dayOfWeek(), QLocale.ShortFormat).rstrip(".")
            if parts:
                parts.append("·")
            parts += [f"{name[:1].upper()}{name[1:]}", ("icon", kind), f"{high}°/{low}°"]
        return parts

    def _refresh_filter_text(self):
        self._filter_btn.setText(T('home_filter_' + self._filter))
        self._filter_btn.setIcon(colored_svg_icon(FIF.CHEVRON_DOWN_MED, QColor("white"), sizes=(12,)))
        self._filter_btn.setIconSize(QSize(12, 12))
        self._filter_btn.setLayoutDirection(Qt.RightToLeft)

    def _open_filter_menu(self):
        items = [(glyph, DARK["accent"], T("home_filter_" + key), lambda k=key: self.set_filter(k, emit=True))
                 for key, glyph in _FILTERS]
        menu = HOTSContextMenu(self._filter_btn, items, glass=True)
        self._filter_menu = menu
        menu.popup(self._filter_btn.mapToGlobal(self._filter_btn.rect().bottomLeft()))

    def set_filter(self, key: str, emit: bool = False):
        if key not in dict(_FILTERS):
            return
        self._filter = key
        self._refresh_filter_text()
        if emit:
            self.filter_changed.emit(key)

    def _icons_changed(self):
        # Sender or account pictures changed (also while this page is hidden): the rows must be rebuilt.
        self._shown_key = None
        self._redraw.start()

    def _add_rows(self, upto: int):
        end = min(upto, len(self._rows_data))
        for index in range(self._rows_built, end):
            uid, sender, subject, unread, email, address, ts, auth = self._rows_data[index]
            row = _MailRow(sender, subject, unread, address, email if self._rows_multi else "", ts, auth)
            row.clicked.connect(
                lambda e=email, u=uid: QTimer.singleShot(0, lambda: self.open_message.emit(e, u)))
            row.delete_clicked.connect(
                lambda e=email, u=uid: QTimer.singleShot(0, lambda: self.delete_message.emit(e, u)))
            self._rows_lay.insertWidget(index, row)
        self._rows_built = end
        left = len(self._rows_data) - end
        if left > 0:
            self._tail.setFixedHeight(left * _STEP - _ROW_GAP)
        self._tail.setVisible(left > 0)

    def _on_scroll(self, value: int):
        if self._rows_built < len(self._rows_data):
            self._add_rows(value // _STEP + _VISIBLE_ROWS + 6)

    def set_data(self, counts: tuple, rows: list, multi: bool = False):
        self._last = (counts, rows, multi)
        self._stale = not self.isVisible()
        if self._stale:
            return
        # Nothing changed (a sync that brought no news): keep the list untouched instead of rebuilding it.
        shown_key = (counts, tuple(rows), multi, self.filter_key, self._unread_only, self._focus, current_lang())
        if shown_key == self._shown_key:
            return
        self._shown_key = shown_key
        bar = self._scroll.verticalScrollBar()
        position = bar.value()
        self._scroll.setUpdatesEnabled(False)  # no repaint while the list is rebuilt, so it can't flash to the top
        while self._rows_lay.count() > 2:
            item = self._rows_lay.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        people, newsletters, notifications = counts
        unread = {"people": people, "newsletters": newsletters, "notifications": notifications}.get(
            self.filter_key, people + newsletters + notifications)
        self._unread_btn.setText(f"{T('home_btn_unread')} · {unread}" if unread else T("home_btn_unread"))
        self._summary_lbl.setText(
            T("home_summary_focus", people=people) if self._focus
            else T("home_summary", people=people, newsletters=newsletters, notifications=notifications))
        # Only the first rows are built; the rest are added while scrolling (see _on_scroll).
        self._rows_data, self._rows_multi, self._rows_built = rows, multi, 0
        self._add_rows(max(_ROW_BATCH, position // _STEP + _VISIBLE_ROWS + 3))
        shown = min(len(rows), _VISIBLE_ROWS)
        self._empty_lbl.setVisible(self._unread_only and not rows)
        self._mark_all.setVisible(self._unread_only and bool(rows))
        self._scroll.setVisible(shown > 0)
        self._scroll.setFixedHeight(shown * _ROW_H + max(shown - 1, 0) * _ROW_GAP)

        def _restore():
            bar.setValue(position)
            self._scroll.setUpdatesEnabled(True)
            # A shorter or hidden list leaves its old pixels on the page behind it (they were never
            # invalidated while updates were off), so the stale rows stayed until something else repainted.
            self.update()
        QTimer.singleShot(0, _restore)
