"""Sender pictures shown instead of plain letters.

Kinds, in order of priority (all cached on disk):
  * a photo chosen by hand in Contacts (m_*.png, never touched by the Google sync),
  * the picture chosen for one of our own accounts (Account page),
  * the sender's photo from the user's own Google Contacts (see google_contacts.py), and
  * the logo of the sender's domain (optional - Options -> Advanced; from the DuckDuckGo or Google icon
    service), only for mail whose sender our mail server verified (see sync._authenticated).
Free mail providers get no logo (it says nothing about the person).
"""
import hashlib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from math import ceil

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QThread, Qt, Signal, Slot
from PySide6.QtGui import QColor, QGuiApplication, QImage, QImageReader, QPainter, QPainterPath, QPen, QPixmap

from . import accounts, db, google_contacts, remote_images
from .bg_tasks import is_shutting_down, register_qthread
from .constants import SETTINGS_PATH, load_settings, save_settings, setting_flag
from .contact_photo import account_photo
from . import log as _log

log = _log.get("icons")

_DIR = SETTINGS_PATH.parent / "icons_v2"
_DDG = "https://icons.duckduckgo.com/ip3/{}.ico"
_GOOGLE = "https://www.google.com/s2/favicons?sz=128&domain={}"
SOURCES = ("ddg", "google")     # where logos come from (Options -> Advanced)
_MISS_DAYS = 7
_MAX_QUEUE = 300
_DOMAIN = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")
_SLD = {"co", "com", "org", "net", "gov", "edu", "ac"}

FREEMAIL = frozenset("""
gmail.com googlemail.com outlook.com hotmail.com live.com msn.com yahoo.com ymail.com
icloud.com me.com mac.com aol.com proton.me protonmail.com pm.me gmx.com gmx.net gmx.de
gmx.at gmx.ch gmx.fr mail.com wp.pl o2.pl onet.pl onet.eu interia.pl interia.eu op.pl
poczta.fm tlen.pl gazeta.pl vp.pl yandex.com yandex.ru mail.ru web.de t-online.de
freenet.de orange.fr free.fr laposte.net wanadoo.fr sfr.fr hotmail.fr hotmail.es hotmail.de
live.fr outlook.fr outlook.de outlook.es yahoo.fr yahoo.de yahoo.es yahoo.pl yahoo.co.uk
hotmail.co.uk
""".split())

_logo_on = None
_mem: dict = {}
_pix: dict = {}
_pending: set = set()
_queue: list = []
_lock = threading.Lock()
_worker = None


class _Hub(QObject):
    changed = Signal()

    @Slot(str)
    def on_done(self, ident: str):
        _pending.discard(ident)
        _mem.pop(ident, None)
        _pix.clear()
        self.changed.emit()

    @Slot()
    def on_finished(self):
        global _worker
        _worker = None
        if _queue:
            _start_worker()


hub = _Hub()


def refresh_settings():
    """Re-reads the options (call after one of them changed) and repaints."""
    global _logo_on
    _logo_on = setting_flag(load_settings(), "sender_icons", True)
    _pix.clear()
    hub.changed.emit()


def _options() -> bool:
    global _logo_on
    if _logo_on is None:
        _logo_on = setting_flag(load_settings(), "sender_icons", True)
    return _logo_on


def icon_source() -> str:
    """\"ddg\" (default) or \"google\". Anything else in the settings file (older versions also had the
    sender's website) means the default."""
    value = str(load_settings().get("sender_icons_source", "")).strip().lower()
    return value if value in SOURCES else "ddg"


def set_icon_source(source: str):
    """Saves the choice, forgets the logos fetched from the previous source and fetches them again."""
    if source not in SOURCES or source == icon_source():
        return
    settings = load_settings()
    settings["sender_icons_source"] = source
    settings.pop("sender_icons_visit_sites", None)   # option of older versions (the sender's website)
    save_settings(settings)
    with _lock:
        _queue.clear()
    try:
        for old in _DIR.glob("d_*"):
            old.unlink(missing_ok=True)
    except OSError:
        log.exception("Could not clear the cached logos")
    for ident in [i for i in _mem if i.startswith("d:")]:
        _mem.pop(ident, None)
    _pix.clear()
    hub.changed.emit()


def _domain_of(address: str) -> str:
    domain = (address or "").rpartition("@")[2].strip().lower().rstrip(".")
    if "." not in domain or domain in FREEMAIL or not _DOMAIN.match(domain):
        return ""
    return domain


def _candidates(domain: str) -> list:
    """The domain and its parents (mail.shop.example.com -> shop.example.com -> ...), never a bare public suffix."""
    out = [domain]
    labels = domain.split(".")
    while len(labels) > 2:
        labels = labels[1:]
        if len(labels) == 2 and labels[0] in _SLD and len(labels[1]) == 2:
            break
        out.append(".".join(labels))
    return out


def _is_blank(img: QImage) -> bool:
    """Placeholder icons (fully transparent, or one flat colour) say nothing about the sender."""
    n = 16
    small = img.scaled(n, n, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).convertToFormat(QImage.Format_ARGB32)
    seen = []
    for y in range(n):
        for x in range(n):
            c = small.pixelColor(x, y)
            if c.alpha() > 40:
                seen.append((c.red(), c.green(), c.blue()))
    if len(seen) < 0.03 * n * n:
        return True
    if len(seen) < 0.97 * n * n:
        return False        # a shape on a transparent background
    return max(max(ch) - min(ch) for ch in zip(*seen)) < 24


# ---------------------------------------------------------------- icons from the icon services
def _decode_icon(data: bytes):
    """QImage of the largest frame (ICO files hold several), or None."""
    buf = QBuffer()
    buf.setData(QByteArray(data))
    buf.open(QIODevice.ReadOnly)
    reader = QImageReader(buf)
    best = None
    for i in range(max(1, reader.imageCount())):
        if reader.imageCount() > 1:
            reader.jumpToImage(i)
        frame = reader.read()
        if not frame.isNull() and (best is None or frame.width() > best.width()):
            best = frame
    return remote_images.to_image_from(best, 512) if best is not None else None


def _service_icon(domain: str, template: str):
    try:
        got = remote_images.fetch(template.format(domain), 200_000)
        img = _decode_icon(got[0]) if got else None
        return None if img is None or _is_blank(img) else img
    except Exception:
        return None


def _load_logo(domain: str):
    # Only the sender's domain is sent to the icon service (DuckDuckGo or Google), never the sender's own website
    # is visited: that would contact whoever wrote the mail (phishing included) just because it is in the list.
    template = _GOOGLE if icon_source() == "google" else _DDG
    for cand in _candidates(domain):
        img = _service_icon(cand, template)
        if img is not None:
            return img
    return None


# ---------------------------------------------------------------- background fetching
class _Fetcher(QThread):
    done = Signal(str)

    def run(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            while not is_shutting_down():
                with _lock:
                    batch, _queue[:] = _queue[:8], _queue[8:]
                if not batch:
                    return
                for ident in pool.map(self._load, batch):
                    self.done.emit(ident)

    @staticmethod
    def _load(ident: str) -> str:
        kind, _, key = ident.partition(":")
        try:
            _DIR.mkdir(parents=True, exist_ok=True)
            img = _load_logo(key)
            if img is not None:
                img.save(str(_DIR / f"{kind}_{key}.png"), "PNG")
            else:
                (_DIR / f"{kind}_{key}.none").write_bytes(b"")
        except Exception:
            log.exception("Could not fetch the picture %s", ident)
        return ident


def _start_worker():
    global _worker
    if _worker is not None or is_shutting_down():
        return
    w = _Fetcher()
    w.done.connect(hub.on_done)
    w.finished.connect(hub.on_finished)
    register_qthread(w)
    _worker = w
    w.start()


def _manual_path(address: str):
    key = hashlib.sha1(address.strip().lower().encode("utf-8")).hexdigest()[:20]
    return _DIR / f"m_{key}.png"


def _local(address: str):
    """Photo already on disk (nothing to download): chosen by hand, own account's, or from Google Contacts."""
    ident = f"c:{address}"
    if ident not in _mem:
        img = _file_image(_manual_path(address))
        if img is None:
            data = account_photo(address)
            if data:
                img = QImage()
                if not img.loadFromData(bytes(data)):
                    img = None
        if img is None:
            img = _file_image(google_contacts.photo_path(address))
        _mem[ident] = img
    return _mem[ident]


def _file_image(path):
    if not path.exists():
        return None
    img = QImage(str(path))
    return None if img.isNull() else img


def forget(address: str):
    """A local picture of this address changed (contact photo, account photo): repaint everywhere."""
    _mem.pop(f"c:{(address or '').strip().lower()}", None)
    _pix.clear()
    hub.changed.emit()


def _write_png(path, data: bytes) -> bool:
    img = QImage()
    if not data or not img.loadFromData(bytes(data)):
        return False
    _DIR.mkdir(parents=True, exist_ok=True)
    return img.save(str(path), "PNG")


def _contacts_updated():
    for ident in [i for i in _mem if i.startswith("c:")]:
        _mem.pop(ident, None)
    _pix.clear()
    hub.changed.emit()


google_contacts.hub.updated.connect(_contacts_updated)


def set_contact_photo(address: str, data: bytes):
    """Photo chosen by hand in Contacts, so the inbox and the reader show it too.
    Empty data (photo removed) drops it; the Google photo, if there is one, shows again."""
    address = (address or "").strip().lower()
    if "@" not in address:
        return
    try:
        if data:
            if not _write_png(_manual_path(address), data):
                return
        else:
            _manual_path(address).unlink(missing_ok=True)
    except OSError:
        log.exception("Could not save the contact picture")
        return
    forget(address)


def logos_size() -> int:
    """Bytes of the saved sender logos (the pictures chosen by hand are not counted: they are not a cache)."""
    try:
        return sum(f.stat().st_size for f in _DIR.glob("d_*") if f.is_file())
    except OSError:
        return 0


def clear_logos():
    """Deletes the saved logos, they are fetched again when needed. Photos chosen by hand stay."""
    with _lock:
        _queue.clear()
    try:
        for old in _DIR.glob("d_*"):
            old.unlink(missing_ok=True)
    except OSError:
        log.exception("Could not clear the cached logos")
    for ident in [i for i in _mem if i.startswith("d:")]:
        _mem.pop(ident, None)
    _pix.clear()
    hub.changed.emit()


def import_manual_photos():
    """At startup and after an account is removed: photos kept only in the database (older versions) get their
    file, files of contacts that no longer exist in any account are deleted, and leftovers of the removed
    Gravatar feature are deleted."""
    wrote = False
    try:
        for old in _DIR.glob("g_*"):
            old.unlink(missing_ok=True)
        wanted = set()
        for acc in accounts.load_accounts():
            conn = db.connect(acc.email)
            try:
                rows = conn.execute("SELECT address, photo FROM contact_edits "
                                    "WHERE hidden = 0 AND photo IS NOT NULL AND length(photo) > 0").fetchall()
            finally:
                conn.close()
            for address, data in rows:
                path = _manual_path(address)
                wanted.add(path.name)
                if not path.exists():
                    wrote |= _write_png(path, data)
        for stale in _DIR.glob("m_*.png"):
            if stale.name not in wanted:
                stale.unlink(missing_ok=True)
                wrote = True
    except Exception:
        log.exception("Could not import the contact photos")
    if wrote:
        _mem.clear()
        _pix.clear()
        hub.changed.emit()


def _lookup(kind: str, key: str):
    ident = f"{kind}:{key}"
    if ident in _mem:
        return _mem[ident]
    png = _DIR / f"{kind}_{key}.png"
    if png.exists():
        img = QImage(str(png))
        if not img.isNull() and not _is_blank(img):
            _mem[ident] = img
            return img
        png.unlink(missing_ok=True)      # unreadable, or a blank placeholder saved by an older version
    miss = _DIR / f"{kind}_{key}.none"
    try:
        if miss.exists() and time.time() - miss.stat().st_mtime < _MISS_DAYS * 86400:
            _mem[ident] = None
            return None
    except OSError:
        pass
    _mem[ident] = None
    if ident not in _pending and len(_pending) < _MAX_QUEUE:
        _pending.add(ident)
        with _lock:
            _queue.append(ident)
        _start_worker()
    return None


# ---------------------------------------------------------------- drawing
def _scale() -> int:
    screen = QGuiApplication.primaryScreen()
    return max(2, ceil(screen.devicePixelRatio())) if screen is not None else 2


def _square(img: QImage) -> QImage:
    side = min(img.width(), img.height())
    return img.copy((img.width() - side) // 2, (img.height() - side) // 2, side, side)


_CIRCLE_N = 24
_CIRCLE_ALPHA_AT = [
    (y * _CIRCLE_N + x) * 4 + 3
    for y in range(_CIRCLE_N) for x in range(_CIRCLE_N)
    if (x - (_CIRCLE_N - 1) / 2) ** 2 + (y - (_CIRCLE_N - 1) / 2) ** 2 <= ((_CIRCLE_N - 1) / 2 * 0.95) ** 2
]


def _fills_circle(square: QImage) -> bool:
    if not square.hasAlphaChannel():
        return True
    n = _CIRCLE_N
    small = square.scaled(n, n, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).convertToFormat(QImage.Format_ARGB32)
    data = bytes(small.constBits())
    solid = sum(1 for i in _CIRCLE_ALPHA_AT if data[i] > 200)
    return solid >= 0.92 * len(_CIRCLE_ALPHA_AT)


def _glyph(img: QImage):
    """The visible part of a transparent logo and its average lightness (0 = dark, 1 = light;
    0 for pictures without transparency, which always get a white disc)."""
    n = 64
    small = img.scaled(n, n, Qt.IgnoreAspectRatio, Qt.FastTransformation).convertToFormat(QImage.Format_ARGB32)
    xs, ys, light = [], [], 0.0
    data = bytes(small.constBits())
    for i, (b, g, r, a) in enumerate(zip(data[0::4], data[1::4], data[2::4], data[3::4])):
        if a > 20:
            ys.append(i // n)
            xs.append(i % n)
            light += (max(r, g, b) + min(r, g, b)) / 510
    if not xs:
        return img, 0.0
    fx, fy = img.width() / n, img.height() / n
    x0, y0 = int(min(xs) * fx), int(min(ys) * fy)
    crop = img.copy(x0, y0, max(1, int((max(xs) + 1) * fx) - x0), max(1, int((max(ys) + 1) * fy) - y0))
    return crop, (light / len(xs) if img.hasAlphaChannel() else 0.0)


def _draw(img: QImage, size: int, photo: bool) -> QPixmap:
    scale = _scale()
    full = size * scale
    pix = QPixmap(full, full)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    circle = QPainterPath()
    circle.addEllipse(1, 1, full - 2, full - 2)
    square = _square(img)
    if photo or (max(img.width(), img.height()) <= 1.25 * min(img.width(), img.height()) and _fills_circle(square)):
        square = square.scaled(full, full, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        p.setClipPath(circle)
        p.drawImage(0, 0, square)
        p.setClipping(False)
    else:
        glyph, tone = _glyph(img)
        disc = "#2b2b2b" if tone > 0.8 else "#ffffff" if tone < 0.25 else None   # coloured logos stand alone
        if disc:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(disc))
            p.drawPath(circle)
        inner = round(full * (0.70 if disc else 0.88))
        logo = glyph.scaled(inner, inner, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        p.drawImage((full - logo.width()) // 2, (full - logo.height()) // 2, logo)
        if disc:
            p.setPen(QPen(QColor(0, 0, 0, 28), max(1.0, scale * 0.6)))
            p.setBrush(Qt.NoBrush)
            p.drawPath(circle)
    p.end()
    pix.setDevicePixelRatio(scale)
    return pix


def icon_pixmap(address: str, size: int, auth: int = -1):
    """A round sender picture (contact photo or site logo), or None (use the letter avatar).
    auth: 1 / 0 / -1 as in sync._authenticated. A logo says \"this is that company\", so it is not shown for a mail
    whose sender our server checked and could not verify (a forged From); contact photos are not affected."""
    logo_on = _options()
    candidates = []
    address = (address or "").strip().lower()
    if "@" in address:
        candidates.append(("c", address, True))
    domain = _domain_of(address)
    if logo_on and domain and auth != 0:
        candidates.append(("d", domain, False))
    for kind, key, photo in candidates:
        img = _local(key) if kind == "c" else _lookup(kind, key)
        if img is None:
            continue
        cache_key = (kind, key, size)
        pix = _pix.get(cache_key)
        if pix is None:
            pix = _pix[cache_key] = _draw(img, size, photo)
        return pix
    return None
