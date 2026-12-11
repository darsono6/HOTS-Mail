"""IMAP IDLE: the server tells us the moment the inbox changes, so mail shows up at once.

One small thread per account keeps a connection open in IDLE and emits `changed` when the
server reports new, removed or re-flagged messages. It only *signals*; the normal sync does
the work. Servers without IDLE (and any failure here) are still covered by the sync timer.
"""
import imaplib
import socket
import ssl
import threading
import time

from PySide6.QtCore import QThread, Signal

from . import accounts
from . import log as _log
from .folders import INBOX, quote

log = _log.get("idle")

_TAG = b"HOTSIDLE"
_RESTART_S = 2 * 60          # re-issue IDLE regularly; some servers (interia.pl) close an idle connection after ~3 min
_SLICE_S = 2.0               # how often a waiting thread checks whether it should stop
_MIN_GAP_S = 3               # never signal more often than this (bulk changes arrive in bursts)
_RETRY_S = (30, 600)         # reconnect pause: first value, upper limit
_CHANGE = (b"EXISTS", b"EXPUNGE", b"FETCH")
_QUIET_ERRORS = (TimeoutError, socket.timeout, ssl.SSLWantReadError)


def _read(sock, buf: bytes):
    """Reads what the server sent. Returns (complete lines, leftover bytes)."""
    try:
        chunk = sock.recv(4096)
    except _QUIET_ERRORS:
        return [], buf
    if not chunk:
        raise ConnectionError("The server closed the connection")
    *lines, buf = (buf + chunk).split(b"\r\n")
    return lines, buf


def _is_change(line: bytes) -> bool:
    parts = line.split(None, 2)          # b"* 4 EXISTS" / b"* 2 FETCH (FLAGS ...)" / b"* OK Still here"
    return len(parts) == 3 and parts[0] == b"*" and parts[2].split(None, 1)[0].upper() in _CHANGE


def idle_once(imap, stop: threading.Event, limit: float = _RESTART_S) -> bool:
    """Waits in IDLE. True = the server reported a change; False = `limit` seconds passed quietly
    or `stop` was set. Raises when the connection is broken."""
    sock = imap.socket()
    sock.settimeout(_SLICE_S)
    imap.send(_TAG + b" IDLE\r\n")
    buf, started, changed = b"", False, False
    began = time.monotonic()
    deadline = began + limit
    while not changed and not stop.is_set() and time.monotonic() < deadline:
        if not started and time.monotonic() - began > 15:
            break
        lines, buf = _read(sock, buf)
        for line in lines:
            if line.startswith(b"+"):
                started = True
            elif line.startswith(_TAG):
                raise imaplib.IMAP4.error("The server ended IDLE: " + line.decode("utf-8", "replace"))
            elif line.startswith(b"* BYE"):
                raise ConnectionError("The server is closing the connection: " + line.decode("utf-8", "replace"))
            elif _is_change(line):
                changed = True
    if not started:
        raise TimeoutError("The server did not accept IDLE")
    imap.send(b"DONE\r\n")
    end = time.monotonic() + 10
    while time.monotonic() < end:
        lines, buf = _read(sock, buf)
        if any(line.startswith(_TAG) for line in lines):
            return changed
    raise TimeoutError("The server did not finish IDLE")


class IdleWatcher(QThread):
    changed = Signal(str)            # the account's email

    def __init__(self, acc, password: str, parent=None):
        super().__init__(parent)
        self.acc = acc
        self._password = password
        self._stop = threading.Event()
        self._imap = None
        self.active = False             # True while waiting in IDLE: the sync timer can then be relaxed

    def stop(self):
        self._stop.set()
        imap = self._imap
        if imap is not None:             # wakes the thread up at once instead of after a slice
            try:
                imap.socket().shutdown(socket.SHUT_RDWR)
            except Exception:
                pass

    def run(self):
        delay = 0
        while not self._stop.is_set():
            began = time.monotonic()
            try:
                if not self._watch():
                    return
            except Exception as e:
                if self._stop.is_set():
                    return
                log.warning("IDLE for %s dropped: %s", _log.mask(self.acc.email), _log.explain(e))
            lived = time.monotonic() - began
            delay = _RETRY_S[0] if lived > 120 else min(max(delay * 2, _RETRY_S[0]), _RETRY_S[1])
            self._stop.wait(delay)

    def _watch(self) -> bool:
        """False when this server has no IDLE (nothing to do here); otherwise runs until stopped
        or until the connection breaks (raises)."""
        imap = accounts.open_imap(self.acc, self._password)
        self._imap = imap
        try:
            typ, data = imap.capability()
            caps = (data[0] or b"").upper().split() if typ == "OK" and data else []
            if b"IDLE" not in caps:
                log.info("%s: no IDLE on this server, relying on the sync timer", _log.mask(self.acc.email))
                return False
            typ, _data = imap.select(quote(INBOX), readonly=True)
            if typ != "OK":
                raise ValueError("Cannot open the inbox")
            try:
                imap.socket().setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            except OSError:
                pass
            self.active = True
            while not self._stop.is_set():
                if idle_once(imap, self._stop):
                    self.changed.emit(self.acc.email)
                    self._stop.wait(_MIN_GAP_S)
            return True
        finally:
            self.active = False
            self._imap = None
            try:
                imap.shutdown()
            except Exception:
                pass
