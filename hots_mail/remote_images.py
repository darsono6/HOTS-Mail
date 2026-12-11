"""Safe, opt-in downloading of remote images shown in mails.

Only https, only public IP addresses, size/time limits, no cookies, no svg.
"""
import http.client
import threading
from collections import Counter, OrderedDict
import ipaddress
import socket
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait
from urllib.parse import urlsplit

from PySide6.QtCore import QBuffer, QIODevice, QThread, Signal, Qt
from PySide6.QtGui import QImage, QImageReader

from .bg_tasks import is_shutting_down
from . import image_store
from . import log as _log

log = _log.get("images")

MAX_IMAGES = 400
MAX_BYTES = 6_000_000
MAX_WIDTH = 1800            # keep a sharp original: it is scaled to the screen when shown
MAX_PIXELS = 3_500_000
PASS_PIXELS = 20_000_000    # larger images are shrunk before being shown
TOTAL_BYTES = 120_000_000   # download budget for all images of one mail
TIMEOUT = 8
DEADLINE = 60
WORKERS = 12
CACHE_BYTES = 48_000_000    # pictures of recently opened mails are kept in memory (and on disk, see image_store)
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"


_cache = OrderedDict()
_cache_size = 0
_cache_lock = threading.Lock()
_dead = {}                 # address -> why it failed, for pictures that will not come (gone, forbidden, not a picture):
                            # not asked for again this session, so the mail they belong to counts as fully loaded
_DEAD_MAX = 5000


def cached(urls: list, account: str = ""):
    """All the pictures for `urls` when every one of them is in memory or on disk (or known to be gone),
    otherwise None."""
    if not urls:
        return None
    with _cache_lock:
        missing = [u for u in urls if u not in _cache and u not in _dead]
    if missing:
        loaded = {u: got for u in missing if (got := image_store.get(account, u)) is not None}
        if loaded:
            _remember(loaded)
    with _cache_lock:
        if not all(u in _cache or u in _dead for u in urls):
            return None
        have = [u for u in urls if u in _cache]
        for u in have:
            _cache.move_to_end(u)
        return {u: _cache[u] for u in have}


def _remember(images: dict):
    global _cache_size
    with _cache_lock:
        for url, got in images.items():
            old = _cache.pop(url, None)
            if old is not None:
                _cache_size -= len(old[0])
            _cache[url] = got
            _cache_size += len(got[0])
        while _cache_size > CACHE_BYTES and _cache:
            _url, old = _cache.popitem(last=False)
            _cache_size -= len(old[0])


def is_safe_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return parts.scheme == "https" and bool(parts.hostname) and port in (None, 443)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Resolves the host once and connects to that very address, so DNS cannot change between check and connect."""

    def connect(self):
        if self._tunnel_host:
            # Behind a proxy it is the proxy that connects, so the address cannot be pinned, but a name that we can
            # resolve to a private address (the intranet, localhost) must not be requested for the sender of a mail.
            # A name we cannot resolve is left to the proxy: many company networks resolve outside names only there.
            try:
                found = socket.getaddrinfo(self._tunnel_host, self._tunnel_port or 443, type=socket.SOCK_STREAM)
            except OSError:
                found = []
            if any(not ipaddress.ip_address(i[4][0]).is_global for i in found):
                raise urllib.error.URLError("address is not public")
            return super().connect()
        infos = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        if not infos or not all(ipaddress.ip_address(i[4][0]).is_global for i in infos):
            raise urllib.error.URLError("address is not public")
        error = None
        for family, kind, proto, _name, addr in infos:
            sock = socket.socket(family, kind, proto)
            try:
                sock.settimeout(self.timeout)
                sock.connect(addr)
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
                return
            except OSError as e:
                sock.close()
                error = e
        raise error


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_PinnedHTTPSConnection, req, context=self._context)


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        newurl = _upgrade(newurl)
        if not is_safe_url(newurl):
            raise urllib.error.URLError("redirect to an unsafe address blocked")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_SafeRedirect, _PinnedHTTPSHandler)


def fetch(url: str, max_bytes: int, kinds=("image/",), allow_svg: bool = False):
    """Returns (data, final_url, content_type) or None. Only the given content types are accepted."""
    if not is_safe_url(url):
        return None
    accept = "image/*" if kinds == ("image/",) else "text/html,application/xhtml+xml"
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": accept})
    with _OPENER.open(req, timeout=TIMEOUT) as resp:
        ctype = (resp.headers.get_content_type() or "").lower()
        if ctype == "image/svg+xml" and not allow_svg:
            return None
        if not (ctype.startswith(kinds) or (ctype == "application/octet-stream" and kinds == ("image/",))):
            return None
        data = resp.read(max_bytes + 1)
        final = resp.geturl()
    return (data, final, ctype) if 0 < len(data) <= max_bytes else None


def unsubscribe_one_click(url: str) -> str:
    """RFC 8058 one-click unsubscribe. Returns "" on success, otherwise the reason it failed."""
    if not is_safe_url(url):
        return "unsafe address"
    req = urllib.request.Request(
        url, data=b"List-Unsubscribe=One-Click", method="POST",
        headers={"User-Agent": _UA, "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as resp:
            resp.read(1024)
        return ""
    except urllib.error.HTTPError as e:
        return f"HTTPError {e.code}"
    except Exception as e:
        return _log.explain(e)


def to_image_from(img, max_width: int = MAX_WIDTH):
    """Same limits as to_image, for an image that is already decoded."""
    if img is None or img.isNull():
        return None
    w, h = img.width(), img.height()
    scale = min(1.0, max_width / w, (MAX_PIXELS / (w * h)) ** 0.5)
    if scale < 1.0:
        img = img.scaled(max(1, int(w * scale)), max(1, int(h * scale)), Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return img


def download(url: str, max_bytes: int = MAX_BYTES):
    """Returns the image bytes or None."""
    result = fetch(url, max_bytes)
    return result[0] if result else None


def to_image(data: bytes, max_width: int = MAX_WIDTH):
    img = QImage()
    if not data or not img.loadFromData(data) or img.isNull():
        return None
    return to_image_from(img, max_width)


def _sniff(data: bytes):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return b"image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return b"image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return b"image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return b"image/webp"
    if data[4:8] == b"ftyp" and data[8:12] in (b"avif", b"avis"):
        return b"image/avif"
    return None


def encode_image(img):
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    if img.hasAlphaChannel():
        img.save(buf, "PNG")
        return bytes(buf.data()), b"image/png"
    img.save(buf, "JPG", 90)
    return bytes(buf.data()), b"image/jpeg"


def prepare_for_view(data: bytes):
    """Returns (bytes, mime) or None. Normal images pass through untouched so GIFs stay animated."""
    mime = _sniff(data)
    if mime:
        buf = QBuffer()
        buf.setData(data)
        buf.open(QIODevice.ReadOnly)
        size = QImageReader(buf).size()
        if size.isValid():
            if size.width() * size.height() <= PASS_PIXELS:
                return data, mime
        elif mime == b"image/avif":
            return data, mime
    img = to_image(data)
    return encode_image(img) if img is not None else None


def _upgrade(url: str) -> str:
    return "https://" + url[7:] if url.lower().startswith("http://") else url


def _transient(e: Exception) -> bool:
    if isinstance(e, urllib.error.HTTPError):
        return e.code == 429 or e.code >= 500
    return isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError))


def _mark_dead(url: str, reason: str):
    with _cache_lock:
        if len(_dead) >= _DEAD_MAX:
            _dead.clear()
        _dead[url] = reason


def _fetch_one(url: str, account: str = ""):
    """Returns (image or None, reason it failed or "")."""
    host = urlsplit(url).hostname
    with _cache_lock:
        if url in _dead:
            return None, _dead[url]
        if url in _cache:               # already downloaded for an earlier mail or an earlier opening of this one
            _cache.move_to_end(url)
            return _cache[url], ""
    got = image_store.get(account, url)
    if got is not None:
        return got, ""
    for attempt in (1, 2):
        try:
            data = download(_upgrade(url))
            got = prepare_for_view(data) if data else None
        except Exception as e:
            if attempt == 1 and _transient(e):
                continue   # a busy CDN often answers on the second try
            reason = type(e).__name__ + (f" {e.code}" if isinstance(e, urllib.error.HTTPError) else "")
            if isinstance(e, urllib.error.HTTPError) and e.code in (403, 404, 410):
                _mark_dead(url, reason)
                if e.code != 403:
                    return None, reason     # common in old mails; counted in the summary line, not logged one by one
            cause = getattr(e, "reason", e)
            detail = getattr(cause, "verify_message", None) or str(cause)
            log.info("Image not loaded (%s: %s): %s", reason, detail[:120], host)
            return None, reason
        if got is None:
            log.info("Image not loaded (rejected or undecodable): %s", host)
            _mark_dead(url, "rejected or undecodable")
            return None, "rejected or undecodable"
        image_store.put(account, url, got)
        return got, ""
    return None, "unreachable"


def _size_summary(images: dict) -> str:
    sizes = []
    for data, _mime in images.values():
        buf = QBuffer()
        buf.setData(data)
        buf.open(QIODevice.ReadOnly)
        size = QImageReader(buf).size()
        sizes.append((size.width() * size.height(), size.width(), size.height(), len(data)))
    if not sizes:
        return "no sizes"
    sizes.sort(reverse=True)
    largest = ", ".join(f"{w}x{h} ({b // 1024} KB)" for _, w, h, b in sizes[:3])
    return f"total {sum(s[3] for s in sizes) // 1024} KB, {sum(1 for s in sizes if s[1] > 1600)} wider than 1600 px, largest: {largest}"


class ImageFetcher(QThread):
    done = Signal(int, object)

    def __init__(self, token: int, urls: list, parent=None, account: str = ""):
        super().__init__(parent)
        self._account = account         # whose folder on disk keeps the pictures ("" = memory only)
        self._token = token
        self._urls = list(urls)[:MAX_IMAGES]

    def run(self):
        out = {}
        pool = ThreadPoolExecutor(max_workers=WORKERS)
        try:
            futures = {pool.submit(_fetch_one, u, self._account): u for u in self._urls}
            finished, _pending = wait(futures, timeout=DEADLINE)
            budget = TOTAL_BYTES
            reasons = Counter()
            for fut, url in futures.items():
                if fut not in finished:
                    continue
                got, reason = fut.result()
                if got is not None and len(got[0]) <= budget:
                    budget -= len(got[0])
                    out[url] = got
                elif reason:
                    reasons[reason] += 1
            log.info("Images: %d of %d loaded, %d not finished in time; failures: %s; %s", len(out), len(self._urls),
                     len(futures) - len(finished), dict(reasons) or "none", _size_summary(out))
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        _remember(out)
        if not is_shutting_down():
            self.done.emit(self._token, out)


class UnsubscribePost(QThread):
    done = Signal(str)

    def __init__(self, url: str, parent=None):
        super().__init__(parent)
        self._url = url

    def run(self):
        error = unsubscribe_one_click(self._url)
        if not is_shutting_down():
            self.done.emit(error)
