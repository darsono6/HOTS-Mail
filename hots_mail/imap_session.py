import imaplib
import threading
import time

from . import accounts
from . import log as _log
from .bg_tasks import is_shutting_down
from .folders import quote

log = _log.get("session")

_NOOP_AFTER = 30
_sessions: dict = {}
_registry_lock = threading.Lock()


class ImapSession:
    def __init__(self, acc, password: str):
        self.acc = acc
        self.password = password
        self._imap = None
        self._folder = None
        self._last = 0.0
        self._lock = threading.Lock()

    def _close(self):
        imap, self._imap, self._folder = self._imap, None, None
        if imap is not None:
            try:
                imap.logout()
            except Exception:
                pass

    def _ready(self):
        if self._imap is not None and time.time() - self._last > _NOOP_AFTER:
            try:
                self._imap.noop()
            except Exception:
                log.info("The IMAP connection was dropped, reconnecting")
                self._close()
        if self._imap is None:
            self._imap = accounts.open_imap(self.acc, self.password)
            self._folder = None
        return self._imap

    def run(self, folder: str, fn):
        with self._lock:
            for attempt in (0, 1):
                try:
                    imap = self._ready()
                    if self._folder != folder:
                        typ, _data = imap.select(quote(folder), readonly=False)
                        if typ != "OK":
                            raise ValueError("Cannot open the folder")
                        self._folder = folder
                    result = fn(imap)
                    self._last = time.time()
                    return result
                except (imaplib.IMAP4.abort, OSError) as e:
                    closing = is_shutting_down()        # the program is closing: no log noise, no second attempt
                    if not closing:
                        log.warning("IMAP connection problem (%s)%s", _log.explain(e), "" if attempt else ", retrying")
                    self._close()
                    if attempt or closing:
                        raise

    def close(self):
        with self._lock:
            self._close()


def get(acc, password: str, purpose: str = "") -> ImapSession:
    """The session of an account. A purpose ("attachments") gives a connection of its own, so a download does not
    wait for the synchronisation (or the other way round): every command of a session waits for the one before."""
    key = acc.email.lower() + ("|" + purpose if purpose else "")
    with _registry_lock:
        session = _sessions.get(key)
        if session is None or session.password != password or session.acc != acc:
            if session is not None:
                threading.Thread(target=session.close, daemon=True).start()
            session = ImapSession(acc, password)
            _sessions[key] = session
        return session


def drop(email: str):
    key = email.lower()
    with _registry_lock:
        dropped = [_sessions.pop(k) for k in [k for k in _sessions if k == key or k.startswith(key + "|")]]
    for session in dropped:
        threading.Thread(target=session.close, daemon=True).start()


def warm(acc, password: str, folder: str, purpose: str):
    """Opens the connection of a purpose in the background, so the first use does not wait for the login."""
    session = get(acc, password, purpose)

    def connect():
        try:
            session.run(folder, lambda imap: None)
        except Exception as e:
            log.info("Could not open the %s connection yet: %s", purpose, _log.explain(e))

    threading.Thread(target=connect, daemon=True).start()
