import base64
import colorsys
import functools
import itertools
import mimetypes
import os
import re
from html import escape
from urllib.parse import unquote, unquote_to_bytes

from PySide6.QtCore import (
    QBuffer, QElapsedTimer, QEvent, QIODevice, QMarginsF, QPoint, QPointF, QStandardPaths, Qt, QTimer, QUrl, Signal,
)
from PySide6.QtGui import QColor, QCursor, QFontMetrics, QImage, QImageReader, QPageLayout, QPageSize, QPainter, QWheelEvent
from PySide6.QtWebEngineCore import (
    QWebEngineContextMenuRequest, QWebEnginePage, QWebEngineProfile, QWebEngineSettings, QWebEngineUrlRequestJob, QWebEngineUrlScheme,
    QWebEngineUrlSchemeHandler,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QWidget
from shiboken6 import delete, isValid

from . import log as _log
from .constants import DARK
from .i18n import T
from .icons import FIF
from .linkify import linkify_text
from .widgets_qt import HOTSContextMenu

log = _log.get("mail_web")

SCHEME = "hotsmail"
_CSP = "default-src 'none'; img-src hotsmail: data:; style-src 'unsafe-inline'"
_ATTR = QWebEngineSettings.WebAttribute
_OFF = (
    "JavascriptEnabled", "JavascriptCanOpenWindows", "JavascriptCanAccessClipboard", "PluginsEnabled", "WebGLEnabled",
    "Accelerated2dCanvasEnabled", "LocalContentCanAccessRemoteUrls", "LocalContentCanAccessFileUrls", "ErrorPageEnabled",
    "DnsPrefetchEnabled", "HyperlinkAuditingEnabled", "NavigateOnDropEnabled", "PdfViewerEnabled", "AllowRunningInsecureContent",
    "FullScreenSupportEnabled", "ScreenCaptureEnabled", "WebRTCPublicInterfacesOnly", "AllowGeolocationOnInsecureOrigins",
    "AutoLoadIconsForPage", "TouchIconsEnabled",
)
_counter = itertools.count(1)


# Dark "adapt" mode: colours written in the message (backgrounds, text, borders) are remapped to the dark theme
# in the HTML itself. Pictures are never touched, so they show exactly as the sender made them, and no CSS filter
# is involved (a filter over a long message makes the software renderer drop tiles while scrolling).
_COLOR_PROPS = frozenset((
    "color", "background", "background-color", "background-image", "border", "border-color", "border-top",
    "border-right", "border-bottom", "border-left", "border-top-color", "border-right-color",
    "border-bottom-color", "border-left-color", "outline", "outline-color", "text-decoration-color"))
_FG_PROPS = frozenset(("color", "text-decoration-color"))
_FG_ATTRS = frozenset(("color", "text", "link", "vlink", "alink"))
_NOT_COLORS = frozenset(("transparent", "inherit", "initial", "unset", "none", "currentcolor", "auto"))
_TOKEN = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)|hsla?\([^)]*\)|[A-Za-z]+")
_NUM = re.compile(r"[-+]?\d*\.?\d+%?")
_CSS_URL = re.compile(r"(url\([^)]*\))", re.I)
_DECL = re.compile(r"([\w-]+)(\s*:\s*)([^;{}]+)")
_STYLE_OPEN = re.compile(r"<style[^<>]*>", re.I)
_STYLE_CLOSE = re.compile(r"</style>", re.I)
_TAG = re.compile(r"<[a-zA-Z][^<>]*>")          # a tag never contains "<": unclosed ones then cost almost nothing
_ATTR_STYLE = re.compile(r"""(\sstyle\s*=\s*)("[^"]*"|'[^']*')""", re.I)
_ATTR_COLOR = re.compile(r"""(\s)(bgcolor|color|text|link|vlink|alink)\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""", re.I)


def _parse_color(text: str):
    """(r, g, b, alpha) with r, g, b in 0..255, or None when `text` is not a colour."""
    t = text.strip().lower()
    if not t or t in _NOT_COLORS:
        return None
    if t.startswith("#"):
        h = t[1:]
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h)
        if len(h) not in (6, 8):
            return None
        try:
            r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
            return r, g, b, (int(h[6:8], 16) / 255 if len(h) == 8 else 1.0)
        except ValueError:
            return None
    if t.startswith(("rgb", "hsl")):
        nums = _NUM.findall(t[t.index("(") + 1:])
        if len(nums) < 3:
            return None
        try:
            alpha = 1.0
            if len(nums) > 3:
                alpha = float(nums[3].rstrip("%")) / (100 if nums[3].endswith("%") else 1)
            if t.startswith("rgb"):
                r, g, b = (float(n[:-1]) * 2.55 if n.endswith("%") else float(n) for n in nums[:3])
            else:
                hue = float(nums[0].rstrip("%")) % 360 / 360
                sat, lig = (float(n.rstrip("%")) / 100 for n in nums[1:3])
                r, g, b = (v * 255 for v in colorsys.hls_to_rgb(hue, max(0, min(1, lig)), max(0, min(1, sat))))
        except ValueError:
            return None
        return (max(0, min(255, round(r))), max(0, min(255, round(g))), max(0, min(255, round(b))),
                max(0.0, min(1.0, alpha)))
    if t.isalpha():
        c = QColor(t)
        if c.isValid():
            return c.red(), c.green(), c.blue(), 1.0
    return None


def _lightness(color: str) -> float:
    parsed = _parse_color(color)
    return colorsys.rgb_to_hls(*(v / 255 for v in parsed[:3]))[1] if parsed else 0.5


@functools.lru_cache(maxsize=4096)
def _recolor(token: str, lo: float, hi: float, text: bool) -> str:
    parsed = _parse_color(token)
    if parsed is None:
        return token
    r, g, b, a = parsed
    h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    # Only the "wrong" half is changed: light backgrounds and dark text. A dark background (e.g. a black
    # newsletter) and light text on it already fit the dark theme and stay as the sender made them.
    if (l >= 0.5) if text else (l < 0.5):
        return token
    # white -> the panel's background lightness, black -> its text lightness
    r, g, b = (round(v * 255) for v in colorsys.hls_to_rgb(h, lo + (1 - l) * (hi - lo), s))
    return f"rgba({r},{g},{b},{a:.3g})" if a < 1 else f"#{r:02x}{g:02x}{b:02x}"


def _recolor_value(value: str, lo: float, hi: float, text: bool) -> str:
    parts = _CSS_URL.split(value)
    for i in range(0, len(parts), 2):
        parts[i] = _TOKEN.sub(lambda m: _recolor(m.group(0), lo, hi, text), parts[i])
    return "".join(parts)


def _recolor_decls(css: str, lo: float, hi: float) -> str:
    def decl(m):
        prop = m.group(1).lower()
        if prop not in _COLOR_PROPS:
            return m.group(0)
        return m.group(1) + m.group(2) + _recolor_value(m.group(3), lo, hi, prop in _FG_PROPS)
    return _DECL.sub(decl, css)


def _map_style_blocks(html: str, fn) -> str:
    """`fn` applied to the text of every <style>...</style>; linear even when blocks are never closed."""
    out, pos = [], 0
    for m in _STYLE_OPEN.finditer(html):
        if m.start() < pos:
            continue
        close = _STYLE_CLOSE.search(html, m.end())
        if close is None:
            break                       # this block has no end, and neither would a later one
        out += [html[pos:m.end()], fn(html[m.end():close.start()])]
        pos = close.start()
    out.append(html[pos:])
    return "".join(out)


def _darken(html: str, lo: float, hi: float) -> str:

    def style_attr(m):
        raw = m.group(2)
        return m.group(1) + raw[0] + _recolor_decls(raw[1:-1], lo, hi) + raw[-1]

    def color_attr(m):
        raw = m.group(3)
        quote = raw[0] if raw[0] in "\"'" else ""
        value = raw.strip("\"'").strip()
        if re.fullmatch(r"[0-9a-fA-F]{6}", value):
            value = "#" + value
        text = m.group(2).lower() in _FG_ATTRS
        return f"{m.group(1)}{m.group(2)}={quote}{_recolor_value(value, lo, hi, text)}{quote}"

    def tag(m):
        t = m.group(0)
        low = t.lower()
        if "style" in low:
            t = _ATTR_STYLE.sub(style_attr, t)
        if "color" in low or "text" in low or "link" in low:
            t = _ATTR_COLOR.sub(color_attr, t)
        return t

    return _TAG.sub(tag, _map_style_blocks(html, lambda css: _recolor_decls(css, lo, hi)))


def prepare() -> None:
    """Must run before the QApplication is created."""
    os.environ.setdefault("QT_QUICK_BACKEND", "software")
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    if "--disable-gpu" not in flags:
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (flags + " --disable-gpu --disable-gpu-compositing").strip()
    scheme = QWebEngineUrlScheme(SCHEME.encode())
    scheme.setSyntax(QWebEngineUrlScheme.Syntax.Host)
    scheme.setFlags(QWebEngineUrlScheme.Flag.SecureScheme)
    QWebEngineUrlScheme.registerScheme(scheme)


class _Handler(QWebEngineUrlSchemeHandler):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.files = {}

    def requestStarted(self, job):
        item = self.files.get(job.requestUrl().path())
        if item is None:
            job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
            return
        data, mime = item
        buf = QBuffer(job)
        buf.setData(data)
        buf.open(QIODevice.ReadOnly)
        job.reply(mime, buf)


class _Catcher(QWebEnginePage):
    def __init__(self, owner):
        super().__init__(owner.profile(), owner)
        self._owner = owner

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        self._owner.link_clicked.emit(url)
        QTimer.singleShot(0, self.deleteLater)
        return False


class _Page(QWebEnginePage):
    link_clicked = Signal(QUrl)

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        if nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
            if is_main_frame:
                self.link_clicked.emit(url)
            return False
        return is_main_frame and url.scheme() == SCHEME

    def createWindow(self, _type):
        return _Catcher(self)


class _EdgeCover(QWidget):
    """A 1 px frame in the page colour above the web view: the engine sometimes leaves a hairline of the previously
    shown mail along the edges after a resize or a fractional-scaling rounding, and this hides it."""

    def __init__(self, color: str):
        super().__init__()
        self._color = QColor(color)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, _event):
        p = QPainter(self)
        r, c = self.rect(), self._color
        p.fillRect(r.left(), r.top(), r.width(), 1, c)
        p.fillRect(r.left(), r.bottom(), r.width(), 1, c)
        p.fillRect(r.left(), r.top(), 1, r.height(), c)
        p.fillRect(r.right(), r.top(), 1, r.height(), c)


class MailView(QWebEngineView):
    link_clicked = Signal(QUrl)
    crashed = Signal(str)
    pdf_done = Signal(str, bool)
    extra_items = None

    def __init__(self, bg: str, fg: str, link: str, dark: bool, parent=None):
        super().__init__(parent)
        self._dark = dark
        self._lo, self._hi = _lightness(bg), _lightness(fg)
        self._css = (
            f"html{{background:{bg};color:{fg};min-height:100%}}"
            f"body{{margin:0;padding:10px 12px;min-height:100vh;box-sizing:border-box;overflow-wrap:anywhere;"
            f"font:14px 'Segoe UI',sans-serif}}"
            f"a{{color:{link}}}img{{max-width:100%;height:auto}}"
            "html{scrollbar-width:thin;scrollbar-color:rgba(128,128,128,.55) transparent}")
        profile = QWebEngineProfile()
        self._profile = profile
        profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.NoCache)
        profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
        self._handler = _Handler(profile)
        profile.installUrlSchemeHandler(SCHEME.encode(), self._handler)
        page = _Page(profile)
        self._page = page
        page.link_clicked.connect(self.link_clicked)
        page.renderProcessTerminated.connect(lambda status, code: self.crashed.emit(f"{status.name} ({code})"))
        self._hover_link = ""
        self._status = None
        self._edges = None
        self._plain_body = ""
        self._print_page = None
        page.linkHovered.connect(self._on_link_hover)
        page.setBackgroundColor(QColor(bg))
        settings = page.settings()
        for name in _OFF:
            attr = getattr(_ATTR, name, None)
            if attr is not None:
                settings.setAttribute(attr, False)
        settings.setAttribute(_ATTR.ScrollAnimatorEnabled, True)
        self.setPage(page)
        self.setStyleSheet(f"background: {bg};")
        QApplication.instance().aboutToQuit.connect(self._release)

        self._auto_origin = None
        self._auto_sending = False
        self._auto_acc = 0.0
        self._auto_clock = QElapsedTimer()
        self._auto_held = QElapsedTimer()
        self._auto_timer = QTimer(self)
        self._auto_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._auto_timer.setInterval(16)
        self._auto_timer.timeout.connect(self._auto_tick)
        self.loadStarted.connect(self._auto_stop)
        self.loadFinished.connect(lambda _ok: self._hook())

        # Created last (event()/eventFilter() rely on the attributes above), without a parent and attached
        # afterwards: a half-constructed child inside event() makes PySide return NULL.
        self._status = QLabel()
        self._status.setParent(self)
        self._status.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._status.setStyleSheet(
            f"QLabel{{background:{bg};color:{fg};border:1px solid rgba(128,128,128,.55);"
            "border-left:none;border-bottom:none;padding:2px 8px;font:9pt 'Segoe UI'}")
        self._status.hide()
        self.loadStarted.connect(self._status.hide)
        self._edges = _EdgeCover(bg)
        self._edges.setParent(self)
        self._edges.setGeometry(self.rect())
        self._edges.show()
        self._edges.raise_()

    def _on_link_hover(self, url: str):
        self._hover_link = url
        self._show_status(url if url.startswith(("http", "mailto")) else "")

    # Short status line in the bottom corner (like a browser/eM Client) instead of a tooltip with the whole URL.
    def _show_status(self, url: str):
        label = self._status
        if label is None:
            return
        if not url:
            label.hide()
            return
        max_w = max(120, int(self.width() * 0.6))
        fm = QFontMetrics(label.font())
        label.setText(fm.elidedText(url, Qt.TextElideMode.ElideRight, max_w - 18))
        label.adjustSize()
        label.setFixedWidth(min(label.width(), max_w))
        self._place_status()
        label.show()
        label.raise_()

    def _place_status(self):
        label = self._status
        y = self.height() - label.height()
        label.move(0, y)
        # keep the cursor from sitting under the bar: jump to the other corner
        if label.geometry().contains(self.mapFromGlobal(QCursor.pos())):
            label.move(self.width() - label.width(), y)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._edges is not None:
            self._edges.setGeometry(self.rect())
            self._edges.raise_()
        if self._status is not None and self._status.isVisible():
            self._place_status()

    def _hook(self):
        if self._edges is not None:
            self._edges.raise_()
            self._edges.update()
        target = self.focusProxy()
        if target is not None:
            target.installEventFilter(self)

    def event(self, e):
        if e.type() in (QEvent.Type.ChildAdded, QEvent.Type.ChildPolished):
            child = e.child()
            if (child is not None and child is not self._status and child is not self._edges
                    and child.isWidgetType()):
                child.installEventFilter(self)
        return super().event(e)

    def hideEvent(self, e):
        self._auto_stop()
        if self._status is not None:
            self._status.hide()
        super().hideEvent(e)

    # Middle-click autoscroll is done here (the engine's own one steps in jumps): the page is moved by
    # small pixel wheel events whose speed grows smoothly with the cursor's distance from the click.
    def eventFilter(self, obj, ev):
        kind = ev.type()
        if self._auto_origin is None:
            if (kind == QEvent.Type.MouseButtonPress and ev.button() == Qt.MouseButton.MiddleButton
                    and not self._hover_link and self._page.contentsSize().height() > self.height() + 1):
                self._auto_start(ev.globalPosition().toPoint())
                return True
            return False
        if kind == QEvent.Type.MouseButtonPress:
            self._auto_stop()
            return True
        if kind == QEvent.Type.MouseButtonRelease:
            if ev.button() == Qt.MouseButton.MiddleButton and self._auto_held.elapsed() > 350:
                self._auto_stop()
            return True
        if kind in (QEvent.Type.KeyPress, QEvent.Type.Wheel) and not self._auto_sending:
            self._auto_stop()
        return False

    def _auto_start(self, origin: QPoint):
        self._auto_origin = origin
        self._auto_acc = 0.0
        self._auto_held.start()
        self._auto_clock.start()
        QApplication.setOverrideCursor(Qt.CursorShape.SizeVerCursor)
        self._auto_timer.start()

    def _auto_stop(self, *_args):
        if self._auto_origin is None:
            return
        self._auto_origin = None
        self._auto_timer.stop()
        QApplication.restoreOverrideCursor()

    def _auto_tick(self):
        if self._auto_origin is None:
            return
        if not self.isVisible() or not self.window().isActiveWindow():
            self._auto_stop()
            return
        dt = self._auto_clock.restart() / 1000.0
        distance = QCursor.pos().y() - self._auto_origin.y()
        beyond = abs(distance) - 10
        if beyond <= 0:
            return
        speed = min(4000.0, 9.0 * beyond ** 1.1)
        self._auto_acc += speed * dt * (1 if distance > 0 else -1)
        pixels = int(self._auto_acc)
        if not pixels:
            return
        self._auto_acc -= pixels
        target = self.focusProxy() or self
        center = target.rect().center()
        delta = QPoint(0, -pixels)
        wheel = QWheelEvent(QPointF(center), QPointF(target.mapToGlobal(center)), delta, delta,
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        self._auto_sending = True
        try:
            QApplication.sendEvent(target, wheel)
        finally:
            self._auto_sending = False

    def _release(self):
        if self._print_page is not None and isValid(self._print_page):
            delete(self._print_page)
        if isValid(self._page):
            self.setPage(None)
            delete(self._page)
        if isValid(self._profile):
            delete(self._profile)

    def _image_data(self, url: QUrl):
        if url.scheme() == "data":
            header, _sep, payload = url.toString(QUrl.ComponentFormattingOption.FullyEncoded).partition(",")
            mime = header[5:].split(";")[0] or "image/png"
            try:
                data = base64.b64decode(unquote(payload)) if header.endswith(";base64") else unquote_to_bytes(payload)
            except ValueError:
                return None
            return data, mime
        item = self._handler.files.get(url.path())
        if item is None:
            return None
        data, mime = item
        return data, mime.decode() if isinstance(mime, bytes) else str(mime)

    @staticmethod
    def _image_extension(data: bytes, mime: str) -> str:
        buf = QBuffer()
        buf.setData(data)
        buf.open(QIODevice.OpenModeFlag.ReadOnly)
        fmt = bytes(QImageReader.imageFormat(buf)).decode("ascii", "ignore").lower()
        known = {"jpeg": ".jpg", "jpg": ".jpg", "png": ".png", "gif": ".gif", "webp": ".webp", "bmp": ".bmp",
                 "svg": ".svg", "tiff": ".tif", "ico": ".ico", "avif": ".avif"}
        if fmt in known:
            return known[fmt]
        by_mime = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp",
                   "image/bmp": ".bmp", "image/svg+xml": ".svg", "image/avif": ".avif"}
        return by_mime.get(mime) or mimetypes.guess_extension(mime) or ".png"

    def _save_image(self, data: bytes, mime: str, name: str):
        ext = self._image_extension(data, mime)
        stem = os.path.splitext(unquote(name.rsplit("/", 1)[-1]))[0]
        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .") or "image"
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
        label = f"{ext[1:].upper()} (*{ext})"
        path, _filter = QFileDialog.getSaveFileName(
            self.window(), T("reader_save_image"), os.path.join(folder, stem + ext), label, label)
        if not path:
            return
        if not os.path.splitext(path)[1]:
            path += ext
        try:
            with open(path, "wb") as handle:
                handle.write(data)
        except OSError as e:
            log.warning("Could not save the image: %s", _log.explain(e))

    def contextMenuEvent(self, event):
        request = self.lastContextMenuRequest()
        accent = DARK["accent"]
        images, links, text = [], [], []
        if request is not None:
            if request.mediaType() == QWebEngineContextMenuRequest.MediaType.MediaTypeImage:
                got = self._image_data(request.mediaUrl())
                if got is not None:
                    data, mime = got
                    name = request.mediaUrl().path()
                    image = QImage.fromData(data)
                    if not image.isNull():
                        images.append((FIF.COPY, accent, T("reader_copy_image"),
                                       lambda: QApplication.clipboard().setImage(image)))
                    images.append((FIF.SAVE, accent, T("reader_save_image"),
                                   lambda: self._save_image(data, mime, name)))
            link = request.linkUrl()
            if link.isValid() and link.scheme() in ("http", "https", "mailto"):
                links.append((FIF.GLOBE, accent, T("reader_link_title"), lambda: self.link_clicked.emit(link)))
                links.append((FIF.COPY, accent, T("reader_copy_link"),
                              lambda: QApplication.clipboard().setText(link.toString())))
            if request.selectedText():
                text.append((FIF.COPY, accent, T("ctx_copy"),
                             lambda: self.triggerPageAction(QWebEnginePage.WebAction.Copy)))
        text.append((FIF.DOCUMENT, accent, T("ctx_select_all"),
                     lambda: self.triggerPageAction(QWebEnginePage.WebAction.SelectAll)))
        items = []
        for group in (images, links, text, self.extra_items() if self.extra_items else []):
            if group:
                items += ([None] if items else []) + group
        menu = HOTSContextMenu(self, items)
        self._context_menu = menu
        menu.popup(event.globalPos())

    def save_pdf(self, path: str):
        css = ("*{-webkit-print-color-adjust:exact;print-color-adjust:exact}html{background:#fff;color:#000}"
               "body{margin:0;overflow-wrap:anywhere;font:14px 'Segoe UI',sans-serif}a{color:#0b6bcb}"
               "img{max-width:100%;height:auto}")
        document = (f'<!DOCTYPE html><html><head><meta charset="utf-8">'
                    f'<meta http-equiv="Content-Security-Policy" content="{_CSP}">'
                    f'<style>{css}</style></head><body>{self._plain_body}</body></html>')
        self._handler.files["/print"] = (document.encode("utf-8"), b"text/html")
        if self._print_page is not None and isValid(self._print_page):
            delete(self._print_page)
        page = self._print_page = _Page(self._profile)
        settings = page.settings()
        for name in _OFF:
            attr = getattr(_ATTR, name, None)
            if attr is not None:
                settings.setAttribute(attr, False)
        layout = QPageLayout(QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Portrait,
                             QMarginsF(15, 15, 15, 15), QPageLayout.Unit.Millimeter)
        page.loadFinished.connect(lambda ok: page.printToPdf(path, layout) if ok else self.pdf_done.emit(path, False))
        page.pdfPrintingFinished.connect(self.pdf_done)
        page.load(QUrl(f"{SCHEME}://mail/print?{next(_counter)}"))

    def _load(self, body: str, files: dict, mode: str, fade: str = ""):
        self._plain_body = body
        original = ("html{background:#fff;color:#000}a{color:#0b6bcb}" if mode == "original" and self._dark else "")
        if self._dark and mode == "adapt":
            body = _darken(body, self._lo, self._hi)
        if fade:
            original += f"@keyframes hm-in{{from{{opacity:0}}to{{opacity:1}}}}html{{animation:hm-in {fade}}}"
        document = (f'<!DOCTYPE html><html><head><meta charset="utf-8">'
                    f'<meta http-equiv="Content-Security-Policy" content="{_CSP}">'
                    f'<base target="_self"><style>{self._css}{original}</style></head><body>{body}</body></html>')
        dark_attr = getattr(_ATTR, "ForceDarkMode", None)
        if dark_attr is not None:
            self.page().settings().setAttribute(dark_attr, False)
        files = dict(files)
        files["/body"] = (document.encode("utf-8"), b"text/html")
        self._handler.files = files
        self.load(QUrl(f"{SCHEME}://mail/body?{next(_counter)}"))

    def show_html(self, html: str, files: dict | None = None, adapt: bool = True, animate: bool = True):
        self._load(html, files or {}, "adapt" if adapt else "original", ".22s ease-out" if animate else "")

    def show_text(self, text: str, linkify: bool = False, late: bool = False):
        body = linkify_text(text) if linkify else escape(text)
        fade = ".3s ease-out .4s both" if late else ".22s ease-out"
        self._load(f'<pre style="white-space:pre-wrap;font:inherit;margin:0">{body}</pre>', {}, "text", fade)
