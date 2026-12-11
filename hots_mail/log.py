import imaplib
import logging
import platform
import sys

from .constants import SETTINGS_PATH

LOG_PATH = SETTINGS_PATH.parent / "error.log"


class _StderrHandler(logging.Handler):
    def emit(self, record):
        try:
            stream = sys.stderr
            if stream is not None:
                stream.write(self.format(record) + "\n")
                stream.flush()
        except Exception:
            pass


_root = logging.getLogger("hots_mail")
if not _root.handlers:
    _handler = _StderrHandler()
    _handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(threadName)s] %(name)s: %(message)s"))
    _root.addHandler(_handler)
    _root.setLevel(logging.INFO)
    _root.propagate = False


def get(name: str) -> logging.Logger:
    return logging.getLogger("hots_mail." + name)


def mask(email: str) -> str:
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}" if domain else f"{email[:1]}***"


def explain(e: BaseException) -> str:
    if isinstance(e, OSError) and e.errno is not None:
        code = f"WinError {e.winerror}" if getattr(e, "winerror", None) else f"errno {e.errno}"
        text = f"[{code}]"
        if e.strerror and e.strerror.isascii():
            text += f" {e.strerror}"
        if e.filename:
            text += f" {e.filename}"
        return f"{type(e).__name__}: {text}"
    parts = [a.decode("utf-8", "replace") if isinstance(a, bytes) else str(a) for a in e.args]
    text = " ".join(p for p in parts if p).strip()
    return f"{type(e).__name__}: {text}" if text else type(e).__name__


def failure(logger: logging.Logger, message: str, e: BaseException):
    if isinstance(e, (OSError, imaplib.IMAP4.abort)):
        logger.warning("%s: %s", message, explain(e))
    else:
        logger.exception("%s", message)


def log_environment():
    log = get("env")
    try:
        import PySide6
        log.info("Python %s, %s, PySide6 %s", sys.version.split()[0], platform.platform(), PySide6.__version__)
    except Exception:
        log.info("Python %s, %s", sys.version.split()[0], platform.platform())
    try:
        from . import accounts
        keyring = accounts.ensure_keyring()
        log.info("keyring backend: %s", keyring.get_keyring())
    except Exception as e:
        log.warning("keyring unavailable: %s", explain(e))
