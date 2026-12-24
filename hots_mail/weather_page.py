import math
import os
import random
import time

import shiboken6
from PySide6.QtCore import QByteArray, QDate, QDateTime, QEvent, QLocale, QPoint, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import (
    QColor, QGuiApplication, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPalette, QPen, QPixmap,
    QRadialGradient,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QVBoxLayout, QWidget,
)

from . import weather, weather_icons
from .bg_tasks import register_qthread
from .constants import load_settings, setting_flag
from .frameless import TITLE_BAR_HEIGHT
from .i18n import T, current_lang
from .icons import FIF
from .weather_icon import WeatherIcon
from .widgets_qt import HOTSPage

_EVERY = 900
_RETRY = 120
_TILE_COLUMNS = 7

_GROUP = {"sun": "clear", "moon": "clear", "partly": "partly", "partly_night": "partly", "cloud": "cloud",
          "fog": "fog", "drizzle": "rain", "rain": "rain", "sleet": "sleet", "snow": "snow", "storm": "storm"}
_TEXT = {"sun": "wx_clear", "moon": "wx_clear", "partly": "wx_partly", "partly_night": "wx_partly", "cloud": "wx_cloud",
         "fog": "wx_fog", "drizzle": "wx_drizzle", "rain": "wx_rain", "sleet": "wx_sleet", "snow": "wx_snow",
         "storm": "wx_storm"}
_SKY = {
    "clear": ((36, 112, 204), (122, 196, 244)), "partly": ((58, 118, 184), (150, 184, 214)),
    "cloud": ((88, 104, 122), (152, 166, 180)), "fog": ((92, 104, 114), (150, 158, 166)),
    "rain": ((52, 68, 86), (104, 122, 138)), "sleet": ((72, 88, 106), (140, 152, 164)),
    "snow": ((96, 114, 134), (178, 194, 208)), "storm": ((30, 34, 52), (74, 78, 102)),
}
_NIGHT = (8, 12, 34)
_CLOUDS = {
    "partly": (3, 0.15, 0.24, 0.9, 0.04, 0.30), "cloud": (5, 0.18, 0.30, 0.85, 0.03, 0.34),
    "fog": (4, 0.30, 0.45, 0.4, 0.15, 0.50), "rain": (4, 0.20, 0.32, 0.9, 0.03, 0.25),
    "sleet": (4, 0.20, 0.32, 0.9, 0.03, 0.27), "snow": (3, 0.20, 0.30, 0.9, 0.03, 0.30),
    "storm": (4, 0.22, 0.34, 0.9, 0.03, 0.25),
}
_CLOUD_FILL = {
    "partly": ((255, 255, 255), (212, 226, 244)), "cloud": ((236, 241, 248), (176, 190, 210)),
    "fog": ((244, 246, 249), (204, 212, 222)), "rain": ((196, 207, 222), (128, 143, 164)),
    "sleet": ((208, 217, 229), (146, 160, 178)), "snow": ((246, 249, 253), (192, 205, 224)),
    "storm": ((136, 142, 166), (74, 80, 106)),
}
_CLOUD_VARIANTS = 4
_CLOUD_MAX_WIDTH = 380
_CLOUD_MASTERS: dict = {}
_CLOUD_SCALED: dict = {}

_WHITE = "color: white;"
_SOFT = "color: rgba(255,255,255,0.7);"
_CLEAR_BG = "background: transparent;"
_GLASS = "background: rgba(0,0,0,0.28); border: 1px solid rgba(255,255,255,0.14);"
_MENU = ("QMenu { background: #1f2937; color: white; border: 1px solid rgba(255,255,255,0.2); padding: 4px; }"
         "QMenu::item { padding: 6px 18px; } QMenu::item:selected { background: rgba(255,255,255,0.18); }"
         "QMenu::item:disabled { color: rgba(255,255,255,0.55); }")


def _mix(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def _sky_colors(kind: str, day: bool):
    top, bottom = _SKY[_GROUP[kind]]
    if not day:
        top, bottom = _mix(top, _NIGHT, 0.62), _mix(bottom, _NIGHT, 0.55)
    return top, bottom


def _qcolor(rgb, alpha=255) -> QColor:
    return QColor(int(rgb[0]), int(rgb[1]), int(rgb[2]), int(alpha))


_STATIC: dict = {}


def _static_pixmap(kind: str, px: int, dpr: float) -> QPixmap:
    key = (kind, px, dpr)
    found = _STATIC.get(key)
    if found is None:
        found = QPixmap(int(px * dpr), int(px * dpr))
        found.fill(Qt.transparent)
        found.setDevicePixelRatio(dpr)
        painter = QPainter(found)
        QSvgRenderer(QByteArray(weather_icons.data(kind))).render(painter, QRectF(0, 0, px, px))
        painter.end()
        _STATIC[key] = found
    return found


class _StaticIcon(QLabel):
    def __init__(self, kind: str, px: int):
        super().__init__()
        self.setFixedSize(px, px)
        self.setStyleSheet(_CLEAR_BG)
        self.setPixmap(_static_pixmap(kind, px, self.devicePixelRatioF()))


def _cloud_master(seed: int, top, bottom) -> QImage:
    rng = random.Random(seed)
    left, right = rng.uniform(34, 56), 420 - rng.uniform(34, 56)
    path = QPainterPath()
    path.setFillRule(Qt.WindingFill)
    path.addRoundedRect(QRectF(left, 138, right - left, 68), 34, 34)
    blobs = rng.choice((3, 3, 4))
    for k in range(blobs):
        t = (k + 0.5) / blobs
        r = rng.uniform(44, 58) + 46 * (1 - abs(t - 0.5) * 1.5)
        path.addEllipse(QPointF(left + (right - left) * (0.12 + 0.76 * t) + rng.uniform(-14, 14),
                                144 - r * 0.55 + rng.uniform(-8, 8)), r, r)
    path = path.simplified()
    box = path.boundingRect()
    scale, margin = 1.6, 12
    image = QImage(int(box.width() * scale) + 2 * margin, int(box.height() * scale) + 2 * margin,
                   QImage.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(margin, margin)
    painter.scale(scale, scale)
    painter.translate(-box.left(), -box.top())
    fill = QLinearGradient(0, box.top(), 0, box.bottom())
    fill.setColorAt(0, _qcolor(top))
    fill.setColorAt(1, _qcolor(bottom))
    painter.fillPath(path, fill)
    painter.setPen(QPen(_qcolor(_mix(top, (255, 255, 255), 0.6), 170), 2.4))
    painter.setBrush(Qt.NoBrush)
    painter.drawPath(path)
    painter.end()
    return image


def _cloud_pixmap(group: str, night: bool, variant: int, width: float, dpr: float) -> QPixmap:
    key = (group, night, variant, int(width // 16), dpr)
    found = _CLOUD_SCALED.get(key)
    if found is None:
        masters = _CLOUD_MASTERS.get((group, night))
        if masters is None:
            top, bottom = _CLOUD_FILL[group]
            if night:
                top, bottom = _mix(top, _NIGHT, 0.5), _mix(bottom, _NIGHT, 0.58)
            masters = _CLOUD_MASTERS[(group, night)] = [_cloud_master(seed, top, bottom)
                                                        for seed in range(3, 3 + 7 * _CLOUD_VARIANTS, 7)]
        found = QPixmap.fromImage(masters[variant].scaledToWidth(max(8, int(width * dpr)), Qt.SmoothTransformation))
        found.setDevicePixelRatio(dpr)
        if len(_CLOUD_SCALED) > 80:
            _CLOUD_SCALED.clear()
        _CLOUD_SCALED[key] = found
    return found


class _Sky:
    def __init__(self):
        self.group, self.night, self.t = "clear", False, 0.0
        self.items, self.clouds = [], []
        self.flash, self.next_flash = 0.0, 4.0

    def set(self, group: str, night: bool):
        self.group, self.night = group, night
        rnd = random.Random(7)
        count = {"rain": 90, "storm": 120, "snow": 70, "sleet": 80}.get(group, 70 if group == "clear" and night else 0)
        self.items = [[rnd.random(), rnd.random(), rnd.uniform(0.6, 1.4), rnd.random() * 6.28] for _ in range(count)]
        self.clouds = []
        if group in _CLOUDS:
            count, small, large, opacity, high, low = _CLOUDS[group]
            tops = [high + (low - high) * i / max(1, count - 1) for i in range(count)]
            rnd.shuffle(tops)
            for i in range(count):
                size = rnd.uniform(small, large)
                t = (size - small) / (large - small)
                self.clouds.append([-0.2 + 1.2 * (i + rnd.random() * 0.6) / count, tops[i], size,
                                    0.003 + 0.004 * t + rnd.random() * 0.001, i % _CLOUD_VARIANTS,
                                    opacity * (0.6 + 0.4 * t)])
            self.clouds.sort(key=lambda c: c[2])

    @property
    def moving(self) -> bool:
        return not (self.group == "clear" and not self.night)

    def step(self, dt: float):
        self.t += dt
        g = self.group
        for it in self.items:
            if g in ("rain", "storm", "sleet"):
                it[1] += dt * (0.9 if g != "sleet" else 0.5) * it[2]
                it[0] -= dt * 0.12 * it[2]
                it[0] %= 1.0
                it[1] %= 1.0
            elif g == "snow":
                it[1] = (it[1] + dt * 0.07 * it[2]) % 1.0
        for c in self.clouds:
            c[0] += dt * c[3]
            if c[0] > 1.1:
                c[0] = -c[2]
        if g == "storm":
            self.flash = max(0.0, self.flash - dt * 3.5)
            self.next_flash -= dt
            if self.next_flash <= 0:
                self.flash, self.next_flash = 1.0, random.uniform(3.5, 8.0)

    def paint(self, p: QPainter, w: int, h: int):
        g = self.group
        if g in ("clear", "partly") and not self.night:
            glow = QRadialGradient(w * 0.82, h * 0.04, w * (0.6 if g == "clear" else 0.45))
            glow.setColorAt(0, QColor(255, 255, 255, 95 if g == "clear" else 60))
            glow.setColorAt(1, QColor(255, 255, 255, 0))
            p.fillRect(0, 0, w, h, glow)
        dpr = p.device().devicePixelRatioF()
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        for cx, top, size, _speed, variant, opacity in self.clouds:
            p.save()
            p.setOpacity(opacity)
            p.translate(cx * w, top * h)
            p.scale(1.0005, 1.0005)
            p.drawPixmap(0, 0, _cloud_pixmap(g, self.night, variant, min(size * w, _CLOUD_MAX_WIDTH), dpr))
            p.restore()
        if g in ("rain", "storm", "sleet"):
            p.setPen(QPen(QColor(255, 255, 255, {"rain": 85, "storm": 110, "sleet": 100}[g]), 1.2))
            for x, y, speed, _phase in self.items:
                length = 12 + 10 * speed
                p.drawLine(QPointF(x * w, y * h), QPointF(x * w - length * 0.22, y * h + length))
        elif g == "snow":
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 190))
            for x, y, speed, phase in self.items:
                r = 1.4 + 1.6 * speed
                p.drawEllipse(QPointF((x + 0.02 * math.sin(self.t * 0.8 + phase)) * w, y * h), r, r)
        elif g == "clear" and self.night:
            p.setPen(Qt.NoPen)
            for x, y, speed, phase in self.items:
                p.setBrush(QColor(255, 255, 255, int(110 + 110 * math.sin(self.t * 1.5 * speed + phase))))
                r = 0.8 + 0.9 * speed
                p.drawEllipse(QPointF(x * w, y * h * 0.7), r, r)
        if self.flash > 0:
            p.fillRect(0, 0, w, h, QColor(255, 255, 255, int(90 * self.flash)))


def _clear_layout(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


def _show_widgets(layout):
    for i in range(layout.count()):
        item = layout.itemAt(i)
        if item.widget() is not None:
            item.widget().show()
        elif item.layout() is not None:
            _show_widgets(item.layout())


def _label(text="", size=10, weight=400, style=_WHITE) -> QLabel:
    label = QLabel(text)
    label.setStyleSheet(f"{style} font-size: {size}pt; font-weight: {weight}; {_CLEAR_BG}")
    return label


def _caps(text: str) -> QLabel:
    return _label(text.upper(), 8, 600, _SOFT)


class _DayTile(QPushButton):
    def __init__(self, index: int, date: QDate, day: dict, rain_text: str, name: str):
        super().__init__()
        self.index = index
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(138)
        self.setStyleSheet(
            f"QPushButton {{ {_GLASS} border-radius: 14px; }}"
            "QPushButton:hover { background: rgba(255,255,255,0.12); }"
            "QPushButton:checked { background: rgba(255,255,255,0.26); border-color: rgba(255,255,255,0.55); }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(4)
        top = QHBoxLayout()
        lay.addLayout(top)
        top.addWidget(_label(str(date.day()) if date.isValid() else "", 14, 600))
        top.addStretch(1)
        top.addWidget(_label(name, 9, 400, _SOFT))
        middle = QHBoxLayout()
        lay.addLayout(middle, 1)
        middle.addWidget(_StaticIcon(day["kind"], 40))
        middle.addStretch(1)
        temps = QVBoxLayout()
        temps.setSpacing(0)
        middle.addLayout(temps)
        temps.addWidget(_label(f"{day['hi']}°", 13, 600), 0, Qt.AlignRight)
        temps.addWidget(_label(f"{day['lo']}°", 11, 400, _SOFT), 0, Qt.AlignRight)
        lay.addWidget(_label(rain_text, 8, 500, "color: rgb(150,205,255);"))
        for child in self.findChildren(QLabel):
            child.setAttribute(Qt.WA_TransparentForMouseEvents)


class _Chip(QFrame):
    def __init__(self, entry_id: str):
        super().__init__()
        self.entry_id = entry_id
        self.setObjectName("wxChip")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 0, 4, 0)
        lay.setSpacing(0)
        self.main = QPushButton()
        self.main.setCursor(Qt.PointingHandCursor)
        self.main.setIconSize(QSize(22, 22))
        self.main.setStyleSheet("QPushButton { background: transparent; color: white; border: none; padding: 7px 8px;"
                                " font-size: 10pt; }")
        lay.addWidget(self.main)
        self.remove = QPushButton("×")
        self.remove.setFixedSize(22, 22)
        self.remove.setCursor(Qt.PointingHandCursor)
        self.remove.setStyleSheet("QPushButton { background: transparent; color: rgba(255,255,255,0.6); border: none;"
                                  " font-size: 13pt; } QPushButton:hover { color: white; }")
        lay.addWidget(self.remove)
        self.set_selected(False)

    def set_data(self, name: str, data):
        self.main.setText(f"{name}   {data['temp']}°" if data else name)
        if data:
            self.main.setIcon(QIcon(_static_pixmap(data["kind"], 22, self.devicePixelRatioF())))

    def set_selected(self, on: bool):
        self.setStyleSheet(
            f"#wxChip {{ background: rgba(255,255,255,{0.34 if on else 0.14}); border-radius: 18px;"
            f" border: 1px solid rgba(255,255,255,{0.55 if on else 0.2}); }}")


class WeatherPage(HOTSPage):
    def __init__(self, parent=None):
        super().__init__("weatherInterface", FIF.WEATHER, T("weather_title"), parent)
        self.layout().setContentsMargins(24, TITLE_BAR_HEIGHT + 6, 24, 14)
        self.use_scroll_body()
        self._entries: list = []
        self._key = None
        self._sel = ""
        self._day = 0
        self._data: dict = {}
        self._missing: set = set()
        self._failed: set = set()
        self._ts = 0.0
        self._retry_at = 0.0
        self._gen = 0
        self._search_gen = 0
        self._menu = None
        self._chips: list = []
        self._tiles: list = []
        self._theme_key = None
        self._painted = False
        self._sky = _Sky()
        self._sky.set("cloud", False)
        self._from = self._to = _sky_colors("cloud", True)
        self._fade = 1.0
        self._fade_anim = QVariantAnimation(self)
        self._fade_anim.setDuration(700)
        self._fade_anim.setStartValue(0.0)
        self._fade_anim.setEndValue(1.0)
        self._fade_anim.valueChanged.connect(self._on_fade)
        self._last_tick = 0.0
        self._ticker = QTimer(self)
        self._ticker.setInterval(40)
        self._ticker.timeout.connect(self._tick)
        self._clock = QTimer(self)
        self._clock.setInterval(60_000)
        self._clock.timeout.connect(self.refresh)
        self._watched = None
        self._build()
        QGuiApplication.instance().applicationStateChanged.connect(self._sync_motion)

    def _build(self):
        lay = self.content_layout
        lay.setSpacing(14)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        lay.addLayout(bar)
        self._search = QLineEdit()
        self._search.setPlaceholderText(T("weather_search"))
        self._search.setClearButtonEnabled(True)
        self._search.setMaxLength(60)
        self._search.setFixedWidth(210)
        palette = self._search.palette()
        palette.setColor(QPalette.PlaceholderText, QColor(255, 255, 255, 150))
        self._search.setPalette(palette)
        self._search.setStyleSheet(f"QLineEdit {{ {_GLASS} border-radius: 18px; color: white; padding: 7px 14px;"
                                   " font-size: 10pt; }")
        self._search.returnPressed.connect(self._run_search)
        bar.addWidget(self._search)
        self._chips_row = QHBoxLayout()
        self._chips_row.setSpacing(8)
        bar.addLayout(self._chips_row, 1)

        self._status = _label("", 12, 400, _SOFT)
        self._status.setAlignment(Qt.AlignCenter)
        self._status.setWordWrap(True)
        self._status.setContentsMargins(0, 60, 0, 0)
        lay.addWidget(self._status)

        self._content = QWidget()
        self._content.setStyleSheet(_CLEAR_BG)
        col = QVBoxLayout(self._content)
        col.setContentsMargins(0, 0, 0, 12)
        col.setSpacing(14)
        hero = QHBoxLayout()
        text = QVBoxLayout()
        text.setSpacing(0)
        self._place = _label("", 15, 600)
        self._temp = _label("", 62, 200)
        self._cond = _label("", 14)
        self._hilo = _label("", 11, 400, _SOFT)
        self._updated = _label("", 9, 400, _SOFT)
        for w in (self._place, self._temp, self._cond, self._hilo, self._updated):
            text.addWidget(w)
        hero.addLayout(text)
        hero.addStretch(1)
        self._hero_icon = WeatherIcon("", 150)
        hero.addWidget(self._hero_icon, 0, Qt.AlignVCenter)
        col.addLayout(hero)

        col.addWidget(_caps(T("weather_daily")))
        self._grid = QGridLayout()
        self._grid.setSpacing(10)
        for c in range(_TILE_COLUMNS):
            self._grid.setColumnStretch(c, 1)
        col.addLayout(self._grid)

        card = QFrame()
        card.setObjectName("wxCard")
        card.setStyleSheet("#wxCard { background: rgba(0,0,0,0.28); border: 1px solid rgba(255,255,255,0.14);"
                           " border-radius: 14px; }")
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(16, 12, 16, 14)
        card_lay.setSpacing(10)
        self._day_title = _label("", 12, 600)
        card_lay.addWidget(self._day_title)
        self._hours = QHBoxLayout()
        card_lay.addLayout(self._hours)
        rule = QFrame()
        rule.setFixedHeight(1)
        rule.setStyleSheet("background: rgba(255,255,255,0.14); border: none;")
        card_lay.addWidget(rule)
        self._details = QHBoxLayout()
        card_lay.addLayout(self._details)
        col.addWidget(card)
        lay.addWidget(self._content)
        lay.addStretch(1)
        self._content.hide()

    def _on_fade(self, value):
        self._fade = float(value)
        self.update()

    def _colors(self):
        return tuple(_mix(self._from[i], self._to[i], self._fade) for i in (0, 1))

    def _theme(self, kind: str, day: bool):
        if (kind, day) == self._theme_key:
            return
        self._theme_key = (kind, day)
        self._from = self._colors()
        self._to = _sky_colors(kind, day)
        group, night = _GROUP[kind], not day
        if (group, night) != (self._sky.group, self._sky.night):
            self._sky.set(group, night)
        self._fade_anim.stop()
        if not self._painted:
            self._fade = 1.0
            self.update()
        else:
            self._fade = 0.0
            self._fade_anim.start()
        self._sync_motion()

    def paintEvent(self, _e):
        self._painted = True
        p = QPainter(self)
        top, bottom = self._colors()
        grad = QLinearGradient(0, 0, 0, self.height())
        grad.setColorAt(0, _qcolor(top))
        grad.setColorAt(1, _qcolor(bottom))
        p.fillRect(self.rect(), grad)
        p.setRenderHint(QPainter.Antialiasing)
        self._sky.paint(p, self.width(), self.height())

    def _tick(self):
        now = time.monotonic()
        dt = min(0.1, now - self._last_tick)
        self._last_tick = now
        if getattr(self.window(), "_in_sizemove", False):
            return
        self._sky.step(dt)
        self.update()

    def _sync_motion(self):
        window = self.window()
        run = (self.isVisible() and not (window is not None and window.isMinimized()) and self._sky.moving
               and QGuiApplication.applicationState() == Qt.ApplicationActive)
        if run and not self._ticker.isActive():
            self._last_tick = time.monotonic()
            self._ticker.start()
        elif not run:
            self._ticker.stop()
        self._hero_icon.sync()

    def showEvent(self, e):
        super().showEvent(e)
        window = self.window()
        if window is not self._watched:
            self._watched = window
            window.installEventFilter(self)
        self._clock.start()
        self._sync_motion()
        self.refresh()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._clock.stop()
        self._sync_motion()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.WindowStateChange and obj is self._watched:
            self._sync_motion()
        return super().eventFilter(obj, event)

    def refresh(self):
        settings = load_settings()
        unit = "F" if setting_flag(settings, "weather_fahrenheit", False) else "C"
        entries = weather.load_cities(settings)
        key = (tuple(e["id"] for e in entries), unit)
        if key == self._key:
            now = time.time()
            if entries and now - self._ts > _EVERY:
                self._fetch(unit)
            elif self._failed and now >= self._retry_at:
                self._fetch(unit, self._failed)
            return
        if self._key is not None and unit != self._key[1]:
            self._data = {}
        self._key, self._entries = key, entries
        cache = weather.load_cache()
        for entry in entries:
            saved = cache.get(entry["id"])
            if entry["id"] not in self._data and isinstance(saved, dict) and saved.get("unit") == unit:
                self._data[entry["id"]] = saved
        self._missing, self._failed = set(), set()
        if self._sel not in (e["id"] for e in entries):
            self._sel = entries[0]["id"] if entries else ""
        self._rebuild_chips()
        self._show()
        if entries:
            self._fetch(unit)

    def _fetch(self, unit: str, only=None):
        entries = [e for e in self._entries if only is None or e["id"] in only]
        ids = [e["id"] for e in entries]
        if only is None:
            self._gen += 1
            self._ts = time.time()
        self._failed.difference_update(ids)
        specs = [(e["city"], e.get("lat"), e.get("lon"), str(e.get("place") or ""), str(e.get("lang") or ""))
                 for e in entries]
        fetcher = weather.ForecastFetcher(specs, current_lang(), unit, self)
        fetcher.done.connect(lambda i, data, g=self._gen, ids=ids: self._on_result(g, ids[i], data))
        fetcher.finished.connect(fetcher.deleteLater)
        register_qthread(fetcher)
        fetcher.start()

    def _on_result(self, gen: int, entry_id: str, data):
        entry = next((e for e in self._entries if e["id"] == entry_id), None)
        if gen != self._gen or entry is None or not shiboken6.isValid(self):
            return
        if not data:
            self._failed.add(entry_id)
            self._retry_at = time.time() + _RETRY
        elif data.get("missing"):
            self._missing.add(entry_id)
        else:
            self._failed.discard(entry_id)
            self._data[entry_id] = data
            entry.update(lat=data["lat"], lon=data["lon"], place=data["place"], lang=data["place_lang"])
            weather.remember_place(entry_id, data["lat"], data["lon"], data["place"], data["place_lang"])
            weather.save_cache(entry_id, data, [e["id"] for e in self._entries])
        chip = next((c for c in self._chips if c.entry_id == entry_id), None)
        if chip is not None:
            chip.set_data(self._chip_name(entry), self._view(entry_id))
        if entry_id == self._sel:
            self._show()

    @staticmethod
    def _chip_name(entry: dict) -> str:
        return str(entry.get("place") or entry["city"]).partition(",")[0]

    def _rebuild_chips(self):
        _clear_layout(self._chips_row)
        self._chips = []
        for entry in self._entries:
            chip = _Chip(entry["id"])
            chip.set_data(self._chip_name(entry), self._view(entry["id"]))
            chip.set_selected(entry["id"] == self._sel)
            chip.main.clicked.connect(lambda _c=False, i=entry["id"]: self._select_city(i))
            chip.remove.clicked.connect(lambda _c=False, i=entry["id"]: self._remove(i))
            self._chips.append(chip)
            self._chips_row.addWidget(chip)
        self._chips_row.addStretch(1)

    def _select_city(self, entry_id: str):
        self._sel = entry_id
        for chip in self._chips:
            chip.set_selected(chip.entry_id == entry_id)
        self._show()

    def _remove(self, entry_id: str):
        weather.store_cities([e for e in weather.load_cities(load_settings()) if e["id"] != entry_id])
        self._data.pop(entry_id, None)
        self.refresh()

    def _run_search(self):
        text = self._search.text().strip()
        if not text:
            return
        self._search_gen += 1
        fetcher = weather.SearchFetcher(text, current_lang(), self)
        fetcher.done.connect(lambda hits, g=self._search_gen: self._show_results(g, hits))
        fetcher.finished.connect(fetcher.deleteLater)
        register_qthread(fetcher)
        fetcher.start()

    def _show_results(self, gen: int, hits):
        if gen != self._search_gen or not shiboken6.isValid(self):
            return
        menu = QMenu(self)
        menu.setStyleSheet(_MENU)
        if hits is None or not hits:
            menu.addAction(T("weather_search_failed" if hits is None else "weather_not_found")).setEnabled(False)
        elif len(self._entries) >= weather.MAX_CITIES:
            menu.addAction(T("weather_limit")).setEnabled(False)
        else:
            for hit in hits:
                menu.addAction(hit["label"]).triggered.connect(lambda _c=False, h=hit: self._add(h))
        self._menu = menu
        menu.popup(self._search.mapToGlobal(QPoint(0, self._search.height() + 4)))

    def _add(self, hit: dict):
        entries = weather.load_cities(load_settings())
        same = next((e for e in entries if e.get("lat") is not None
                     and abs(e["lat"] - hit["lat"]) < 0.05 and abs(e["lon"] - hit["lon"]) < 0.05), None)
        if same is None:
            same = {"id": os.urandom(4).hex(), "city": hit["city"], "lat": hit["lat"], "lon": hit["lon"],
                    "place": hit["place"], "lang": current_lang()}
            weather.store_cities(entries + [same])
        self._sel = same["id"]
        self._search.clear()
        self.refresh()

    def _view(self, entry_id: str):
        data = self._data.get(entry_id)
        return weather.as_of_now(data, time.time()) if data else None

    def _show(self):
        if not self._entries:
            return self._set_status(T("weather_no_cities"))
        data = self._view(self._sel)
        if data is None:
            if self._sel in self._missing:
                city = next(e["city"] for e in self._entries if e["id"] == self._sel)
                return self._set_status(T("weather_missing", city=city))
            return self._set_status(T("weather_failed") if self._sel in self._failed else T("weather_loading"))
        self.setUpdatesEnabled(False)
        self._status.hide()
        self._content.show()
        self._build_tiles(data)
        self._render_day(data)
        self._settle()

    def _settle(self):
        for layout in (self._grid, self._hours, self._details):
            _show_widgets(layout)
        for layout in (self.content_layout, self._content.layout(), self._grid, self._hours.parentWidget().layout()):
            layout.activate()
        self.setUpdatesEnabled(True)

    def _set_status(self, text: str):
        self._content.hide()
        self._hero_icon.set_kind("")
        self._status.setText(text)
        self._status.show()

    def _build_tiles(self, d: dict):
        _clear_layout(self._grid)
        self._tiles = []
        locale = QLocale(current_lang())
        self._day = min(self._day, max(0, len(d["days"]) - 1))
        for i, day in enumerate(d["days"]):
            date = QDate.fromString(str(day["date"]), "yyyy-MM-dd")
            name = T("weather_today") if i == 0 else locale.toString(date, "ddd") if date.isValid() else ""
            rain = f"{day['rain']}%" if day["rain"] is not None and day["rain"] >= 10 else ""
            tile = _DayTile(i, date, day, rain, name[:1].upper() + name[1:])
            tile.setChecked(i == self._day)
            tile.clicked.connect(lambda _c=False, n=i: self._select_day(n))
            self._tiles.append(tile)
            self._grid.addWidget(tile, i // _TILE_COLUMNS, i % _TILE_COLUMNS)

    def _select_day(self, index: int):
        self._day = index
        for tile in self._tiles:
            tile.setChecked(tile.index == index)
        data = self._view(self._sel)
        if data:
            self.setUpdatesEnabled(False)
            self._render_day(data)
            self._settle()

    def _render_day(self, d: dict):
        if not d["days"]:
            return
        i = self._day
        day = d["days"][i]
        today = i == 0
        kind = d["kind"] if today else day["kind"]
        self._place.setText(d["place"])
        self._temp.setText(f"{d['temp'] if today else day['hi']}°")
        self._cond.setText(T(_TEXT[kind]))
        self._hilo.setText(f"↑ {day['hi']}°   ↓ {day['lo']}°")
        self._hero_icon.set_kind(kind)
        stale = time.time() - d["fetched"] >= weather.STALE_AFTER
        when = QLocale(current_lang()).toString(QDateTime.fromSecsSinceEpoch(int(d["fetched"])), "d MMM HH:mm")
        self._updated.setText(T("weather_updated", time=when) if stale else "")
        self._theme(kind, d["day"] if today else True)

        date = QDate.fromString(str(day["date"]), "yyyy-MM-dd")
        title = QLocale(current_lang()).toString(date, "dddd, d MMMM") if date.isValid() else str(day["date"])
        self._day_title.setText(title[:1].upper() + title[1:])

        rows = [h for h in d["hours"] if h[0].startswith(str(day["date"]))][::2]
        now_slot = int(d["now"][11:13]) // 2 * 2
        _clear_layout(self._hours)
        for stamp, hour_kind, temp, rain in rows[:12]:
            is_now = today and int(stamp[11:13]) == now_slot
            if is_now:
                hour_kind, temp = d["kind"], d["temp"]
            cell = QVBoxLayout()
            cell.setSpacing(4)
            self._hours.addLayout(cell, 1)
            cell.addWidget(_label(T("weather_now") if is_now else stamp[11:16], 9, 700 if is_now else 400,
                                  _WHITE if is_now else _SOFT), 0, Qt.AlignHCenter)
            cell.addWidget(_StaticIcon(hour_kind, 34), 0, Qt.AlignHCenter)
            cell.addWidget(_label(f"{temp}°", 11, 600), 0, Qt.AlignHCenter)
            cell.addWidget(_label(f"{rain}%" if rain is not None and rain >= 10 else " ", 8, 500,
                                  "color: rgb(150,205,255);"), 0, Qt.AlignHCenter)

        unit = d["wind_unit"]
        rain_text = f"{day['rain']}%" if day["rain"] is not None else "—"
        if today:
            humidity = f"{d['humidity']}%" if d["humidity"] is not None else "—"
            wind = f"{d['wind']} {unit}" if d["wind"] is not None else "—"
            feels = f"{d['feels']}°" if d["feels"] is not None else "—"
            cells = [(T("weather_feels"), feels), (T("weather_humidity"), humidity),
                     (T("weather_wind"), wind)]
        else:
            wind = f"{day['wind']} {unit}" if day["wind"] is not None else "—"
            cells = [(T("weather_high"), f"{day['hi']}°"), (T("weather_low"), f"{day['lo']}°"),
                     (T("weather_wind_max"), wind)]
        cells += [(T("weather_rain_chance"), rain_text), (T("weather_sunrise"), day["sunrise"]),
                  (T("weather_sunset"), day["sunset"])]
        _clear_layout(self._details)
        for caption, value in cells:
            cell = QVBoxLayout()
            cell.setSpacing(2)
            self._details.addLayout(cell, 1)
            cell.addWidget(_label(caption, 9, 400, _SOFT), 0, Qt.AlignHCenter)
            cell.addWidget(_label(value, 14, 500), 0, Qt.AlignHCenter)
