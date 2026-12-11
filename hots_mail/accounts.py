import imaplib
import json
import mimetypes
import os
import smtplib
import socket
import ssl
import sys
import threading
import time
import weakref
from dataclasses import dataclass, asdict, replace
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

from . import db
from . import log as _log
from . import oauth
from .bg_tasks import register_abort
from .constants import ACCOUNT_PATH, ACCOUNTS_PATH

log = _log.get("accounts")

KEYRING_SERVICE = "HOTS Mail"

_AUTO_SAVES_SENT = ("imap.gmail.com", "outlook.office365.com", "imap.mail.yahoo.com")

PRESETS = {
    "gmail.com": ("imap.gmail.com", 993, "smtp.gmail.com", 587),
    "outlook.com": ("outlook.office365.com", 993, "smtp-mail.outlook.com", 587),
    "hotmail.com": ("outlook.office365.com", 993, "smtp-mail.outlook.com", 587),
    "live.com": ("outlook.office365.com", 993, "smtp-mail.outlook.com", 587),
    "icloud.com": ("imap.mail.me.com", 993, "smtp.mail.me.com", 587),
    "yahoo.com": ("imap.mail.yahoo.com", 993, "smtp.mail.yahoo.com", 465),
    "wp.pl": ("imap.wp.pl", 993, "smtp.wp.pl", 465),
    "o2.pl": ("poczta.o2.pl", 993, "poczta.o2.pl", 465),
    "interia.pl": ("poczta.interia.pl", 993, "poczta.interia.pl", 465),
    "onet.pl": ("imap.poczta.onet.pl", 993, "smtp.poczta.onet.pl", 465),
    "fastmail.com": ("imap.fastmail.com", 993, "smtp.fastmail.com", 465),
    "aol.com": ("imap.aol.com", 993, "smtp.aol.com", 465),
    "gmx.com": ("imap.gmx.com", 993, "mail.gmx.com", 465),
    "zoho.com": ("imap.zoho.com", 993, "smtp.zoho.com", 465),
    "zoho.eu": ("imap.zoho.eu", 993, "smtp.zoho.eu", 465),
}
for _domain in ("gmx.net", "gmx.de", "gmx.at", "gmx.ch"):
    PRESETS[_domain] = ("imap.gmx.net", 993, "mail.gmx.net", 465)
for _domain in ("me.com", "mac.com"):
    PRESETS[_domain] = PRESETS["icloud.com"]
for _domain in ("ymail.com", "rocketmail.com"):
    PRESETS[_domain] = PRESETS["yahoo.com"]
for _domain in ("msn.com",):
    PRESETS[_domain] = PRESETS["outlook.com"]
for _domain in ("tlen.pl", "go2.pl", "prokonto.pl"):
    PRESETS[_domain] = PRESETS["o2.pl"]
for _domain in ("op.pl", "vp.pl", "onet.eu"):
    PRESETS[_domain] = PRESETS["onet.pl"]
for _domain in ("interia.eu", "poczta.fm"):
    PRESETS[_domain] = PRESETS["interia.pl"]


@dataclass
class Account:
    email: str
    username: str
    imap_host: str
    imap_port: int
    smtp_host: str
    smtp_port: int
    smtp_username: str = ""
    name: str = ""
    signature: str = ""
    auth: str = "password"


def preset_for(email: str):
    domain = email.rpartition("@")[2].strip().lower()
    return PRESETS.get(domain)


def _read_accounts() -> list:
    try:
        raw = json.loads(ACCOUNTS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    result = []
    for item in raw.get("accounts", []) if isinstance(raw, dict) else []:
        try:
            result.append(Account(**item))
        except TypeError:
            log.warning("Skipping an invalid account entry")
    return result


def _write_accounts(items: list):
    ACCOUNTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    ACCOUNTS_PATH.write_text(json.dumps({"accounts": [asdict(a) for a in items]}, indent=2), encoding="utf-8")


def load_accounts() -> list:
    if not ACCOUNTS_PATH.exists() and ACCOUNT_PATH.exists():
        try:
            legacy = Account(**json.loads(ACCOUNT_PATH.read_text(encoding="utf-8")))
            _write_accounts([legacy])
            db.adopt_legacy(legacy.email)
            ACCOUNT_PATH.unlink()
            log.info("Migrated the single account to the multi-account store")
        except Exception:
            log.exception("Could not migrate the legacy account file")
    return _read_accounts()


def get_account(email: str):
    key = (email or "").lower()
    return next((a for a in load_accounts() if a.email.lower() == key), None)


def save_account(acc: Account):
    items = load_accounts()
    index = next((i for i, a in enumerate(items) if a.email.lower() == acc.email.lower()), None)
    if index is None:
        items.append(acc)
    else:
        items[index] = acc
    _write_accounts(items)


def _forget(email: str):
    from . import imap_session
    imap_session.drop(email)
    db.delete_db(email)
    oauth.forget_token(email)
    try:
        ensure_keyring().delete_password(KEYRING_SERVICE, email)
    except Exception as e:
        log.info("No saved password to delete: %s", _log.explain(e))
    _kr_delete(f"oauth:{email}")


def remove_account(email: str):
    key = email.lower()
    _write_accounts([a for a in load_accounts() if a.email.lower() != key])
    _forget(email)


_keyring_ready = False


def ensure_keyring():
    global _keyring_ready
    import keyring
    if not _keyring_ready:
        _keyring_ready = True
        if sys.platform == "win32":
            try:
                from keyring.backends.Windows import WinVaultKeyring
                keyring.set_keyring(WinVaultKeyring())
            except Exception:
                log.exception("Could not select the Windows Credential Manager backend")
    return keyring


_CHUNK = 900
_MAX_CHUNKS = 50


_kr_lock = threading.RLock()


def _kr_set(key: str, value: str):
    keyring = ensure_keyring()
    parts = [value[i:i + _CHUNK] for i in range(0, len(value), _CHUNK)] or [""]
    with _kr_lock:
        for i, part in enumerate(parts):
            keyring.set_password(KEYRING_SERVICE, f"{key}#{i}", part)
        keyring.set_password(KEYRING_SERVICE, key, str(len(parts)))


def _kr_get(key: str) -> str:
    keyring = ensure_keyring()
    with _kr_lock:
        count = keyring.get_password(KEYRING_SERVICE, key) or ""
        if not count.isdigit() or int(count) > _MAX_CHUNKS:
            return ""
        return "".join(keyring.get_password(KEYRING_SERVICE, f"{key}#{i}") or "" for i in range(int(count)))


def _kr_delete(key: str):
    try:
        keyring = ensure_keyring()
        with _kr_lock:
            count = keyring.get_password(KEYRING_SERVICE, key) or ""
            if not count.isdigit() or int(count) > _MAX_CHUNKS:
                return
            for i in range(int(count)):
                try:
                    keyring.delete_password(KEYRING_SERVICE, f"{key}#{i}")
                except Exception:
                    pass
            keyring.delete_password(KEYRING_SERVICE, key)
    except Exception as e:
        log.warning("Could not delete a saved secret: %s", _log.explain(e))


def get_password(email: str) -> str:
    try:
        acc = get_account(email)
        if acc is not None and acc.auth != "password":
            return _kr_get(f"oauth:{email}")
        return ensure_keyring().get_password(KEYRING_SERVICE, email) or ""
    except Exception:
        log.exception("Could not read the secret from the keyring")
        return ""


def set_password(email: str, secret: str, oauth: bool = False) -> bool:
    try:
        if oauth:
            _kr_set(f"oauth:{email}", secret)
        else:
            ensure_keyring().set_password(KEYRING_SERVICE, email, secret)
        return True
    except Exception:
        log.exception("Could not store the secret in the keyring")
        return False


_ssl_context = None
_ssl_lock = threading.Lock()


def _default_ssl_context() -> ssl.SSLContext:
    global _ssl_context
    with _ssl_lock:
        if _ssl_context is None:
            _ssl_context = ssl.create_default_context()
        return _ssl_context


def _connect_imap(acc: Account, timeout: int = 20) -> imaplib.IMAP4:
    ctx = _default_ssl_context()
    if acc.imap_port == 143:
        imap = imaplib.IMAP4(acc.imap_host, acc.imap_port, timeout=timeout)
        imap.starttls(ctx)
        return imap
    return imaplib.IMAP4_SSL(acc.imap_host, acc.imap_port, ssl_context=ctx, timeout=timeout)


def _oauth_token(acc: Account, secret: str) -> str:
    return oauth.access_token(acc, secret)


def _imap_authenticate(imap: imaplib.IMAP4, acc: Account, secret: str):
    if acc.auth == "password":
        imap.login(acc.username, secret)
        return
    for attempt in (0, 1):
        token = _oauth_token(acc, secret)
        calls = []

        def respond(_challenge, token=token, calls=calls):
            if calls:
                return b""
            calls.append(1)
            return oauth.xoauth2(acc.email, token).encode()

        try:
            imap.authenticate("XOAUTH2", respond)
            return
        except imaplib.IMAP4.error:
            if attempt:
                raise
            oauth.forget_token(acc.email)       # the saved token may be revoked or expired early: get a fresh one once


_live_imaps = weakref.WeakSet()


def abort_all_imap():
    """Called when the program closes: cuts every open IMAP connection so that threads waiting for a slow server
    return at once (with IMAP4.abort) instead of making the window wait for the read timeout."""
    for imap in list(_live_imaps):
        try:
            # the plain socket method: SSLSocket.shutdown would also drop the TLS object under the reading thread
            socket.socket.shutdown(imap.socket(), socket.SHUT_RDWR)
        except Exception:
            pass


register_abort(abort_all_imap)


def open_imap(acc: Account, password: str, timeout: int = 20) -> imaplib.IMAP4:
    imap = _connect_imap(acc, timeout)
    _live_imaps.add(imap)
    try:
        _imap_authenticate(imap, acc, password)
    except Exception:
        try:
            imap.logout()
        except Exception:
            pass
        raise
    return imap


def _smtp_connect(acc: Account, port: int, ctx) -> smtplib.SMTP:
    if port == 465:
        smtp = smtplib.SMTP_SSL(acc.smtp_host, port, context=ctx, timeout=10)
    else:
        smtp = smtplib.SMTP(acc.smtp_host, port, timeout=10)
        smtp.ehlo()
        smtp.starttls(context=ctx)
    smtp.ehlo()
    return smtp


def _smtp_auth(smtp: smtplib.SMTP, user: str, password: str) -> str:
    advertised = list(dict.fromkeys(m.upper() for m in smtp.esmtp_features.get("auth", "").split()))
    log.info("SMTP as %s (EHLO name %r) advertises AUTH: %s", _log.mask(user), smtp.local_hostname, advertised or "none")
    log.info("EHLO response: %s", (smtp.ehlo_resp or b"").decode("utf-8", "replace").replace("\n", " | "))
    smtp.user, smtp.password = user, password
    failures = []
    for mech, initial in (("PLAIN", True), ("PLAIN", False), ("LOGIN", False), ("LOGIN", True)):
        if advertised and mech not in advertised:
            continue
        label = f"{mech}{' (initial response)' if initial else ''}"
        authobject = smtp.auth_plain if mech == "PLAIN" else smtp.auth_login
        try:
            code, resp = smtp.auth(mech, authobject, initial_response_ok=initial)
        except smtplib.SMTPException as e:
            failures.append(f"{label}: {_log.explain(e)}")
            log.warning("SMTP AUTH %s rejected: %s", label, _log.explain(e))
            continue
        if code in (235, 503):
            log.info("SMTP AUTH %s accepted", label)
            return ""
        failures.append(f"{label}: {code} {resp!r}")
    return "; ".join(failures) or "no usable AUTH mechanism"


def _smtp_auth_oauth(smtp: smtplib.SMTP, acc: Account, secret: str) -> str:
    token = _oauth_token(acc, secret)
    calls = []

    def respond(_challenge=None):
        if calls:
            return ""
        calls.append(1)
        return oauth.xoauth2(acc.email, token)

    try:
        code, resp = smtp.auth("XOAUTH2", respond, initial_response_ok=True)
    except smtplib.SMTPException as e:
        return _log.explain(e)
    return "" if code in (235, 503) else f"{code} {resp!r}"


def verify(acc: Account, password: str):
    stage = "start"
    imap_ok = False
    who = _log.mask(acc.username)
    log.info("Testing account %s: IMAP %s:%s, SMTP %s:%s", who, acc.imap_host, acc.imap_port,
             acc.smtp_host, acc.smtp_port)
    try:
        ctx = _default_ssl_context()
        stage = "IMAP connect"
        imap = _connect_imap(acc)
        log.info("%s ok", stage)
        try:
            stage = "IMAP login"
            _imap_authenticate(imap, acc, password)
            imap_ok = True
            log.info("%s ok", stage)
        finally:
            try:
                imap.logout()
            except Exception:
                pass

        if acc.auth != "password":
            stage = f"SMTP connect :{acc.smtp_port}"
            smtp = _smtp_connect(acc, acc.smtp_port, ctx)
            try:
                stage = "SMTP login (XOAUTH2)"
                error = _smtp_auth_oauth(smtp, acc, password)
            finally:
                try:
                    smtp.quit()
                except Exception:
                    pass
            if error:
                log.warning("%s failed: %s", stage, error)
                return f"{stage}: {error}", acc, True
            log.info("Account test passed (OAuth, %s)", acc.auth)
            return "", acc, True

        ports = [acc.smtp_port] + [p for p in (465, 587) if p != acc.smtp_port]
        users = [acc.smtp_username or acc.username]
        if "@" in users[0]:
            users.append(users[0].partition("@")[0])
        last_error = primary_error = ""
        for port in ports:
            for user in users:
                stage = f"SMTP connect :{port}"
                try:
                    smtp = _smtp_connect(acc, port, ctx)
                except (OSError, smtplib.SMTPException) as e:
                    last_error = f"{stage}: {_log.explain(e)}"
                    log.warning("%s failed: %s", stage, _log.explain(e))
                    break
                try:
                    stage = f"SMTP login :{port}"
                    error = _smtp_auth(smtp, user, password)
                finally:
                    try:
                        smtp.quit()
                    except Exception:
                        pass
                if not error:
                    found = replace(acc, smtp_port=port, smtp_username="" if user == acc.username else user)
                    log.info("Account test passed (SMTP port %s, login %s)", port, _log.mask(user))
                    return "", found, True
                last_error = f"{stage} as {_log.mask(user)}: {error}"
                primary_error = primary_error or last_error
                log.warning("%s", last_error)
        return primary_error or last_error or "SMTP: unknown error", acc, imap_ok
    except Exception as e:
        log.exception("Account test failed at stage '%s' (%s)", stage, who)
        return f"{stage}: {_log.explain(e)}", acc, imap_ok


def test_connection(acc: Account, password: str) -> str:
    return verify(acc, password)[0]


PARTIAL = "partial:"    # send_message result: sent, but the server refused some recipients (the addresses follow)


def _transfer_timeout(size: int) -> float:
    """Seconds a transfer of `size` bytes may take. The socket timeout is the limit for the whole upload, not for a
    pause in it, so a fixed 10-20 s fails on any big attachment over an ordinary connection: a minute plus the time
    a slow 50 KB/s uplink needs."""
    return 60 + size / 50_000


def _save_sent_copy(acc: Account, password: str, folder: str, msg: EmailMessage):
    from .folders import quote
    raw = msg.as_bytes()
    imap = open_imap(acc, password)
    try:
        imap.sock.settimeout(_transfer_timeout(len(raw)))
        imap.append(quote(folder), "(\\Seen)", imaplib.Time2Internaldate(time.time()), raw)
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def build_message(acc: Account, to: list, cc: list, subject: str, body: str,
                  in_reply_to: str = "", references: str = "", attachments=None, html: str = "", images=None,
                  bcc=None) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = formataddr((acc.name, acc.email)) if acc.name else acc.email
    if to:
        msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    if bcc:
        msg["Bcc"] = ", ".join(bcc)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=acc.email.rpartition("@")[2] or None)
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = f"{references} {in_reply_to}".strip()
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
        html_part = msg.get_payload()[1]
        for cid, (kind, data) in (images or {}).items():
            main, _, sub = kind.partition("/")
            html_part.add_related(data, maintype=main, subtype=sub, cid=f"<{cid}>")
    for path in attachments or []:
        try:
            kind = mimetypes.guess_type(path)[0] or "application/octet-stream"
        except Exception:
            log.exception("Could not guess the MIME type of %s", os.path.basename(path))
            kind = "application/octet-stream"
        if kind == "message/rfc822":
            # base64 is not allowed for message/rfc822 (RFC 2046) and Thunderbird or Evolution then show an empty
            # attachment; as a plain file the .eml arrives unchanged and opens everywhere
            kind = "application/octet-stream"
        main, _, sub = kind.partition("/")
        with open(path, "rb") as f:
            msg.add_attachment(f.read(), maintype=main, subtype=sub, filename=os.path.basename(path))
    return msg


def save_draft(acc: Account, password: str, folder: str, to: list, cc: list, subject: str, body: str,
               in_reply_to: str = "", references: str = "", attachments=None, html: str = "", images=None,
               bcc=None) -> str:
    from .folders import quote
    try:
        msg = build_message(acc, to, cc, subject, body, in_reply_to, references, attachments, html, images, bcc)
        raw = msg.as_bytes()
        imap = open_imap(acc, password)
        try:
            imap.sock.settimeout(_transfer_timeout(len(raw)))
            imap.append(quote(folder), "(\\Draft \\Seen)", imaplib.Time2Internaldate(time.time()), raw)
        finally:
            try:
                imap.logout()
            except Exception:
                pass
    except Exception as e:
        log.exception("Saving the draft failed")
        return _log.explain(e)
    return ""


def send_message(acc: Account, password: str, to: list, cc: list, subject: str, body: str,
                 in_reply_to: str = "", references: str = "", sent_folder: str = "", attachments=None,
                 html: str = "", images=None, bcc=None) -> str:
    try:
        msg = build_message(acc, to, cc, subject, body, in_reply_to, references, attachments, html, images, bcc)
        refused = {}

        smtp = _smtp_connect(acc, acc.smtp_port, _default_ssl_context())
        try:
            if acc.auth == "password":
                error = _smtp_auth(smtp, acc.smtp_username or acc.username, password)
            else:
                error = _smtp_auth_oauth(smtp, acc, password)
            if error:
                raise smtplib.SMTPAuthenticationError(535, error.encode("utf-8", "replace"))
            smtp.sock.settimeout(_transfer_timeout(len(msg.as_bytes())))     # connecting and logging in were quick; the upload is not
            refused = smtp.send_message(msg, from_addr=acc.email, to_addrs=to + cc + (bcc or []))
        finally:
            try:
                smtp.quit()
            except Exception:
                pass
    except Exception as e:
        log.exception("Sending failed")
        return _log.explain(e)
    if sent_folder and acc.imap_host.lower() not in _AUTO_SAVES_SENT:
        try:
            _save_sent_copy(acc, password, sent_folder, msg)
        except Exception:
            log.exception("Could not save a copy in the Sent folder")
    if refused:     # the message went to the others, but not to these: the sender has to know
        log.warning("The server refused %d recipient(s): %s", len(refused), ", ".join(map(_log.mask, refused)))
        return PARTIAL + ", ".join(refused)
    return ""
