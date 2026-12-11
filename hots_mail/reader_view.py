import hashlib
from bisect import bisect_left
import json
import math
import os
import ipaddress
import re
from email.utils import getaddresses
from html import escape, unescape
from urllib.parse import parse_qs, unquote, urlsplit

import shiboken6
from PySide6.QtCore import (
    Qt, QEasingCurve, QEvent, QPointF, QPropertyAnimation, QRectF, QStandardPaths, QUrl, QLocale, QDateTime, QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor, QDesktopServices, QFontMetrics, QPainter, QPainterPath, QPen, QTextLayout, QTextOption,
)
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame, QGraphicsOpacityEffect, QPushButton,
    QScrollArea, QSizePolicy,
)

from . import constants, mail_web, remote_images, sender_icons
from .bg_tasks import register_qthread
from .codes import find_code
from .db import plain_text
from .errors import friendly
from .constants import DARK, load_image_senders, load_settings, save_image_senders, sender_trust_key, setting_flag
from .home_page import avatar_for, Elided, row_auth
from .link_dialog import LinkDialog
from .linkify import linkify_html
from .i18n import T, current_lang
from .widgets_qt import HOTSDialog, attach_fluent_tip, attach_label_context_menu, quiet_faulthandler

_REMOTE_IMG = re.compile(r"<img\b[^<>]*(?<![\w-])src\s*=\s*[\"']?\s*(?:https?:|//)[^<>]*>", re.I)
_IMG_TAG = re.compile(r"<img\b[^<>]*>", re.I)
_SRC_ATTR = re.compile(r"""(?<![\w-])src\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)   # not data-src
_SRCSET_ATTR = re.compile(r"""\s(?:srcset|sizes)\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.I)
_SOURCE_TAG = re.compile(r"<source\b[^<>]*>", re.I)
_CSS_URL = re.compile(r"""url\(\s*(?:&quot;|&#39;|["'])?\s*(https?://[^)"'\s]+?)\s*(?:&quot;|&#39;|["'])?\s*\)""", re.I)
_BG_ATTR = re.compile(r"""(\sbackground\s*=\s*)(?:"\s*(https?://[^"]*)"|'\s*(https?://[^']*)')""", re.I)
_FONT_FACE = re.compile(r"@font-face\s*\{[^{}]*\}", re.I)
_HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?![.\d])", re.I)
_DIM = re.compile(r"""(?<![\w-])(width|height)\s*[=:]\s*["']?\s*(\d+)(?![\d%])""", re.I)
_TRACK_URL = re.compile(
    r"/track(?:ing)?/open|/wf/open|/e1t/o/|/open\.(?:gif|png|php)|/(?:pixel|beacon|trk)\.(?:gif|png)|//[^/]*mailtrack", re.I)
_SAFE_SCHEMES = ("http", "https", "mailto")


_ANCHOR = re.compile(r"<a\b[^<>]*?\bhref\s*=\s*(?:\"([^\"]*)\"|'([^']*)')[^<>]*>", re.I)       # the opening tag
_ANCHOR_END = re.compile(r"</a\s*>", re.I)
_TAG = re.compile(r"<[^<>]*>")
_SHOWN_SITE = re.compile(r"(?:https?://)?(?:www\.)?((?:[a-z0-9-]+\.)+[a-z]{2,})(?:[/?#:]\S*)?", re.I)


def _url_key(url: QUrl) -> str:
    return bytes(url.toEncoded()).decode("ascii", "ignore").rstrip("/")


def _collect_link_texts(html: str) -> dict:
    """Maps each link address in a mail to the texts shown for it (to spot "bank.com" leading elsewhere)."""
    out = {}
    ends = [m.start() for m in _ANCHOR_END.finditer(html)]      # found once: a lazy `.*?</a>` per link is quadratic
    pos = 0
    for m in _ANCHOR.finditer(html):
        if m.start() < pos:
            continue
        i = bisect_left(ends, m.end())
        if i == len(ends):
            break                                                # no closing tag for this link or any later one
        text = unescape(_TAG.sub("", html[m.end():ends[i]])).strip()
        pos = ends[i]
        href = unescape(m.group(1) if m.group(1) is not None else m.group(2)).strip()
        if href and text:
            out.setdefault(_url_key(QUrl(href)), []).append(text)
    return out


def _same_site(a: str, b: str) -> bool:
    a, b = a.lower().removeprefix("www."), b.lower().removeprefix("www.")
    return a == b or a.endswith("." + b) or b.endswith("." + a)


_SHORTENERS = frozenset((
    "bit.ly", "tinyurl.com", "t.co", "ow.ly", "is.gd", "v.gd", "buff.ly", "cutt.ly", "rebrand.ly", "shorturl.at",
    "tiny.cc", "t.ly", "rb.gy", "lnkd.in", "s.id", "bl.ink", "soo.gd", "shorte.st", "adf.ly",
))


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


def _link_check(url: QUrl, texts) -> tuple:
    """Returns (host to show, warnings, notes) for a link the user is about to open."""
    host = url.host().lower()
    ace = bytes(QUrl.toAce(host)).decode("ascii", "ignore").lower() if host else ""
    warnings = []
    notes = []
    if host and _is_ip(host):
        warnings.append(T("reader_link_ip", host=host))
    elif ace and url.scheme().lower() == "http":
        notes.append(T("reader_link_http"))
    if ace and any(ace == d or ace.endswith("." + d) for d in _SHORTENERS):
        notes.append(T("reader_link_short", host=ace))
    if ace and (ace != host or "xn--" in ace):
        warnings.append(T("reader_link_idn", host=ace))
    if url.userInfo() and ace:
        warnings.append(T("reader_link_userinfo", host=ace))
    for text in texts or ():
        m = _SHOWN_SITE.fullmatch(text)
        if m and ace and not _same_site(m.group(1), ace):
            warnings.append(T("reader_link_mismatch", shown=m.group(1).lower(), real=ace))
            break
    return ace or host, warnings, notes


def _base_domain(address: str) -> str:
    return ".".join(address.rpartition("@")[2].split(".")[-2:])


def _sender_warning(row, body) -> str:
    address = (row["address"] or "").strip().lower()
    if "@" not in address:
        return "reader_warn_no_sender"
    reply = (body["reply_to"] or "").strip().lower()
    if "@" in reply and row_auth(row) == 0 and _base_domain(reply) != _base_domain(address):
        return "reader_warn_reply_to"
    return ""


def _unsub_targets(header: str) -> list:
    return [u.strip() for u in re.findall(r"<([^<>]+)>", header or "")][:6]


def _recipients(body) -> str:
    parts = []
    for key, label in (("to_addrs", "reader_to"), ("cc_addrs", "reader_cc"), ("bcc_addrs", "reader_bcc")):
        names = [name or addr for name, addr in getaddresses([body[key] or ""]) if name or addr]
        if names:
            parts.append(f"{T(label)}: {', '.join(names)}")
    return "  ·  ".join(parts)


def _size_text(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB"
    return f"{max(1, round(n / 1024))} KB"


def _has_remote(html: str) -> bool:
    return bool(_REMOTE_IMG.search(html) or _CSS_URL.search(html) or _BG_ATTR.search(html))


def _is_hidden_pixel(tag: str) -> bool:
    if _HIDDEN.search(tag):
        return True
    dims = {name.lower(): int(value) for name, value in _DIM.findall(tag)}
    return len(dims) == 2 and max(dims.values()) <= 1


def _prepare_images(html: str, remote, block_trackers: bool = True):
    files = {}
    known = {}
    urls = []
    seen = set()
    missing = set()   # counted once per picture, however many times the mail repeats it
    trackers = set()

    def tracker(src, tag=""):
        if block_trackers and (_TRACK_URL.search(src) or (tag and _is_hidden_pixel(tag))):
            trackers.add(src)
            return True
        return False

    def local(src):
        if src not in seen:
            seen.add(src)
            urls.append(src)
        got = remote.get(src) if remote is not None else None
        if got is None:
            missing.add(src)
            return None
        if src not in known:
            known[src] = f"/img/{hashlib.blake2b(got[0], digest_size=12).hexdigest()}"
            files[known[src]] = got
        return f"{mail_web.SCHEME}://mail{known[src]}"

    def img(m):
        tag = m.group(0)
        sm = _SRC_ATTR.search(tag)
        if sm is None:
            return tag
        src = unescape(next(g for g in sm.groups() if g is not None)).strip()
        low = src.lower()
        if low.startswith("data:image/"):
            return tag
        if low.startswith("//"):
            src = "https:" + src
            low = src.lower()
        if low.startswith(("http://", "https://")):
            if tracker(src, tag):
                return ""
            new = local(src)
            if new:
                # srcset/sizes are dropped: the browser would pick one of their (blocked) remote addresses over src
                return _SRCSET_ATTR.sub("", _SRC_ATTR.sub(f'src="{new}"', tag, count=1))
        return _SRCSET_ATTR.sub("", _SRC_ATTR.sub("", tag, count=1))

    def css(m):
        src = unescape(m.group(1))
        new = None if tracker(src) else local(src)
        return f"url({new})" if new else "none"

    def bg(m):
        src = unescape(m.group(2) or m.group(3)).strip()
        new = None if tracker(src) else local(src)
        return f'{m.group(1)}"{new}"' if new else ""

    html = _IMG_TAG.sub(img, _SOURCE_TAG.sub("", _FONT_FACE.sub("", html)))
    html = _BG_ATTR.sub(bg, _CSS_URL.sub(css, html))
    state = {"blocked": len(missing) if remote is None else 0, "failed": len(missing) if remote is not None else 0,
             "trackers": len(trackers)}
    return html, files, urls, state


def _tip(widget, text: str):
    attach_fluent_tip(widget, text, width=360 if len(text) > 50 else 0)


class _AttachmentCard(QFrame):
    clicked = Signal()
    hovered = Signal()
    left = Signal()

    def __init__(self, name: str, size: int):
        super().__init__()
        self.setObjectName("attCard")
        self.setFixedSize(200, 48)
        self.setCursor(Qt.PointingHandCursor)
        _tip(self, name)
        self.setStyleSheet(
            f"#attCard {{ background: rgba(255,255,255,0.05); border: 1px solid {DARK['border_faint']};"
            " border-radius: 10px; }"
            "#attCard:hover { background: rgba(255,255,255,0.10); }")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 0, 10, 0)
        lay.setSpacing(8)

        ext = os.path.splitext(name)[1][1:5].upper() or "FILE"
        badge = QLabel(ext)
        badge.setAlignment(Qt.AlignCenter)
        badge.setFixedSize(34, 32)
        badge.setStyleSheet(
            f"background: {DARK['accent']}; color: white; border-radius: 8px; font-size: 7pt; font-weight: 700;")
        lay.addWidget(badge)

        col = QVBoxLayout()
        col.setSpacing(0)
        title = Elided(name)
        title.setStyleSheet(f"color: {DARK['fg']}; font-size: 9pt; font-weight: 600; background: transparent;")
        col.addWidget(title)
        meta = QLabel(_size_text(size))
        meta.setStyleSheet(f"color: {DARK['muted_fg']}; font-size: 8pt; background: transparent;")
        col.addWidget(meta)
        lay.addLayout(col, 1)

    def enterEvent(self, e):
        super().enterEvent(e)
        self.hovered.emit()

    def leaveEvent(self, e):
        super().leaveEvent(e)
        self.left.emit()

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()


def _pen(color, width=1.5):
    return QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)


def _sun(p, c, color):
    p.setPen(_pen(color))
    p.setBrush(color)
    p.drawEllipse(c, 3.0, 3.0)
    for k in range(8):
        a = k * math.pi / 4
        p.drawLine(c + QPointF(math.cos(a) * 5.2, math.sin(a) * 5.2), c + QPointF(math.cos(a) * 7.0, math.sin(a) * 7.0))


def _moon(p, c, color):
    outer = QPainterPath()
    outer.addEllipse(c, 6.5, 6.5)
    cut = QPainterPath()
    cut.addEllipse(c + QPointF(3.4, -2.6), 5.6, 5.6)
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawPath(outer.subtracted(cut))


def _mail_off(p, c, color):
    p.setPen(_pen(color))
    p.setBrush(Qt.NoBrush)
    body = QRectF(c.x() - 7, c.y() - 5, 14, 10)
    p.drawRoundedRect(body, 1.8, 1.8)
    flap = QPainterPath()
    flap.moveTo(body.left() + 0.8, body.top() + 0.8)
    flap.lineTo(c.x(), c.y() + 1.2)
    flap.lineTo(body.right() - 0.8, body.top() + 0.8)
    p.drawPath(flap)
    p.drawLine(c + QPointF(-7.5, 7.0), c + QPointF(7.5, -7.0))


def _pdf(p, c, color):
    p.setPen(_pen(color))
    p.setBrush(Qt.NoBrush)
    x, y = c.x(), c.y()
    sheet = QPainterPath()
    sheet.moveTo(x - 5, y - 7)
    sheet.lineTo(x + 2, y - 7)
    sheet.lineTo(x + 5, y - 4)
    sheet.lineTo(x + 5, y + 7)
    sheet.lineTo(x - 5, y + 7)
    sheet.closeSubpath()
    p.drawPath(sheet)
    p.drawLine(QPointF(x + 2, y - 7), QPointF(x + 2, y - 4))
    p.drawLine(QPointF(x + 2, y - 4), QPointF(x + 5, y - 4))
    p.drawLine(QPointF(x - 2.5, y + 1), QPointF(x + 2.5, y + 1))
    p.drawLine(QPointF(x - 2.5, y + 4), QPointF(x + 2.5, y + 4))


def _eye_path(c):
    path = QPainterPath()
    path.moveTo(c.x() - 7.5, c.y())
    path.quadTo(c.x(), c.y() - 8.5, c.x() + 7.5, c.y())
    path.quadTo(c.x(), c.y() + 8.5, c.x() - 7.5, c.y())
    return path


def _eye(p, c, color):
    p.setPen(_pen(color))
    p.setBrush(Qt.NoBrush)
    p.drawPath(_eye_path(c))
    p.setBrush(color)
    p.drawEllipse(c, 2.2, 2.2)


def _eye_off(p, c, color):
    p.setPen(_pen(color))
    p.setBrush(Qt.NoBrush)
    p.drawPath(_eye_path(c))
    p.drawLine(c + QPointF(-6.5, 6.5), c + QPointF(6.5, -6.5))


class _IconSwitch(QWidget):
    toggled = Signal(bool)

    def __init__(self, left, right, parent=None):
        super().__init__(parent)
        self._icons = (left, right)
        self._right = False
        self._hover = False
        self.setFixedSize(50, 22)
        self.setCursor(Qt.PointingHandCursor)

    def set_right(self, on: bool):
        if on != self._right:
            self._right = on
            self.update()

    def enterEvent(self, event):
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self._right = not self._right
            self.update()
            self.toggled.emit(self._right)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        ink = QColor(DARK["fg"])
        track = QColor(ink)
        track.setAlpha(34 if self._hover else 20)
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(0, 0, w, h), h / 2, h / 2)
        thumb = QRectF(w / 2 if self._right else 0, 0, w / 2, h).adjusted(2, 2, -2, -2)
        fill = QColor(DARK["accent"])
        fill.setAlpha(120)
        p.setBrush(fill)
        p.drawRoundedRect(thumb, thumb.height() / 2, thumb.height() / 2)
        for i, draw in enumerate(self._icons):
            color = QColor(ink)
            color.setAlpha(235 if (i == 1) == self._right else 110)
            p.save()
            p.translate(w / 4 + i * w / 2, h / 2)
            p.scale(0.78, 0.78)
            draw(p, QPointF(0, 0), color)
            p.restore()


class _RoundButton(QWidget):
    clicked = Signal()

    def __init__(self, draw, parent=None):
        super().__init__(parent)
        self._draw = draw
        self._hover = False
        self.setFixedSize(22, 22)
        self.setCursor(Qt.PointingHandCursor)

    def enterEvent(self, event):
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        track = QColor(DARK["fg"])
        track.setAlpha(34 if self._hover else 20)
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawEllipse(QRectF(self.rect()))
        ink = QColor(DARK["fg"])
        ink.setAlpha(235 if self._hover else 150)
        p.translate(self.width() / 2, self.height() / 2)
        p.scale(0.78, 0.78)
        self._draw(p, QPointF(0, 0), ink)


class _Veil(QWidget):
    """Opaque cover in the colour of the mail view: hides the page re-laying itself out, then fades away."""

    def __init__(self, target: QWidget, color: str, hold_ms: int = 160):
        super().__init__(target.parentWidget())
        self._target = target
        self._color = QColor(color)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        target.installEventFilter(self)
        self._sync()
        self.show()
        self.raise_()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade)
        self._timer.start(hold_ms)

    def _sync(self):
        self.setGeometry(self._target.geometry())

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
            self._sync()
        return False

    def paintEvent(self, _event):
        QPainter(self).fillRect(self.rect(), self._color)

    def _fade(self):
        effect = QGraphicsOpacityEffect(self)
        effect.setOpacity(1.0)
        self.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(240)
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.InOutQuad)
        anim.finished.connect(self.dispose)
        anim.start()

    def dispose(self):
        self._target.removeEventFilter(self)
        self.hide()
        self.deleteLater()


def _clip_lines(text: str, font, width: int, max_lines: int) -> str:
    """`text` as it must be shown in a word-wrapped label `width` px wide that has room for `max_lines` lines:
    what does not fit (more lines, or one word wider than the label) ends with an ellipsis."""
    if width <= 0 or not text:
        return text
    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WordWrap)          # the way QLabel breaks lines: never inside a word
    layout.setTextOption(option)
    spans = []
    layout.beginLayout()
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        spans.append((line.textStart(), line.textLength(), line.naturalTextWidth()))
    layout.endLayout()
    for index, (start, length, natural) in enumerate(spans[:max_lines]):
        more = start + length < len(text)
        if natural > width + 1 or (index == max_lines - 1 and more):
            return text[:start] + QFontMetrics(font).elidedText(
                text[start:].replace("\n", " "), Qt.ElideRight, width)
    return text


class _SubjectLabel(QLabel):
    """The subject of the open mail: at most two lines, so that a long one does not push the mail itself out of a
    short window. The whole subject stays in the tooltip and is what Copy takes."""
    LINES = 2

    def __init__(self):
        super().__init__()
        self._full = ""
        self.setWordWrap(True)
        self.setTextFormat(Qt.PlainText)      # a subject such as "<ticket-12> failed" is text, not markup

    def set_full(self, text: str):
        self._full = text
        _tip(self, text)
        self._apply()

    def text(self) -> str:
        return self._full

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply()

    def _apply(self):
        self.ensurePolished()
        shown = _clip_lines(self._full, self.font(), self.width(), self.LINES)
        if shown != QLabel.text(self):
            self.setText(shown)


class ReaderView(QWidget):
    image_account = ""      # the account whose mail is shown: its folder on disk keeps the pictures

    attachment_requested = Signal(int)
    attachment_hovered = Signal(int, object)
    attachment_left = Signal()
    edit_requested = Signal()
    unsubscribe_mail = Signal(str, str, str)
    mailto_requested = Signal(str)
    pdf_saved = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 0, 0, 0)
        root.setSpacing(6)

        self._subject = _SubjectLabel()
        attach_label_context_menu(self._subject)
        self._subject.setStyleSheet(
            f"color: {DARK['fg']}; font-size: 15pt; font-weight: 600; background: transparent;")
        root.addWidget(self._subject)

        self._card = QFrame()
        self._card.setObjectName("senderCard")
        self._card.setStyleSheet("#senderCard { background: transparent; border: none; }")
        card_lay = QHBoxLayout(self._card)
        card_lay.setContentsMargins(0, 6, 0, 6)
        card_lay.setSpacing(14)

        self._avatar = QLabel()
        self._avatar.setFixedSize(50, 50)
        self._avatar.setAlignment(Qt.AlignCenter)
        self._avatar.setStyleSheet("background: transparent;")
        card_lay.addWidget(self._avatar, 0, Qt.AlignTop)

        info = QVBoxLayout()
        info.setSpacing(1)
        top = QHBoxLayout()
        top.setSpacing(10)
        self._from = Elided()
        self._from.setStyleSheet(f"color: {DARK['fg']}; font-size: 11pt; font-weight: 700; background: transparent;")
        top.addWidget(self._from, 1)
        self._date = QLabel()
        self._date.setStyleSheet(f"color: {DARK['muted_fg']}; font-size: 9pt; background: transparent;")
        top.addWidget(self._date, 0, Qt.AlignRight)
        info.addLayout(top)
        self._addr = QLabel()
        self._addr.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        attach_label_context_menu(self._addr)
        self._addr.setStyleSheet(f"color: {DARK['fg2']}; font-size: 9pt; background: transparent;")
        addr_row = QHBoxLayout()
        addr_row.setSpacing(4)
        addr_row.setContentsMargins(0, 8, 0, 0)
        addr_row.addWidget(self._addr, 1)
        addr_row.addStretch(0)
        self._code = ""
        self._code_btn = QPushButton()
        self._code_btn.setCursor(Qt.PointingHandCursor)
        self._code_btn.setFocusPolicy(Qt.NoFocus)
        self._code_btn.setFixedHeight(22)
        accent = QColor(DARK["accent"])
        self._code_btn.setStyleSheet(
            f"QPushButton {{ color: {DARK['accent']}; background: rgba({accent.red()},{accent.green()},{accent.blue()},0.16); "
            "border: none; border-radius: 11px; padding: 0 10px; font-size: 8.5pt; font-weight: 600; }"
            f"QPushButton:hover {{ background: rgba({accent.red()},{accent.green()},{accent.blue()},0.30); }}")
        self._code_btn.clicked.connect(self._copy_code)
        self._code_btn.hide()
        addr_row.addWidget(self._code_btn)
        self._pdf_btn = _RoundButton(_pdf)
        _tip(self._pdf_btn, T("mail_save_pdf"))
        self._pdf_btn.clicked.connect(self._save_pdf)
        self._pdf_btn.hide()
        addr_row.addWidget(self._pdf_btn)
        self._unsub_btn = _RoundButton(_mail_off)
        _tip(self._unsub_btn, T("unsub_link"))
        self._unsub_btn.clicked.connect(self._unsubscribe)
        self._unsub_btn.hide()
        addr_row.addWidget(self._unsub_btn)
        self._colors_switch = _IconSwitch(_sun, _moon)
        self._colors_switch.toggled.connect(self._on_colors_toggled)
        self._images_switch = _IconSwitch(_eye_off, _eye)
        self._images_switch.toggled.connect(self._on_images_toggled)
        addr_row.addWidget(self._colors_switch)
        addr_row.addWidget(self._images_switch)
        info.addLayout(addr_row)
        self._rcpt = Elided()
        self._rcpt.setStyleSheet(f"color: {DARK['muted_fg']}; font-size: 9pt; background: transparent;")
        info.addWidget(self._rcpt)
        card_lay.addLayout(info, 1)
        root.addWidget(self._card)

        self._notice = QLabel()
        self._notice.setWordWrap(True)
        self._notice.setTextFormat(Qt.RichText)
        self._notice.setTextInteractionFlags(Qt.LinksAccessibleByMouse)
        self._notice.linkActivated.connect(self._on_notice_link)
        self._notice.setStyleSheet(f"color: {DARK['accent']}; font-size: 9pt; background: transparent;")
        root.addWidget(self._notice)

        self._atts_box = QWidget()
        self._atts_box.setStyleSheet("background: transparent;")
        self._atts_lay = QHBoxLayout(self._atts_box)
        self._atts_lay.setContentsMargins(0, 0, 0, 0)
        self._atts_lay.setSpacing(8)
        self._atts_lay.addStretch(1)
        self._atts = QScrollArea()
        self._atts.setWidget(self._atts_box)
        self._atts.setWidgetResizable(True)
        self._atts.setFrameShape(QFrame.NoFrame)
        self._atts.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._atts.setFixedHeight(64)
        self._atts.viewport().setAutoFillBackground(False)
        self._atts.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollBar:horizontal { background: transparent; height: 8px; margin: 0; }"
            "QScrollBar::handle:horizontal { background: rgba(255,255,255,0.25); border-radius: 3px; min-width: 24px; }"
            "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }"
            "QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }")
        self._has_atts = False
        root.addWidget(self._atts)

        link = "#0b6bcb" if constants.IS_LIGHT_THEME else "#6cb6ff"
        self._view = mail_web.MailView(DARK["bg2"], DARK["fg"], link, not constants.IS_LIGHT_THEME)
        self._view.link_clicked.connect(self._on_link)
        self._view.pdf_done.connect(self._on_pdf_done)
        self._view.crashed.connect(lambda error: self._view.show_text(T("reader_error", error=error)))
        self._thaw_timer = QTimer(self)
        self._thaw_timer.setSingleShot(True)
        self._thaw_timer.setInterval(350)
        self._thaw_timer.timeout.connect(self._thaw)
        self._view.loadFinished.connect(lambda _ok: self._thaw())
        self._deadline = QTimer(self)
        self._deadline.setSingleShot(True)
        self._deadline.setInterval(1500)
        self._deadline.timeout.connect(self._on_deadline)
        self._shown = False
        self._veil = None
        self._has_page = False
        self._column = 0
        root.addWidget(self._view, 1)

        self._placeholder = QLabel(T("reader_select"))
        self._placeholder.setAlignment(Qt.AlignCenter)
        self._placeholder.setStyleSheet(f"color: {DARK['muted_fg']}; font-size: 11pt; background: transparent;")
        root.addWidget(self._placeholder, 1)

        self._draft_mode = False
        self._token = 0
        self._unsub_busy = False
        self._html = ""
        self._link_texts = None
        self._notes = []
        self._urls = []
        self._row = None
        self._remote = None
        self._loading = False
        self._state = {"blocked": 0, "failed": 0, "trackers": 0}
        self._original_colors = False
        sender_icons.hub.changed.connect(self._refresh_avatar)
        self.show_placeholder()

    def set_draft_mode(self, enabled: bool):
        self._draft_mode = enabled

    def set_menu_extras(self, provider):
        self._view.extra_items = provider

    def set_column(self, width: int):
        self._column = width
        self._fit_column()

    def _fit_column(self):
        margins = self.layout().contentsMargins()
        side = (self.width() - self._column) // 2 if self._column else 0
        left, right = (side, side) if side > 14 else (14, 0)
        if (margins.left(), margins.right()) != (left, right):
            self.layout().setContentsMargins(left, 0, right, 0)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._column:
            self._fit_column()

    def veil(self, hold_ms: int = 160):
        """Call right before the reader is resized: the new layout is shown only when it has settled."""
        if not self._view.isVisible():
            return
        if self._veil is not None and shiboken6.isValid(self._veil):
            self._veil.dispose()
        self._veil = _Veil(self._view, DARK["bg2"], hold_ms)

    def _freeze(self, ms: int = 350):
        """Header and body of the next mail appear together: the old picture stays until the new page is ready."""
        self.setUpdatesEnabled(False)
        self._thaw_timer.start(ms)

    def _thaw(self):
        self._thaw_timer.stop()
        if not self.updatesEnabled():
            self.setUpdatesEnabled(True)

    def _set_content_visible(self, visible: bool):
        for w in (self._subject, self._card, self._view):
            w.setVisible(visible)
        self._notice.setVisible(visible and bool(self._notice.text()))
        self._atts.setVisible(visible and self._has_atts)
        self._placeholder.setVisible(not visible)

    def _set_attachments(self, attachments: list):
        self.attachment_left.emit()
        while self._atts_lay.count() > 1:
            item = self._atts_lay.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        for i, (name, size) in enumerate(attachments):
            card = _AttachmentCard(name, size)
            card.clicked.connect(lambda i=i: self.attachment_requested.emit(i))
            card.hovered.connect(lambda i=i, c=card: self.attachment_hovered.emit(i, c))
            card.left.connect(self.attachment_left)
            self._atts_lay.insertWidget(i, card)
        self._has_atts = bool(attachments)

    def show_placeholder(self, text: str = ""):
        self._token += 1
        self._deadline.stop()
        self._thaw()
        self._placeholder.setText(text or T("reader_select"))
        self._set_content_visible(False)
        if self._has_page:
            self._has_page = False
            self._view.show_text("")

    def _set_header(self, row, body=None):
        self._subject.set_full(row["subject"] or T("reader_no_subject"))
        sender = row["sender"]
        address = row["address"]
        self._row = row
        self._avatar.setPixmap(avatar_for(sender, address, 48, row_auth(row)))
        name = sender or address or T("reader_no_sender")
        self._from.set_full(name)
        self._addr.setText(address if address and address != name else "")
        self._addr.setVisible(bool(self._addr.text()))
        loc = QLocale(current_lang())
        moment = QDateTime.fromSecsSinceEpoch(row["date_ts"]) if row["date_ts"] else None
        self._date.setText(loc.toString(moment, "ddd d MMM yyyy, HH:mm") if moment else "")
        _tip(self._date, loc.toString(moment, "dddd, d MMMM yyyy, HH:mm") if moment else "")
        rcpt = _recipients(body) if body is not None else ""
        self._rcpt.set_full(rcpt)
        self._rcpt.setVisible(bool(rcpt))

    def _refresh_avatar(self):
        if self._row is not None:
            self._avatar.setPixmap(avatar_for(self._row["sender"], self._row["address"], 48, row_auth(self._row)))

    def _reset_mail(self):
        self._deadline.stop()
        self._shown = False
        self._unsub_btn.hide()
        self._pdf_btn.hide()
        self._set_code("")
        self._notes = []
        self._html = ""
        self._link_texts = None
        self._urls = []
        self._remote = None
        self._loading = False
        self._unsub = ("", False)
        self._state = {"blocked": 0, "failed": 0, "trackers": 0}

    def show_loading(self, row):
        self._token += 1
        self._freeze()
        self._set_header(row)
        self._reset_mail()
        self._refresh_notice()
        self._set_attachments([])
        self._has_page = True
        self._set_content_visible(True)
        self._view.show_text(T("reader_loading"), late=True)

    def show_message(self, row, body):
        self._token += 1
        self._freeze()
        self._set_header(row, body)
        self._reset_mail()
        if self._draft_mode:
            self._notes.append(f'<a href="edit:" style="color: {DARK["accent"]};">{escape(T("reader_edit_draft"))}</a>')
        else:
            warning = _sender_warning(row, body)
            if warning:
                self._notes.append(f'<span style="color: #e57373;">&#9888; {escape(T(warning))}</span>')
        self._unsub = (body["unsub"], body["unsub_post"] > 0)
        self._unsub_btn.setVisible(bool(_unsub_targets(body["unsub"])))
        self._pdf_btn.show()
        if not self._draft_mode:
            self._set_code(find_code(row["subject"], plain_text(body["html"], body["text"])))
        if body["html"]:
            self._html = body["html"]
            auto = _has_remote(self._html) and (self._global_images() or self._is_trusted())
            known = self._cached_images() if auto else None
            if known is not None:
                self._remote = known
                self._render_html(known)
            elif auto and self._urls:
                self._loading = True
                self._refresh_notice(loading=True)
                self._freeze(self._deadline.interval() + 400)
                self._deadline.start()
                self._fetch_images()
            else:
                self._loading = False
                self._render_html(None)
        else:
            if body["text"]:
                self._view.show_text(body["text"], linkify=True)
            else:
                self._view.show_text(T("reader_no_content"))
            self._refresh_notice()
        self._set_attachments(json.loads(body["attachments"] or "[]"))
        self._has_page = True
        self._set_content_visible(True)

    def _cached_images(self):
        urls = _prepare_images(self._html, None, setting_flag(load_settings(), "block_trackers", True))[2]
        self._urls = urls
        return remote_images.cached(urls, self.image_account)

    def _on_deadline(self):
        if self._loading and not self._shown and self._html:
            self._render_html(None, loading=True)

    def _global_images(self) -> bool:
        return setting_flag(load_settings(), "show_images", False)

    def _sender_key(self) -> str:
        return (self._row["address"] or "").strip().lower() if self._row is not None else ""

    def _is_trusted(self) -> bool:
        key = self._sender_key()
        if not key:
            return False
        trusted = load_image_senders()
        return key in trusted or sender_trust_key(key) in trusted

    def _set_trusted(self, on: bool):
        address = self._sender_key()
        if not address:
            return
        key = sender_trust_key(address)
        trusted = [x for x in load_image_senders() if x not in (address, key)]
        save_image_senders(trusted + [key] if on else trusted)

    def _refresh_notice(self, loading: bool = False):
        notes = list(self._notes)
        shown = loading or self._remote is not None
        self._notice.setText("<br>".join(notes))
        self._notice.setVisible(bool(notes))
        has_html = bool(self._html)
        dark = not constants.IS_LIGHT_THEME
        self._colors_switch.setVisible(has_html and dark)
        self._colors_switch.set_right(not self._original_colors)
        _tip(self._colors_switch, T("reader_adapted_colors" if self._original_colors else "reader_original_colors"))
        eye = has_html and bool(self._urls) and not self._global_images()
        self._images_switch.setVisible(eye)
        if eye:
            self._images_switch.set_right(shown)
            if self._sender_key():
                tip = T("reader_untrust_sender" if self._is_trusted() else "reader_trust_sender")
            else:
                tip = T("reader_images_hide_once" if shown else "reader_images_show_once")
            if not shown and self._state["blocked"]:
                tip = T("reader_blocked", n=self._state["blocked"]) + "\n" + tip
            if not loading and self._state["failed"]:
                tip = T("reader_images_failed", n=self._state["failed"]) + "\n" + tip
            _tip(self._images_switch, tip)

    def _render_html(self, remote, loading: bool = False, animate: bool = True):
        html, files, urls, state = _prepare_images(self._html, remote, setting_flag(load_settings(), "block_trackers", True))
        if remote is None:
            self._urls = urls
        self._state = state
        self._view.show_html(linkify_html(html), files, adapt=not self._original_colors, animate=animate and not self._shown)
        self._shown = True
        self._refresh_notice(loading)

    def _start_images(self):
        self._refresh_notice(loading=True)
        self._fetch_images()

    def _fetch_images(self):
        self._loading = True
        fetcher = remote_images.ImageFetcher(self._token, self._urls, self, account=self.image_account)
        fetcher.done.connect(self._on_images)
        fetcher.finished.connect(fetcher.deleteLater)
        register_qthread(fetcher)
        fetcher.start()

    def _on_images(self, token: int, images: dict):
        if token == self._token and self._html:
            self._loading = False
            self._remote = images
            self._deadline.stop()
            self._render_html(images)

    def show_error(self, row, error: str):
        self._token += 1
        self._freeze()
        self._set_header(row)
        self._reset_mail()
        self._refresh_notice()
        self._set_attachments([])
        self._view.show_text(T("reader_error", error=error))
        self._has_page = True
        self._set_content_visible(True)

    def _set_code(self, code: str):
        self._code = code
        self._code_btn.setText(T("code_copy", code=code))
        self._code_btn.setVisible(bool(code))

    def _copy_code(self):
        code = self._code
        if not code:
            return
        QApplication.clipboard().setText(code)
        self._code_btn.setText(T("code_copied", code=code))
        QTimer.singleShot(1500, lambda: self._set_code(self._code) if shiboken6.isValid(self) else None)

    def _save_pdf(self):
        if self._row is None:
            return
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", self._row["subject"] or T("reader_no_subject")).strip(" .")[:80]
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        with quiet_faulthandler():
            path, _filter = QFileDialog.getSaveFileName(
                self, T("mail_save_pdf"), os.path.join(folder, (name or "mail") + ".pdf"), "PDF (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        self._view.save_pdf(path)

    def _on_pdf_done(self, path: str, ok: bool):
        if ok:
            self.pdf_saved.emit(T("mail_pdf_saved", name=os.path.basename(path)))
        else:
            HOTSDialog.error(self, T("mail_save_pdf"), T("mail_pdf_failed"))

    def _on_notice_link(self, href: str):
        if href == "edit:":
            self.edit_requested.emit()

    def _unsubscribe(self):
        header, one_click = self._unsub
        urls = _unsub_targets(header)
        https = next((u for u in urls if u.lower().startswith("https://")), "")
        web = https or next((u for u in urls if u.lower().startswith("http://")), "")
        mail = next((u for u in urls if u.lower().startswith("mailto:")), "")
        sender = (self._row["sender"] or self._row["address"]) if self._row is not None else ""
        if one_click and https and remote_images.is_safe_url(https):
            if self._unsub_busy:
                return
            host = urlsplit(https).hostname
            if HOTSDialog.ask(self, T("unsub_title"), T("unsub_confirm", sender=sender, host=host)):
                self._unsub_busy = True
                token = self._token
                worker = remote_images.UnsubscribePost(https, self)
                worker.done.connect(lambda error: self._on_unsubscribed(error, sender, host, token))
                worker.finished.connect(worker.deleteLater)
                register_qthread(worker)
                worker.start()
        elif web:
            self._on_link(QUrl(web))
        elif mail:
            parts = urlsplit(mail)
            to = unquote(parts.path).split(",")[0].strip()
            if "@" not in to:
                return
            query = parse_qs(parts.query)
            subject = " ".join(query.get("subject", [""])[0].split())[:200]
            text = query.get("body", [""])[0][:500]
            if HOTSDialog.ask(self, T("unsub_title"), T("unsub_mail_confirm", sender=sender, to=to)):
                self.unsubscribe_mail.emit(to, subject, text)

    def _on_unsubscribed(self, error: str, sender: str, host: str, token: int):
        self._unsub_busy = False
        if error:
            HOTSDialog.error(self, T("unsub_title"), T("unsub_failed", error=friendly(error, details=True)))
            return
        if token == self._token:
            self._unsub_btn.hide()
        HOTSDialog.info(self, T("unsub_title"), T("unsub_done", sender=sender, host=host))

    def _on_colors_toggled(self, adapted: bool):
        self._original_colors = not adapted
        self._render_html(self._remote, self._loading, animate=False)

    def _on_images_toggled(self, on: bool):
        self._set_trusted(on)
        if on:
            if self._remote is None and not self._loading:
                self._start_images()
        else:
            self._token += 1
            self._loading = False
            self._remote = None
            self._render_html(None, animate=False)

    def _on_link(self, url: QUrl):
        scheme = url.scheme().lower()
        if scheme not in _SAFE_SCHEMES:
            return
        if scheme == "mailto":
            self.mailto_requested.emit(url.toString(QUrl.FullyEncoded))
            return
        if self._link_texts is None:
            self._link_texts = _collect_link_texts(self._html)
        host, warnings, notes = _link_check(url, self._link_texts.get(_url_key(url)))
        shortened = any(host == d or host.endswith("." + d) for d in _SHORTENERS)
        if warnings or shortened or setting_flag(load_settings(), "confirm_links", False):
            if not LinkDialog.ask(self, url, host, warnings, notes):
                return
        QDesktopServices.openUrl(url)
