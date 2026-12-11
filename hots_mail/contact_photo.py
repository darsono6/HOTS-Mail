import hashlib
import math
import zlib

from PySide6.QtCore import QBuffer, QByteArray, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QFileDialog, QGridLayout, QHBoxLayout, QPushButton, QSlider, QWidget

from . import log as _log
from .constants import DARK, SETTINGS_PATH, load_settings, setting_flag
from .i18n import T
from .icons import FIF
from .resource_utils import resource_path
from .widgets_qt import HOTSButton, HOTSContextMenu, HOTSDialog, attach_fluent_tip, colored_svg_icon, quiet_faulthandler

log = _log.get("photo")

_ACCOUNT_DIR = SETTINGS_PATH.parent / "account_avatars"
_OUTPUT = 256
_CIRCLE = 240
_VIEW = 300
ACCOUNT_AVATAR = 22

PRESET_COUNT = 12              # graphic/avatars/1.png ... 12.png

def initials(name: str, address: str) -> str:
    words = [w for w in name.replace("@", " ").split() if w[:1].isalnum()]
    if len(words) >= 2:
        return (words[0][0] + words[-1][0]).upper()
    source = words[0] if words else address
    return source[:1].upper() or "?"


def paint_avatar(painter: QPainter, rect: QRectF, name: str, address: str, photo: QPixmap = None):
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    if photo is not None and not photo.isNull():
        path = QPainterPath()
        path.addEllipse(rect)
        painter.save()
        painter.setClipPath(path)
        painter.drawPixmap(rect.toRect(), photo)
        painter.restore()
        return
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor.fromHsv(zlib.crc32(address.lower().encode()) % 360, 150, 170))
    painter.drawEllipse(rect)
    font = QFont(painter.font())
    font.setBold(True)
    font.setPixelSize(max(10, int(rect.height() * 0.38)))
    painter.setFont(font)
    painter.setPen(QColor("white"))
    painter.drawText(rect, Qt.AlignCenter, initials(name, address))


def photo_pixmap(data, size: int = 96):
    if not data:
        return None
    pixmap = QPixmap()
    if not pixmap.loadFromData(bytes(data)):
        return None
    return pixmap.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)


def avatar_pixmap(name: str, address: str, photo, size: int, scale: int = 2) -> QPixmap:
    """Round avatar (photo or coloured initials) as a sharp pixmap of `size` logical pixels."""
    full = size * scale
    pix = QPixmap(full, full)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    paint_avatar(painter, QRectF(0, 0, full, full), name, address, photo)
    painter.end()
    pix.setDevicePixelRatio(scale)
    return pix


_avatars_on = None


def account_avatars_enabled() -> bool:
    """Option 'account avatars': on = every account gets a round picture (its own photo or a coloured initial),
    off = every account is shown as its e-mail name."""
    global _avatars_on
    if _avatars_on is None:
        _avatars_on = setting_flag(load_settings(), "account_avatars", True)
    return _avatars_on


def refresh_account_avatars():
    """Call after the option changed."""
    global _avatars_on
    _avatars_on = None


def account_avatar(email: str, size: int):
    """Round picture of an account for small badges, or None when avatars are switched off (show the e-mail)."""
    if not account_avatars_enabled():
        return None
    return avatar_pixmap("", email, photo_pixmap(account_photo(email), size * 2), size)


def account_avatar_hq(email: str, size: int, dpr: float = 2.0):
    """Like account_avatar, but for one screen: drawn large and shrunk smoothly to exactly the pixels it takes there,
    so the edge is clean and, at 125% or 150% scaling, nothing is cut off (the label must be ceil(logical size))."""
    if not account_avatars_enabled():
        return None
    dpr = max(1.0, float(dpr))
    pixels = max(1, math.ceil(size * dpr))
    scale = max(4, math.ceil(pixels / size) * 2)
    big = avatar_pixmap("", email, photo_pixmap(account_photo(email), size * scale), size, scale).toImage()
    big.setDevicePixelRatio(1.0)
    image = big.scaled(pixels, pixels, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    pix = QPixmap.fromImage(image)
    pix.setDevicePixelRatio(dpr)
    return pix


def _account_photo_path(email: str):
    return _ACCOUNT_DIR / (hashlib.sha1(email.strip().lower().encode("utf-8")).hexdigest()[:20] + ".jpg")


def account_photo(email: str):
    """Picture chosen for one of our own accounts (JPEG bytes) or None."""
    try:
        return _account_photo_path(email).read_bytes() or None
    except OSError:
        return None


def set_account_photo(email: str, data: bytes):
    """Saves the picture of an account; empty data removes it."""
    path = _account_photo_path(email)
    try:
        if data:
            _ACCOUNT_DIR.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        else:
            path.unlink(missing_ok=True)
    except OSError:
        log.exception("Could not save the account picture")


def _auto_marker(email: str):
    return _account_photo_path(email).with_suffix(".auto")


def account_photo_auto_done(email: str) -> bool:
    """True once the picture of the account was taken from the provider automatically (it is then never
    fetched automatically again, so removing or replacing it by hand sticks)."""
    return _auto_marker(email).exists()


def mark_account_photo_auto(email: str):
    try:
        _ACCOUNT_DIR.mkdir(parents=True, exist_ok=True)
        _auto_marker(email).write_bytes(b"")
    except OSError:
        log.exception("Could not save the account picture marker")


def _jpeg(image: QImage) -> bytes:
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QBuffer.WriteOnly)
    image.save(buf, "JPG", 90)
    return bytes(data)


def _preset_image(index: int, size: int) -> QImage:
    image = QImage(resource_path(f"graphic/avatars/{index + 1}.png"))
    if image.isNull():
        log.warning("Avatar %d is missing", index + 1)
        image = QImage(size, size, QImage.Format_ARGB32)
        image.fill(QColor("#607080"))
    return image.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)


class AvatarPickerDialog(HOTSDialog):
    """Grid of ready-made avatars; `choice` holds the index of the one clicked."""

    def __init__(self, parent):
        super().__init__(parent, T("avatar_pick_title"), min_width=340, min_height=280)
        self.choice = None
        grid = QGridLayout()
        grid.setSpacing(10)
        for i in range(PRESET_COUNT):
            pix = avatar_pixmap("", "", QPixmap.fromImage(_preset_image(i, 112)), 56)
            btn = QPushButton()
            btn.setFixedSize(64, 64)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setIcon(QIcon(pix))
            btn.setIconSize(QSize(56, 56))
            btn.setStyleSheet("QPushButton { background: transparent; border: 2px solid transparent; border-radius: 32px; }"
                              f"QPushButton:hover {{ border-color: {DARK['accent']}; }}")
            btn.clicked.connect(lambda _c=False, n=i: self._pick(n))
            grid.addWidget(btn, i // 4, i % 4)
        self.body_layout.setContentsMargins(18, 14, 18, 14)
        self.body_layout.addLayout(grid)
        self.body_layout.addStretch(1)
        self.resize(360, 295)
        self.center_on_parent()

    def _pick(self, index: int):
        self.choice = index
        self.accept()


def preset_bytes(index: int) -> bytes:
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QBuffer.WriteOnly)
    _preset_image(index, _OUTPUT).save(buf, "PNG")
    return bytes(data)


class _CropView(QWidget):
    changed = Signal(int)

    def __init__(self, image: QImage):
        super().__init__()
        self.setFixedSize(_VIEW, _VIEW)
        self.setCursor(Qt.OpenHandCursor)
        self._image = image
        self._base = _CIRCLE / min(image.width(), image.height())
        self._zoom = 1.0
        self._offset = QPointF(0, 0)
        self._drag = None

    def set_zoom(self, zoom: float):
        self._zoom = max(1.0, min(4.0, zoom))
        self._clamp()
        self.changed.emit(round(self._zoom * 100))
        self.update()

    def _scale(self) -> float:
        return self._base * self._zoom

    def _clamp(self):
        limit_x = max(0.0, (self._image.width() * self._scale() - _CIRCLE) / 2)
        limit_y = max(0.0, (self._image.height() * self._scale() - _CIRCLE) / 2)
        self._offset = QPointF(max(-limit_x, min(limit_x, self._offset.x())),
                               max(-limit_y, min(limit_y, self._offset.y())))

    def _draw_image(self, painter: QPainter):
        s = self._scale()
        w, h = self._image.width() * s, self._image.height() * s
        painter.drawImage(QRectF(-w / 2 + self._offset.x(), -h / 2 + self._offset.y(), w, h), self._image)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor("#101414"))
        painter.translate(_VIEW / 2, _VIEW / 2)
        self._draw_image(painter)
        shade = QPainterPath()
        shade.addRect(QRectF(-_VIEW / 2, -_VIEW / 2, _VIEW, _VIEW))
        hole = QPainterPath()
        hole.addEllipse(QRectF(-_CIRCLE / 2, -_CIRCLE / 2, _CIRCLE, _CIRCLE))
        painter.fillPath(shade.subtracted(hole), QColor(0, 0, 0, 170))
        painter.setPen(QColor(DARK["accent"]))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QRectF(-_CIRCLE / 2, -_CIRCLE / 2, _CIRCLE, _CIRCLE))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag = event.position()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            self._offset += event.position() - self._drag
            self._drag = event.position()
            self._clamp()
            self.update()

    def mouseReleaseEvent(self, _event):
        self._drag = None
        self.setCursor(Qt.OpenHandCursor)

    def wheelEvent(self, event):
        self.set_zoom(self._zoom * (1.1 ** (event.angleDelta().y() / 120)))

    def cropped(self) -> bytes:
        out = QImage(_OUTPUT, _OUTPUT, QImage.Format_RGB32)
        out.fill(QColor("white"))
        painter = QPainter(out)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.translate(_OUTPUT / 2, _OUTPUT / 2)
        painter.scale(_OUTPUT / _CIRCLE, _OUTPUT / _CIRCLE)
        self._draw_image(painter)
        painter.end()
        return _jpeg(out)


class PhotoEditDialog(HOTSDialog):
    def __init__(self, parent, image: QImage):
        super().__init__(parent, T("contacts_photo_title"), min_width=360, min_height=440)
        cl = self.body_layout
        cl.setContentsMargins(18, 14, 18, 14)
        cl.setSpacing(10)
        self._view = _CropView(image)
        cl.addWidget(self._view, 0, Qt.AlignHCenter)

        cl.addSpacing(8)
        self._slider = QSlider(Qt.Horizontal)
        self._slider.setFixedHeight(28)
        self._slider.setRange(100, 400)
        self._slider.setStyleSheet(
            f"QSlider::groove:horizontal {{ height: 4px; background: {DARK['border']}; border-radius: 2px; }}"
            f"QSlider::sub-page:horizontal {{ background: {DARK['accent']}; border-radius: 2px; }}"
            f"QSlider::handle:horizontal {{ background: {DARK['accent']}; width: 16px; height: 16px; "
            "margin: -6px 0; border-radius: 8px; }")
        self._slider.valueChanged.connect(lambda v: self._view.set_zoom(v / 100))
        self._view.changed.connect(self._sync_slider)
        cl.addWidget(self._slider)

        cl.addStretch(1)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        ok = HOTSButton(FIF.ACCEPT, "#ffffff", T("btn_ok"), accent=True)
        ok.fit_to_content(min_width=110)
        ok.clicked.connect(self.accept)
        row.addWidget(ok)
        cancel = HOTSButton(FIF.CLOSE, DARK["red"], T("btn_cancel"))
        cancel.fit_to_content(min_width=110)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        row.addStretch(1)
        cl.addLayout(row)
        self.resize(380, 470)
        self.center_on_parent()

    def _sync_slider(self, value: int):
        self._slider.blockSignals(True)
        self._slider.setValue(value)
        self._slider.blockSignals(False)

    def result_bytes(self) -> bytes:
        return self._view.cropped()


def choose_photo(parent):
    with quiet_faulthandler():
        path, _filter = QFileDialog.getOpenFileName(parent, T("contacts_photo_change"), "", T("compose_image_filter"))
    if not path:
        return None
    image = QImage(path)
    if image.isNull():
        HOTSDialog.error(parent, T("contacts_photo_title"), T("compose_image_error"))
        return None
    dialog = PhotoEditDialog(parent, image)
    return dialog.result_bytes() if dialog.exec() == HOTSDialog.Accepted else None


class PhotoAvatar(QWidget):
    changed = Signal(object)

    def __init__(self, size: int, presets: bool = False):
        super().__init__()
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        attach_fluent_tip(self, T("contacts_photo_tip"))
        self._presets = presets
        self._name = self._address = ""
        self._pixmap = None
        self._badge = colored_svg_icon(FIF.PHOTO, QColor("white"), sizes=(14,)).pixmap(QSize(14, 14))

    def set_contact(self, name: str, address: str, pixmap):
        self._name, self._address, self._pixmap = name, address, pixmap
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        paint_avatar(painter, QRectF(self.rect()), self._name, self._address, self._pixmap)
        d = max(24, self.width() // 3)
        badge = QRectF(self.width() - d, self.height() - d, d, d)
        painter.setPen(QColor(DARK["indicator_bg"]))
        painter.setBrush(QColor(DARK["accent"]))
        painter.drawEllipse(badge)
        painter.drawPixmap(int(badge.center().x() - 7), int(badge.center().y() - 7), self._badge)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        items = [(FIF.PHOTO, DARK["accent"], T("contacts_photo_change"), self._change)]
        if self._presets:
            items.append((FIF.PERSON, DARK["accent"], T("avatar_pick"), self._pick_preset))
        if self._pixmap is not None:
            items.append((FIF.DELETE, DARK["red"], T("contacts_photo_remove"), lambda: self.changed.emit(b"")))
        self._menu = HOTSContextMenu(self, items)
        self._menu.popup(self.mapToGlobal(self.rect().bottomLeft()))

    def _change(self):
        data = choose_photo(self)
        if data:
            self.changed.emit(data)

    def _pick_preset(self):
        dialog = AvatarPickerDialog(self)
        if dialog.exec() == HOTSDialog.Accepted and dialog.choice is not None:
            self.changed.emit(preset_bytes(dialog.choice))
