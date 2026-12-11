import base64
import imaplib
import json
import mimetypes
import os
import quopri
import re
import threading
import time
from urllib.parse import unquote
from email import message_from_bytes, policy
from email.header import decode_header, make_header
from email.utils import collapse_rfc2231_value, parseaddr, parsedate_to_datetime

from PySide6.QtCore import QThread, Signal

from . import accounts, db, imap_session
from .bg_tasks import is_shutting_down
from .constants import load_blocked_senders, load_sender_categories, load_settings, prefetch_days, setting_flag
from . import log as _log
from .folders import INBOX, quote, parse_list

log = _log.get("sync")
WINDOW = 200                    # messages per page (and how many are shown first on a new folder)
_BATCH = 50
_BACKFILL_CHUNK = 1000          # older messages downloaded per synchronisation until the whole folder is on disk
_FLAGS_CHUNK = 2000             # messages whose flags are asked for in one request
_SYNC_TIMEOUT = 60              # seconds the server may stay silent during a synchronisation (big folders are slow)
_RECENT_FLAGS = 1000            # flags are re-read for this many newest messages on every synchronisation...
_GAP_CHECK_SECONDS = 10 * 60    # a folder that holds fewer messages than the server reports is compared with it this often
_FULL_CHECK_SECONDS = 30 * 60   # ...and for the whole folder (changes and deletions in old mail) this often
_INDEX_BUDGET_SECONDS = 8       # text of messages is downloaded for the search for this long per synchronisation
_INDEX_BATCH = 10               # messages asked for in one request
_INDEX_MAX_BYTES = 1_500_000    # bigger messages (attachments) are not downloaded for the search
_NO_INDEX_ROLES = ("junk", "trash")
_PREFETCH_BATCH = 25                # messages whose size is asked for in one request
_PREFETCH_MAX_BYTES = 1_500_000
_PREFETCH_BUDGET_SECONDS = 10       # per synchronisation; the rest of the backlog follows on the next ones
_HEADERS = ("FROM SUBJECT DATE LIST-ID LIST-UNSUBSCRIBE PRECEDENCE AUTO-SUBMITTED AUTHENTICATION-RESULTS "
            "X-SPAM-FLAG X-SPAM-STATUS")
_AUTOMATED_PREFIXES = ("noreply", "donotreply", "nieodpowiadaj", "niaodpowiadaj", "mailerdaemon", "postmaster")
_AUTOMATED_WORDS = frozenset((
    "notification", "notifications", "notify", "alert", "alerts", "bounce", "bounces", "system", "billing", "invoice",
    "invoices", "receipt", "receipts", "order", "orders", "shipping", "shipment", "tracking", "security", "verify",
    "verification", "confirm", "confirmation", "payment", "payments", "account", "accounts", "automat", "powiadomienie",
    "powiadomienia", "faktura", "faktury", "zamowienie", "zamowienia", "platnosc", "platnosci", "rezerwacja", "rezerwacje"))
_NEWSLETTER_WORDS = frozenset((
    "newsletter", "newsletters", "news", "mailing", "marketing", "promo", "promocje", "oferta", "oferty", "offers",
    "deals", "digest"))


def _category(msg, address: str) -> str:
    chosen = load_sender_categories().get(address.strip().lower())
    if chosen:
        return chosen
    if msg["List-Unsubscribe"] or msg["List-Id"] or str(msg["Precedence"] or "").lower() in ("bulk", "list", "junk"):
        return "newsletters"
    auto = str(msg["Auto-Submitted"] or "no").lower()
    local = address.partition("@")[0].lower()
    words = set(re.split(r"[^a-z0-9]+", local))
    flat = re.sub(r"[^a-z]", "", local)
    if auto != "no" or flat.startswith(_AUTOMATED_PREFIXES) or words & _AUTOMATED_WORDS:
        return "notifications"
    if words & _NEWSLETTER_WORDS:
        return "newsletters"
    return "people"


def _authenticated(msg, address: str) -> int:
    """1: our mail server verified that the mail really comes from the domain in From (DMARC pass, or a DKIM
    signature of that domain); 0: it checked and could not; -1: it did not say. Only the topmost
    Authentication-Results counts, the one our own server added - a sender can add lower ones."""
    headers = msg.get_all("Authentication-Results") or []
    if not headers:
        return -1
    text = " ".join(str(headers[0]).lower().split())
    if re.search(r"\bdmarc\s*=\s*pass\b", text):
        return 1
    domain = address.rpartition("@")[2].strip().lower().rstrip(".")
    for m in re.finditer(r"\bdkim\s*=\s*pass\b[^;]*?\bheader\.[di]\s*=\s*([^\s;]+)", text):
        signer = m.group(1).rpartition("@")[2].rstrip(".")
        if domain and signer and (signer == domain or domain.endswith("." + signer) or signer.endswith("." + domain)):
            return 1
    return 0


def _unsubscribe_info(msg):
    header = " ".join(str(msg["List-Unsubscribe"] or "").split())[:2000]
    one_click = int("list-unsubscribe=one-click" in str(msg["List-Unsubscribe-Post"] or "").lower())
    return header, one_click


def _flags(meta: str) -> set:
    m = re.search(r"FLAGS \(([^)]*)\)", meta)
    return set(m.group(1).split()) if m else set()


def _uid(meta: str):
    m = re.search(r"UID (\d+)", meta)
    return int(m.group(1)) if m else None


def _date_ts(header: str, meta: str) -> int:
    """The time of a message: its Date header, or - when that is missing, invalid or in the future (spam) - the time
    the server received it, so it neither sinks to the end of the list nor sticks to the top for ever."""
    now = int(time.time())
    try:
        ts = int(parsedate_to_datetime(header).timestamp())
    except (TypeError, ValueError, IndexError, OverflowError, OSError):
        ts = 0
    if 0 < ts <= now + 86400:
        return ts
    try:
        received = int(time.mktime(imaplib.Internaldate2tuple(meta.encode("utf-8", "replace"))))
    except (TypeError, ValueError, OverflowError, OSError):
        received = 0
    return min(received, now) if received > 0 else (min(ts, now) if ts > 0 else 0)


def _parse_fetch(data: list) -> list:
    out = []
    for i, item in enumerate(data):
        if not isinstance(item, tuple):
            continue
        meta = item[0].decode("utf-8", "replace")
        tail = data[i + 1] if i + 1 < len(data) and isinstance(data[i + 1], bytes) else b""
        meta += tail.decode("utf-8", "replace")
        uid = _uid(meta)
        if uid is None:
            continue
        flags = _flags(meta)
        msg = message_from_bytes(item[1], policy=policy.default)
        name, address = parseaddr(str(msg["From"] or ""))
        date_ts = _date_ts(str(msg["Date"] or ""), meta)
        out.append({
            "uid": uid,
            "subject": str(msg["Subject"] or "").replace("\r", " ").replace("\n", " ").strip(),
            "sender": name or address,
            "address": address,
            "date_ts": date_ts,
            "unread": int("\\Seen" not in flags),
            "category": _category(msg, address),
            "flagged": int("\\Flagged" in flags),
            "auth": _authenticated(msg, address),
            # tagged as spam by the server (SpamAssassin and the like) but left in the inbox: no notification
            "spam": (str(msg["X-Spam-Flag"] or "").strip().lower() == "yes"
                     or str(msg["X-Spam-Status"] or "").strip().lower().startswith("yes")),
        })
    return out


def _fetch_flags(data: list) -> dict:
    result = {}
    for item in data:
        raw = item[0] if isinstance(item, tuple) else item
        if not isinstance(raw, bytes):
            continue
        meta = raw.decode("utf-8", "replace")
        uid = _uid(meta)
        if uid is not None:
            flags = _flags(meta)
            result[uid] = ("\\Seen" not in flags, "\\Flagged" in flags)
    return result


def _check_flags(imap, conn, folder: str, old_uids: list, account: str = "") -> bool:
    """Brings flags and deletions of stored messages up to date, in chunks. False when something looked wrong
    (the stored copy is then left alone and the check is repeated on the next synchronisation)."""
    complete = True
    for i in range(0, len(old_uids), _FLAGS_CHUNK):
        if _stopping():
            return False
        part = old_uids[i:i + _FLAGS_CHUNK]
        low, high = part[0], part[-1]
        typ, data = imap.uid("FETCH", f"{low}:{high}", "(UID FLAGS)")
        if typ != "OK":
            complete = False
            continue
        flags = _fetch_flags(data)
        if not flags:
            # nothing came back: either all of them are really gone, or the answer was not understood
            typ, found = imap.uid("SEARCH", None, f"UID {low}:{high}")
            if typ != "OK" or (found and found[0]):
                complete = False
                continue
        turned_unread = db.update_flags(conn, folder, flags)
        if turned_unread:
            # read here, unread on the server: the "mark as read" never reached it (the program was closed or the
            # connection dropped right after reading), so the server's state wins and the message shows as unread
            log.info("%s %s: %d message(s) read here are unread on the server, uids %s", _log.mask(account), folder,
                     len(turned_unread), turned_unread[:10])
        db.delete_messages(conn, folder, [u for u in part if u not in flags])
    return complete


def _fetch_rows(imap, conn, folder: str, uids: list) -> list:
    rows = []
    for i in range(0, len(uids), _BATCH):
        chunk = uids[i:i + _BATCH]
        typ, data = imap.uid(
            "FETCH", ",".join(map(str, chunk)),
            f"(UID FLAGS INTERNALDATE BODY.PEEK[HEADER.FIELDS ({_HEADERS})])")
        if typ == "OK":
            part = _parse_fetch(data)
            rows.extend(part)
            db.upsert(conn, folder, part)
    return rows


_repair: dict = {}       # (account, folder) -> UIDs of messages a failed action touched: read again from the server
_repair_guard = threading.Lock()
_older: dict = {}        # (account, folder) -> UIDs of older messages still to download (ascending)
_full_check: dict = {}   # (account, folder) -> time of the last whole-folder flags/deletions check
_gap_check: dict = {}    # (account, folder) -> time of the last search for messages missing from the stored copy
_folder_locks: dict = {}  # (account, folder) -> lock: two threads never synchronise the same folder at once
_folder_locks_guard = threading.Lock()


def schedule_repair(account: str, folder: str, uids: list):
    """A failed action (move, delete, flag...) left the stored copy of these messages different from the server's:
    the next synchronisation of the folder reads just them again, instead of downloading the whole folder anew."""
    with _repair_guard:
        _repair.setdefault((account, folder), set()).update(uids)


def _folder_lock(key: tuple) -> threading.Lock:
    with _folder_locks_guard:
        return _folder_locks.setdefault(key, threading.Lock())


def _stopping() -> bool:
    """True when the program is closing, or the thread running this was asked to step aside (see WarmWorker)."""
    return is_shutting_down() or QThread.currentThread().isInterruptionRequested()


def _fill_history(imap, conn, folder: str, older: list):
    """Downloads the next chunk of older headers, newest first. A failed request puts its UIDs back."""
    done = 0
    while older and done < _BACKFILL_CHUNK and not _stopping():
        batch = older[-_BATCH:]
        del older[-len(batch):]
        try:
            _fetch_rows(imap, conn, folder, batch)
        except Exception:
            older.extend(batch)
            raise
        done += len(batch)


def _fetch_sizes(imap, uids: list) -> dict:
    typ, data = imap.uid("FETCH", ",".join(map(str, uids)), "(UID RFC822.SIZE)")
    if typ != "OK":
        # a refused request is not "these messages are gone": callers would skip them (prefetch) or mark them as
        # indexed with no text (search) for good
        raise ValueError("Asking for message sizes failed")
    found = {}
    for item in data:
        raw = item[0] if isinstance(item, tuple) else item
        if isinstance(raw, bytes):
            uid = re.search(rb"UID (\d+)", raw)
            size = re.search(rb"RFC822\.SIZE (\d+)", raw)
            if uid and size:
                found[int(uid.group(1))] = int(size.group(1))
    return found


def _index_text(raw: bytes) -> str:
    """The readable text of a message plus its attachment names, for the search index."""
    try:
        msg = message_from_bytes(raw, policy=policy.default)
        part = msg.get_body(preferencelist=("plain", "html"))
        text = ""
        if part is not None:
            content = _part_text(part)
            text = db.plain_text(content, "") if part.get_content_subtype() == "html" else content
        names = " ".join(_attachment_name(att) for att in _attachment_parts(msg))
        return f"{text} {names}".strip()
    except Exception:
        return ""


def _fetch_texts(imap, uids: list) -> dict:
    typ, data = imap.uid("FETCH", ",".join(map(str, uids)), "(UID BODY.PEEK[])")
    if typ != "OK":
        raise ValueError("Fetching message text failed")
    texts = {}
    for i, item in enumerate(data):
        if not isinstance(item, tuple):
            continue
        tail = data[i + 1] if i + 1 < len(data) and isinstance(data[i + 1], bytes) else b""
        uid = _uid(item[0].decode("utf-8", "replace") + tail.decode("utf-8", "replace"))
        if uid is not None:
            texts[uid] = _index_text(item[1])
    return texts


def _index_bodies(imap, conn, folder: str):
    """Downloads the text of messages for the search, newest first, for a limited time per call.
    Returns (done, total) while messages are still waiting, else None."""
    if not db.fts_available() or not setting_flag(load_settings(), "index_bodies", True):
        return None
    if db.folder_role(conn, folder) in _NO_INDEX_ROLES:
        return None
    db.index_from_bodies(conn, folder)      # opened and prefetched mails are already here, nothing to download
    deadline = time.monotonic() + _INDEX_BUDGET_SECONDS
    while time.monotonic() < deadline and not _stopping():
        uids = db.unindexed_uids(conn, folder, _INDEX_BATCH)
        if not uids:
            break
        sizes = _fetch_sizes(imap, uids)
        wanted = [u for u in uids if sizes.get(u, _INDEX_MAX_BYTES + 1) <= _INDEX_MAX_BYTES]
        texts = _fetch_texts(imap, wanted) if wanted else {}
        # too big and no longer existing messages get an empty entry: they are done, never asked for again
        db.index_messages(conn, folder, [(u, texts.get(u, "")) for u in uids])
    if db.unindexed_uids(conn, folder, 1):
        return db.indexed_count(conn, folder), db.stored_count(conn, folder)
    return None


def _sync_folder(imap, account: str, folder: str, index: bool = True) -> tuple:
    with _folder_lock((account, folder)):
        return _sync_folder_locked(imap, account, folder, index)


def _sync_folder_locked(imap, account: str, folder: str, index: bool) -> tuple:
    """Brings the folder's headers up to date. Returns (new rows, first run, (stored, total) while older mail
    is still being downloaded - else None, (indexed, total) while message text is still being downloaded for the
    search - else None)."""
    typ, select_data = imap.select(quote(folder), readonly=True)
    if typ != "OK":
        return [], True, None, None
    try:
        exists = int(select_data[0])
    except (TypeError, ValueError, IndexError):
        exists = 0
    try:
        uidvalidity = int(imap.response("UIDVALIDITY")[1][0])
    except (TypeError, ValueError, IndexError):
        log.warning("The server did not report UIDVALIDITY for %s, skipping the folder this time", folder)
        return [], True, None, None

    key = (account, folder)
    conn = db.connect(account)
    try:
        stored_validity, top_uid = db.folder_state(conn, folder)
        first_run = stored_validity != uidvalidity
        if first_run:
            db.reset_folder(conn, folder, uidvalidity)
            top_uid = 0
            _older.pop(key, None)
            _full_check.pop(key, None)

        typ, data = imap.uid("SEARCH", None, f"UID {top_uid + 1}:*" if top_uid else "ALL")
        found = [int(u) for u in data[0].split()] if typ == "OK" and data and data[0] else []
        new_uids = [u for u in found if u > top_uid]
        if not top_uid:
            # first run: the newest page appears at once, the rest of the history is downloaded below
            _older[key] = new_uids[:-WINDOW]
            new_uids = new_uids[-WINDOW:]
        new_rows = _fetch_rows(imap, conn, folder, new_uids)
        if folder == INBOX and top_uid:
            blocked = set(load_blocked_senders())
            hidden = [r["uid"] for r in new_rows if (r.get("address") or "").strip().lower() in blocked] if blocked else []
            if hidden:
                db.hide(conn, folder, hidden)

        with _repair_guard:
            repair = _repair.pop(key, None)
        if repair:
            try:
                _fetch_rows(imap, conn, folder, sorted(repair))      # those that no longer exist simply do not come back
            except Exception:
                schedule_repair(account, folder, list(repair))
                raise
            # mail we moved or deleted ourselves (the server did not confirm it) is not "new": no notification
            new_rows = [r for r in new_rows if r["uid"] not in repair]

        old_uids = [u for u in db.uids(conn, folder) if u <= top_uid]
        now = time.monotonic()
        full = now - _full_check.get(key, float("-inf")) >= _FULL_CHECK_SECONDS
        if not full:
            old_uids = old_uids[-_RECENT_FLAGS:]
        if old_uids and _check_flags(imap, conn, folder, old_uids, account) and full:
            _full_check[key] = now

        older = _older.get(key)
        if older is None:       # after a restart: what is still missing below the oldest stored message
            low = db.lowest_uid(conn, folder)
            older = []
            if low > 1:
                typ, data = imap.uid("SEARCH", None, f"UID 1:{low - 1}")
                older = [int(u) for u in data[0].split()] if typ == "OK" and data and data[0] else []
            _older[key] = older
        _fill_history(imap, conn, folder, older)
        db.set_folder_total(conn, folder, exists)
        if not older and exists > db.stored_count(conn, folder) \
                and now - _gap_check.get(key, float("-inf")) >= _GAP_CHECK_SECONDS:
            _gap_check[key] = now
            typ, data = imap.uid("SEARCH", None, "ALL")
            if typ == "OK" and data and data[0]:
                have = set(db.uids(conn, folder))
                gap = [u for u in map(int, data[0].split()) if u not in have]
                if gap:
                    log.info("Downloading %d message(s) missing from %s", len(gap), folder)
                    _fetch_rows(imap, conn, folder, gap[-WINDOW:])
        progress = (db.stored_count(conn, folder), exists) if older else None
        indexing = None if (older or not index) else _index_bodies(imap, conn, folder)     # headers first, then the text
    finally:
        conn.close()
    return new_rows, first_run, progress, indexing


_blocked_retry: dict = {}   # account -> UIDs from blocked senders that are hidden but not yet moved to Spam


def _send_to_junk(acc: accounts.Account, password: str, uids: list):
    conn = db.connect(acc.email)
    try:
        junk = db.folder_by_role(conn, "junk")
        if not junk:
            db.unhide(conn, INBOX, uids)
            return
    finally:
        conn.close()
    try:
        perform_action(acc, password, INBOX, uids, "move", junk)
    except Exception as e:
        log.warning("Moving %d message(s) from blocked senders failed: %r", len(uids), e)
        _blocked_retry.setdefault(acc.email, set()).update(uids)
        return
    conn = db.connect(acc.email)
    try:
        db.delete_messages(conn, INBOX, uids)
    finally:
        conn.close()
    log.info("Moved %d message(s) from blocked senders to %s", len(uids), junk)


def _move_blocked(acc: accounts.Account, password: str, rows: list) -> set:
    """New mail from a blocked sender was hidden the moment it was stored (see _sync_folder_locked): here it is moved
    to Spam on the server. Returns the UIDs of those messages, so they never produce a notification."""
    blocked = set(load_blocked_senders())
    leftover = _blocked_retry.pop(acc.email, set())
    if not blocked:
        if leftover:
            conn = db.connect(acc.email)
            try:
                db.unhide(conn, INBOX, sorted(leftover))
            finally:
                conn.close()
        return set()
    mine = {r["uid"] for r in rows if (r.get("address") or "").strip().lower() in blocked}
    todo = sorted(mine | leftover)
    if todo:
        _send_to_junk(acc, password, todo)
    return mine


def sync_folders(acc: accounts.Account, password: str, folders: list, index: bool = True) -> dict:
    imap = accounts.open_imap(acc, password, _SYNC_TIMEOUT)
    try:
        typ, data = imap.list()
        listed = parse_list(data) if typ == "OK" else []
        conn = db.connect(acc.email)
        try:
            if listed:
                db.set_folder_list(conn, listed)
        finally:
            conn.close()
        known = {name for name, _role in listed} or {INBOX}
        inbox_new = []
        more = {}       # folder -> (stored, total) for folders whose older mail is still being downloaded
        indexing = {}   # folder -> (indexed, total) for folders whose text is still being downloaded for the search
        with _repair_guard:
            repairs = [f for (a, f) in _repair if a == acc.email]
        for folder in dict.fromkeys([*folders, *repairs]):
            if _stopping() and folder != INBOX:      # a step-aside request ends a background pass between folders
                break
            if folder in known:
                rows, initial, progress, indexed = _sync_folder(imap, acc.email, folder, index)
                if folder == INBOX and not initial:
                    moved = _move_blocked(acc, password, rows)
                    inbox_new = [r for r in rows if r["unread"] and not r.get("spam") and r["uid"] not in moved]
                if progress:
                    more[folder] = progress
                if indexed:
                    indexing[folder] = indexed
            else:
                with _repair_guard:
                    _repair.pop((acc.email, folder), None)      # the folder no longer exists: nothing to repair
        return {"inbox_new": inbox_new, "more": more, "indexing": indexing, "stopped": _stopping()}
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def _part_text(part) -> str:
    try:
        return part.get_content()
    except (LookupError, UnicodeDecodeError, KeyError):
        return (part.get_payload(decode=True) or b"").decode("utf-8", "replace")


class MessageGone(ValueError):
    pass


def _fetch_raw(imap, uid: int, mark_seen: bool = False) -> bytes:
    typ, data = imap.uid("FETCH", str(uid), "(BODY[])" if mark_seen else "(BODY.PEEK[])")
    raw = next((item[1] for item in data if isinstance(item, tuple)), None) if typ == "OK" else None
    if raw is None:
        raise MessageGone("Message not found on the server")
    return raw


_CID = re.compile(r"cid:([^\"'\s)>]+)", re.I)
_INLINE_MAX = 4_000_000     # a photo pasted into a mail is a few MB
_INLINE_TOTAL = 12_000_000


def _inline_images(msg, html: str) -> str:
    """Embeds cid: images (logos, signatures) as data URIs so they can be shown offline."""
    if "cid:" not in html.lower():
        return html
    found = {}
    total = 0
    for part in msg.walk():
        cid = str(part.get("Content-ID") or "").strip().strip("<>")
        if not cid or part.get_content_maintype() != "image" or part.get_content_subtype() == "svg+xml":
            continue
        data = part.get_payload(decode=True) or b""
        if not data or len(data) > _INLINE_MAX or total + len(data) > _INLINE_TOTAL:
            continue
        total += len(data)
        found[cid.lower()] = f"data:{part.get_content_type()};base64,{base64.b64encode(data).decode('ascii')}"
    return _CID.sub(lambda m: found.get(unquote(m.group(1)).lower(), m.group(0)), html) if found else html


_BODY_TEXT = ("text/plain", "text/html")
_EXTRA_EXT = {"message/rfc822": ".eml", "text/calendar": ".ics", "application/pkcs7-signature": ".p7s",
              "application/x-pkcs7-signature": ".p7s", "application/pgp-signature": ".asc"}


def _attachment_parts(msg) -> list:
    """The real attachments, in a stable order (the list shown in the reader and the one saved from must agree).

    email's iter_attachments() lists a whole multipart container as one nameless "attachment" (signed mails) and
    hides the files inside it, and lists the extra text parts of Apple Mail, so the tree is walked here instead."""
    body = msg.get_body(preferencelist=("html", "plain"))
    html = ""
    if body is not None and body.get_content_subtype() == "html":
        html = _part_text(body).lower()
    found = []

    def visit(part):
        if part is body:
            return
        kind = part.get_content_type()
        if part.is_multipart() and kind != "message/rfc822":
            for sub in part.iter_parts():
                visit(sub)
            return
        if kind in _BODY_TEXT and not part.get_filename() and not part.is_attachment():
            return   # more of the message text, not a file
        cid = str(part.get("Content-ID") or "").strip().strip("<>").lower()
        if cid and part.get_content_maintype() == "image" and not part.is_attachment() and f"cid:{cid}" in html:
            return   # a logo or signature picture shown inside the message
        found.append(part)

    visit(msg)
    return found


def _decode_words(text: str) -> str:
    try:
        return str(make_header(decode_header(text)))
    except Exception:
        return text


def _attachment_name(part) -> str:
    """File name with an extension, so the saved file opens: falls back to Content-Type name, the description,
    the subject of an attached message, or a name made from the MIME type."""
    kind = part.get_content_type()
    name = part.get_filename()
    if not name:
        raw = part.get_param("name")
        name = collapse_rfc2231_value(raw) if isinstance(raw, tuple) else raw
    if not name:   # e.g. an unquoted =?UTF-8?B?...?= value, which the header parser refuses
        raw_type = next((str(v) for k, v in part.raw_items() if k.lower() == "content-type"), "")
        found = re.search(r'name\s*=\s*"?([^";]+)', raw_type, re.I)
        name = found.group(1).strip() if found else None
    if not name:
        name = part.get("Content-Description")
    if not name and kind == "message/rfc822":
        inner = part.get_payload(0) if part.is_multipart() and part.get_payload() else None
        name = str(inner["Subject"] or "") if inner is not None else ""
    name = " ".join(_decode_words(str(name or "")).split())
    extension = _EXTRA_EXT.get(kind) or (mimetypes.guess_extension(kind) if kind != "application/octet-stream" else "")
    if not name:
        return "attachment" + (extension or "")
    if extension and "." not in name.rsplit("/", 1)[-1][-6:]:
        name += extension
    return name


def _attachment_bytes(part) -> bytes:
    if part.get_content_type() == "message/rfc822" and part.is_multipart():
        inner = part.get_payload(0)   # the attached message itself, without the outer MIME headers
        return inner.as_bytes(policy=inner.policy.clone(utf8=True))   # utf8 keeps 8-bit headers as they were
    payload = part.get_payload(decode=True)
    return payload if payload is not None else part.as_bytes()


_LIGHT_MIN_BYTES = 1_500_000    # smaller messages are simply downloaded whole
_LIGHT_PART_MAX = 5_000_000


def _joined(data) -> bytes:
    out = b""
    for item in data:
        if isinstance(item, tuple):
            head, literal = item
            out += head[:head.rindex(b"{")] + b'"' + literal.replace(b"\\", b"\\\\").replace(b'"', b'\\"') + b'"'
        elif isinstance(item, bytes):
            out += item
    return out


def _bs_tokens(raw: bytes) -> list:
    out, i, n = [], 0, len(raw)
    while i < n:
        c = raw[i:i + 1]
        if c in (b" ", b"\r", b"\n", b"\t"):
            i += 1
        elif c in (b"(", b")"):
            out.append(c.decode())
            i += 1
        elif c == b'"':
            j, buf = i + 1, bytearray()
            while raw[j:j + 1] != b'"':
                if raw[j:j + 1] == b"\\":
                    j += 1
                buf += raw[j:j + 1]
                j += 1
            out.append(bytes(buf))
            i = j + 1
        else:
            j = i
            while j < n and raw[j:j + 1] not in (b" ", b"(", b")", b"\r", b"\n", b'"'):
                j += 1
            word = raw[i:j]
            out.append(None if word.upper() == b"NIL" else int(word) if word.isdigit() else word)
            i = j
    return out


def _bs_list(tokens: list, i: int):
    items = []
    i += 1
    while tokens[i] != ")":
        if tokens[i] == "(":
            sub, i = _bs_list(tokens, i)
            items.append(sub)
        else:
            items.append(tokens[i])
            i += 1
    return items, i + 1


def _bs_params(node) -> dict:
    if not isinstance(node, list):
        return {}
    return {node[k].decode("latin-1").lower(): node[k + 1].decode("latin-1") for k in range(0, len(node) - 1, 2)
            if isinstance(node[k], bytes) and isinstance(node[k + 1], bytes)}


def _bs_tree(node: list, prefix: str) -> dict:
    if isinstance(node[0], list):
        kids = []
        while isinstance(node[len(kids)], list):
            k = len(kids) + 1
            kids.append(_bs_tree(node[k - 1], f"{prefix}.{k}" if prefix else str(k)))
        return {"multi": True, "sub": node[len(kids)].decode("latin-1").lower(), "kids": kids}
    main, sub = node[0].decode("latin-1").lower(), node[1].decode("latin-1").lower()
    kind = f"{main}/{sub}"
    md5 = 8 if main == "text" else 10 if kind == "message/rfc822" else 7
    disp = node[md5 + 1] if len(node) > md5 + 1 else None
    disposition = (disp[0].decode("latin-1").lower(), _bs_params(disp[1] if len(disp) > 1 else None)) \
        if isinstance(disp, list) and disp else ("", {})
    envelope = node[7] if kind == "message/rfc822" else None
    subject = envelope[1] if isinstance(envelope, list) and len(envelope) > 1 and isinstance(envelope[1], bytes) else None
    return {"multi": False, "number": prefix or "1", "kind": kind, "params": _bs_params(node[2]), "id": node[3],
            "desc": node[4] or subject, "enc": (node[5] or b"7bit").decode("latin-1").lower(),
            "size": node[6] if isinstance(node[6], int) else 0, "disp": disposition}


def _bs_wanted(tree: dict, found: list, budget: list):
    """The numbers of the parts worth downloading: the message text and small pictures shown inside it."""
    if tree["multi"]:
        for kid in tree["kids"]:
            _bs_wanted(kid, found, budget)
        return
    names = [k for k in (*tree["params"], *tree["disp"][1]) if k.startswith(("name", "filename"))]
    if tree["disp"][0] == "attachment":
        return
    if tree["kind"] in _BODY_TEXT and not names and tree["size"] <= _LIGHT_PART_MAX:
        found.append(tree["number"])
    elif tree["kind"].startswith("image/") and tree["kind"] != "image/svg+xml" and tree["id"] \
            and tree["size"] * 3 // 4 <= _INLINE_MAX and budget[0] >= tree["size"]:
        budget[0] -= tree["size"]
        found.append(tree["number"])


def _bs_param_text(params: dict) -> str:
    return "; ".join(f"{k}={v}" if k.endswith("*") else '{}="{}"'.format(k, v.replace("\\", "\\\\").replace('"', '\\"'))
                     for k, v in params.items())


def _bs_render(tree: dict, content: dict, counter: list) -> bytes:
    if tree["multi"]:
        counter[0] += 1
        boundary = f"=_hots{counter[0]}".encode()
        body = b"".join(b"--" + boundary + b"\r\n" + _bs_render(kid, content, counter) + b"\r\n" for kid in tree["kids"])
        return b'Content-Type: multipart/' + tree["sub"].encode() + b'; boundary="' + boundary + b'"\r\n\r\n' \
            + body + b"--" + boundary + b"--\r\n"
    head = [f'Content-Type: {tree["kind"]}' + ("; " + _bs_param_text(tree["params"]) if tree["params"] else ""),
            f'Content-Transfer-Encoding: {tree["enc"]}']
    if tree["id"]:
        head.append("Content-ID: " + tree["id"].decode("latin-1"))
    if tree["desc"]:
        head.append("Content-Description: " + tree["desc"].decode("latin-1"))
    if tree["disp"][0]:
        params = _bs_param_text(tree["disp"][1])
        head.append(f'Content-Disposition: {tree["disp"][0]}' + ("; " + params if params else ""))
    head.append(f'X-HOTS-Section: {tree["number"]}')
    head.append(f'X-HOTS-Raw: {tree["size"]}')
    body = content.get(tree["number"])
    if body is None:
        size = tree["size"] * 57 // 78 if tree["enc"] == "base64" else tree["size"]
        head.append(f"X-HOTS-Size: {size}")
        body = b""
    return "\r\n".join(head).encode("latin-1") + b"\r\n\r\n" + body


_MIME_HEADERS = (b"content-type", b"content-transfer-encoding", b"mime-version", b"content-disposition",
                 b"content-id", b"content-description")


def _without_mime_headers(raw: bytes) -> bytes:
    out, skip = [], False
    for line in raw.replace(b"\r\n", b"\n").split(b"\n"):
        if line[:1] in (b" ", b"\t"):
            if not skip:
                out.append(line)
            continue
        skip = line.split(b":", 1)[0].strip().lower() in _MIME_HEADERS
        if line and not skip:
            out.append(line)
    return b"\r\n".join(out) + b"\r\nMIME-Version: 1.0\r\n"


def _fetch_tree(imap, uid: int):
    typ, data = imap.uid("FETCH", str(uid), "(RFC822.SIZE BODYSTRUCTURE)")
    if typ != "OK":
        return None
    info = _joined(data)
    size = re.search(rb"RFC822\.SIZE (\d+)", info)
    if not size:
        return None
    tokens = _bs_tokens(info[info.upper().index(b"BODYSTRUCTURE") + 13:])
    return int(size.group(1)), _bs_tree(_bs_list(tokens, tokens.index("("))[0], "")


def _fetch_skeleton(imap, uid: int, mark_seen: bool, tree: dict, numbers: list):
    peek = "BODY" if mark_seen else "BODY.PEEK"
    typ, data = imap.uid("FETCH", str(uid), "(" + " ".join(f"{peek}[{n}]" for n in ["HEADER", *numbers]) + ")")
    if typ != "OK":
        return None
    header, content = b"", {}
    for item in data:
        found = re.search(rb"BODY\[([^\]]*)\]", item[0]) if isinstance(item, tuple) else None
        if found:
            if found.group(1) == b"HEADER":
                header = item[1]
            else:
                content[found.group(1).decode()] = item[1]
    if not header:
        return None
    return _without_mime_headers(header) + _bs_render(tree, content, [0])


def _fetch_light(imap, uid: int, mark_seen: bool):
    """A big message (attachments) rebuilt without the attachments: the headers, the text and the small inline
    pictures are downloaded, the attachments only keep their names and sizes. None: download it whole."""
    got = _fetch_tree(imap, uid)
    if got is None or got[0] <= _LIGHT_MIN_BYTES:
        return None
    numbers = []
    _bs_wanted(got[1], numbers, [_INLINE_TOTAL])
    return _fetch_skeleton(imap, uid, mark_seen, got[1], numbers)


def _attachment_size(part) -> int:
    declared = part.get("X-HOTS-Size")
    return int(declared) if declared else len(_attachment_bytes(part))


def _copy_from_twin(acc: accounts.Account, password: str, folder: str, uid: int, mark_seen: bool) -> bool:
    """Gmail keeps one mail under several labels (Inbox, All Mail, Sent): when its text is already stored for one
    of them, the other folder gets the same copy and nothing is downloaded. The Message-ID (a few bytes) says
    for sure that it is the same mail."""
    conn = db.connect(acc.email)
    try:
        if not db.has_body_twin(conn, folder, uid):
            return False
    finally:
        conn.close()

    def ask(imap):
        typ, data = imap.uid("FETCH", str(uid), "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
        raw = next((item[1] for item in data if isinstance(item, tuple)), None) if typ == "OK" else None
        if raw is None:
            raise MessageGone("Message not found on the server")
        return str(message_from_bytes(raw, policy=policy.default)["Message-ID"] or "").strip()

    session = imap_session.get(acc, password)
    message_id = session.run(folder, ask)
    conn = db.connect(acc.email)
    try:
        if not db.copy_body_twin(conn, folder, uid, message_id):
            return False
        if mark_seen:
            db.set_read(conn, folder, uid)
    finally:
        conn.close()
    if mark_seen:       # the server's "read" flag is per mail, not per folder, but it is set by downloading the text
        session.run(folder, lambda imap: imap.uid("STORE", str(uid), "+FLAGS", "(\\Seen)"))
    return True


def fetch_body(acc: accounts.Account, password: str, folder: str, uid: int, mark_seen: bool = True,
               check_size: bool = True):
    if _copy_from_twin(acc, password, folder, uid, mark_seen):
        return
    def load(imap):
        raw = None
        if check_size:
            try:
                raw = _fetch_light(imap, uid, mark_seen)
            except (ValueError, IndexError, KeyError, TypeError, AttributeError):
                pass        # an unusual structure: the whole message is downloaded instead
        return raw if raw is not None else _fetch_raw(imap, uid, mark_seen)

    raw = imap_session.get(acc, password).run(folder, load)

    msg = message_from_bytes(raw, policy=policy.default)
    html = text = ""
    part = msg.get_body(preferencelist=("html", "plain"))
    if part is not None:
        content = _part_text(part)
        if part.get_content_subtype() == "html":
            html = _inline_images(msg, content)
        else:
            text = content
    attachments = [[_attachment_name(att), _attachment_size(att)] for att in _attachment_parts(msg)]
    unsub, one_click = _unsubscribe_info(msg)

    conn = db.connect(acc.email)
    try:
        db.save_body(
            conn, folder, uid, html, text, json.dumps(attachments),
            str(msg["Message-ID"] or "").strip(),
            " ".join(str(msg["References"] or "").split()),
            parseaddr(str(msg["Reply-To"] or ""))[1],
            " ".join(str(msg["To"] or "").split()),
            " ".join(str(msg["Cc"] or "").split()),
            unsub, one_click, " ".join(str(msg["Bcc"] or "").split()),
        )
        if mark_seen:
            db.set_read(conn, folder, uid)
    finally:
        conn.close()


_prefetch_skipped = {}      # (account, folder) -> uids not asked for again until restart (too big, or gone from the server)


def _prefetch_folder(acc: accounts.Account, password: str, folder: str, since_ts: int, deadline: float,
                     unread_since_ts=None) -> tuple:
    """Returns (messages downloaded, True when the time ran out with more of them still waiting)."""
    skipped = _prefetch_skipped.setdefault((acc.email, folder), set())
    session = imap_session.get(acc, password)
    fetched = failures = 0
    while True:
        if is_shutting_down():
            return fetched, False
        if time.monotonic() >= deadline:
            return fetched, True
        conn = db.connect(acc.email)
        try:
            uids = db.uids_without_body_since(conn, folder, since_ts, _PREFETCH_BATCH, skipped, unread_since_ts)
        finally:
            conn.close()
        if not uids:
            return fetched, False
        sizes = session.run(folder, lambda imap: _fetch_sizes(imap, uids))
        for uid in uids:
            if is_shutting_down():
                return fetched, False
            if time.monotonic() >= deadline:
                return fetched, True
            size = sizes.get(uid)
            if size is None:
                skipped.add(uid)        # already gone from the server
                continue
            try:
                # a big message (attachments) is fetched "light": the text and the names of the attachments only
                fetch_body(acc, password, folder, uid, mark_seen=False, check_size=size > _PREFETCH_MAX_BYTES)
                fetched += 1
                failures = 0
            except Exception as e:
                # one bad message must not block the rest (it would be the first in line on every synchronisation)
                skipped.add(uid)
                failures += 1
                _log.failure(log, f"Background download of {folder}/{uid} failed", e)
                if failures >= 3:       # most likely the connection, try again on the next synchronisation
                    return fetched, False


_UNREAD_PREFETCH_DAYS = 180     # unread mail of the inbox is downloaded this far back at least


def prefetch_bodies(acc: accounts.Account, password: str) -> tuple:
    """Downloads the text of recent mail (Inbox and Sent, as far back as the setting says; unread mail of the inbox
    further back still), newest first, for a limited time per call. Returns (messages downloaded, True when more
    are waiting): the caller then comes back soon instead of waiting for the next regular synchronisation."""
    days = prefetch_days(load_settings())
    now = int(time.time())
    since_ts = now - days * 86400 if days else 0
    unread_since_ts = now - max(days, _UNREAD_PREFETCH_DAYS) * 86400 if days else 0
    conn = db.connect(acc.email)
    try:
        folders = [INBOX] + [f for f in db.folder_names_by_role(conn, "sent") if f != INBOX]
    finally:
        conn.close()
    deadline = time.monotonic() + _PREFETCH_BUDGET_SECONDS
    fetched, more = 0, False
    for folder in folders:
        if is_shutting_down():
            return fetched, False
        if time.monotonic() >= deadline:
            more = True
            break
        count, folder_more = _prefetch_folder(acc, password, folder, since_ts, deadline,
                                              unread_since_ts if folder == INBOX else None)
        fetched += count
        more = more or folder_more
    return fetched, more


_CHUNK_FIRST = 262_144       # the first piece is small, so the progress shows at once...
_CHUNK_MAX = 1_048_576      # ...and the pieces grow, but not much: the progress moves in steps of one piece
_targets = {}               # (account, folder, uid, index) -> where the attachment lives, kept for the next time


class Cancelled(Exception):
    pass


def _attachment_target(imap, uid: int, index: int):
    """Where the attachment lives on the server: (section, encoding, encoded size). The structure is rebuilt the
    same way as for the reader, so the index means the same file."""
    got = _fetch_tree(imap, uid)
    if got is None:
        return None
    numbers = []
    _bs_wanted(got[1], numbers, [0])
    raw = _fetch_skeleton(imap, uid, False, got[1], numbers)
    if raw is None:
        return None
    part = _attachment_parts(message_from_bytes(raw, policy=policy.default))[index]
    return part["X-HOTS-Section"], str(part["Content-Transfer-Encoding"] or "7bit").lower(), int(part["X-HOTS-Raw"])


def _fetch_chunk(imap, uid: int, section: str, offset: int, size: int) -> bytes:
    typ, data = imap.uid("FETCH", str(uid), f"(BODY.PEEK[{section}]<{offset}.{size}>)")
    chunk = next((item[1] for item in data if isinstance(item, tuple)), b"") if typ == "OK" else b""
    if not chunk:
        raise ValueError("The server returned no data")
    return chunk


def _stream_part(acc, password: str, folder: str, uid: int, target: tuple, path: str, progress):
    """Downloads one part in pieces (the session is free between them) and writes it as it arrives; the file
    appears under its name only when it is complete."""
    section, encoding, total = target
    session = imap_session.get(acc, password, "attachments")
    temp = path + ".part"
    offset, pending, kept = 0, b"", []
    piece = _CHUNK_FIRST
    try:
        with open(temp, "wb") as out:
            while offset < total:
                if is_shutting_down():
                    raise Cancelled()
                size = min(piece, total - offset)
                piece = min(piece * 2, _CHUNK_MAX)
                chunk = session.run(folder, lambda imap: _fetch_chunk(imap, uid, section, offset, size))
                offset += len(chunk)
                if encoding == "base64":
                    pending += chunk.translate(None, b"\r\n \t")
                    usable = len(pending) // 4 * 4
                    out.write(base64.b64decode(pending[:usable]))
                    pending = pending[usable:]
                elif encoding == "quoted-printable":
                    kept.append(chunk)
                else:
                    out.write(chunk)
                progress(offset, total)
            if pending:
                out.write(base64.b64decode(pending + b"=" * (-len(pending) % 4)))
            if kept:
                out.write(quopri.decodestring(b"".join(kept)))
        os.replace(temp, path)
    except BaseException:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise


def save_attachment(acc: accounts.Account, password: str, folder: str, uid: int, index: int, path: str,
                    progress=None):
    if index >= 0:
        key = (acc.email.lower(), folder, uid, index)
        target = _targets.get(key)
        if target is None:
            try:
                target = imap_session.get(acc, password, "attachments").run(
                    folder, lambda imap: _attachment_target(imap, uid, index))
            except (ValueError, IndexError, KeyError, TypeError, AttributeError):
                target = None       # an unusual structure: the whole message is downloaded instead
            if target is not None:
                if len(_targets) >= 200:
                    _targets.pop(next(iter(_targets)))
                _targets[key] = target
        if target is not None:
            _stream_part(acc, password, folder, uid, target, path, progress or (lambda done, total: None))
            return
    raw = imap_session.get(acc, password, "attachments").run(folder, lambda imap: _fetch_raw(imap, uid))
    data = raw if index < 0 else _attachment_bytes(_attachment_parts(message_from_bytes(raw, policy=policy.default))[index])
    with open(path, "wb") as f:
        f.write(data)


class AttachmentWorker(QThread):
    finished_ok = Signal(str)
    failed = Signal(str)
    progress = Signal(int)

    def __init__(self, acc: accounts.Account, password: str, folder: str, uid: int, index: int, path: str,
                 parent=None):
        super().__init__(parent)
        self.acc = acc
        self.folder = folder
        self.uid = uid
        self.index = index
        self.path = path
        self._password = password

    def run(self):
        last = [-1]

        def report(done: int, total: int):
            percent = done * 100 // total if total else 100
            if percent != last[0]:
                last[0] = percent
                self.progress.emit(percent)

        try:
            save_attachment(self.acc, self._password, self.folder, self.uid, self.index, self.path, report)
            self.finished_ok.emit(self.path)
        except Cancelled:
            pass
        except Exception as e:
            _log.failure(log, f"Saving attachment {self.index} of {self.folder}/{self.uid} failed", e)
            self.failed.emit(_log.explain(e))


class BodyWorker(QThread):
    loaded = Signal(int)
    failed = Signal(int, str)
    gone = Signal(int)

    def __init__(self, acc: accounts.Account, password: str, folder: str, uid: int, mark_seen: bool = True,
                 parent=None):
        super().__init__(parent)
        self.acc = acc
        self.folder = folder
        self.uid = uid
        self.mark_seen = mark_seen
        self._password = password

    def run(self):
        try:
            fetch_body(self.acc, self._password, self.folder, self.uid, self.mark_seen)
            self.loaded.emit(self.uid)
        except MessageGone as e:
            log.info("Message %s/%s is no longer on the server (moved or deleted there)", self.folder, self.uid)
            self.gone.emit(self.uid)
        except Exception as e:
            _log.failure(log, f"Fetching message {self.folder}/{self.uid} failed", e)
            self.failed.emit(self.uid, _log.explain(e))


class SyncWorker(QThread):
    finished_ok = Signal(object)
    failed = Signal(str)
    prefetched = Signal()

    def __init__(self, acc: accounts.Account, password: str, folders: list, parent=None):
        super().__init__(parent)
        self.acc = acc
        self.folders = folders
        self._password = password
        self.backlog = False        # True: the background download ran out of time with more mail waiting

    def run(self):
        try:
            self.finished_ok.emit(sync_folders(self.acc, self._password, self.folders))
        except Exception as e:
            if not is_shutting_down():      # closing the program cuts the connections on purpose
                _log.failure(log, "Synchronization failed", e)
            self.failed.emit(_log.explain(e))
            return
        if setting_flag(load_settings(), "prefetch_bodies", True):
            try:
                fetched, self.backlog = prefetch_bodies(self.acc, self._password)
                if fetched:
                    self.prefetched.emit()
            except Exception as e:
                if not is_shutting_down():
                    _log.failure(log, "Background download failed", e)


class WarmWorker(QThread):
    """Low-priority pass over the folders nobody has opened yet (Trash, Spam, Archive...), so their counts and
    their search index are ready before the user clicks them. It steps aside when asked to
    (requestInterruption): the result then says `stopped`, and the same pass is simply run again later."""
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, acc: accounts.Account, password: str, folders: list, index: bool, parent=None):
        super().__init__(parent)
        self.acc = acc
        self.folders = folders
        self.index = index          # False: headers only (fast, gives the counts); True: also the message text
        self._password = password

    def run(self):
        try:
            self.finished_ok.emit(sync_folders(self.acc, self._password, self.folders, self.index))
        except Exception as e:
            if not is_shutting_down():
                _log.failure(log, "Background folder download failed", e)
            self.failed.emit(_log.explain(e))


def _mark_deleted(imap, ids: str):
    """A refusal is an error: the caller then re-reads these messages, so the list shows what the server really
    still has (otherwise they would vanish from the list and stay on the server)."""
    typ, data = imap.uid("STORE", ids, "+FLAGS", "(\\Deleted)")
    if typ != "OK":
        reason = " ".join(d.decode("utf-8", "replace") if isinstance(d, bytes) else str(d) for d in (data or []) if d)
        raise ValueError(f"The server did not mark the messages as deleted: {reason or typ}")


def _expunge(imap, ids: str):
    if "UIDPLUS" in imap.capabilities:
        _mark_deleted(imap, ids)
        typ, _data = imap.uid("EXPUNGE", ids)
        if typ != "OK":
            raise ValueError("The server did not remove the deleted messages")
        return
    typ, data = imap.uid("SEARCH", None, "DELETED")
    mine = set(ids.split(","))
    others = [u.decode() for u in data[0].split() if u.decode() not in mine] if typ == "OK" and data and data[0] else []
    if others:
        imap.uid("STORE", ",".join(others), "-FLAGS", "(\\Deleted)")
    try:
        _mark_deleted(imap, ids)
        imap.expunge()
    finally:
        if others:
            imap.uid("STORE", ",".join(others), "+FLAGS", "(\\Deleted)")


_ACTION_CHUNK = 500      # keeps every IMAP command line a sensible length


def _copy(imap, ids: str, target: str):
    """COPY with one retry: servers (Gmail especially) sometimes answer NO to a perfectly valid COPY when busy.
    The server's own reason is kept in the error, so the log says why it failed."""
    reason = ""
    for attempt in (0, 1):
        typ, data = imap.uid("COPY", ids, quote(target))
        if typ == "OK":
            return
        reason = " ".join(d.decode("utf-8", "replace") if isinstance(d, bytes) else str(d) for d in (data or []) if d)
        if attempt == 0:
            log.warning("COPY to %s refused (%s), retrying", target, reason or typ)
            time.sleep(1.5)
    raise ValueError(f"Copy to {target} failed: {reason or typ}")


def perform_action(acc: accounts.Account, password: str, folder: str, uids: list, op: str, target: str = ""):
    def run(imap):
        targets = uids
        if op == "empty":
            typ, data = imap.uid("SEARCH", None, "ALL")
            targets = [int(u) for u in data[0].split()] if typ == "OK" and data and data[0] else []
        for start in range(0, len(targets), _ACTION_CHUNK):
            ids = ",".join(str(u) for u in targets[start:start + _ACTION_CHUNK])
            if op == "read":
                imap.uid("STORE", ids, "+FLAGS", "(\\Seen)")
            elif op == "unread":
                imap.uid("STORE", ids, "-FLAGS", "(\\Seen)")
            elif op == "flag":
                imap.uid("STORE", ids, "+FLAGS", "(\\Flagged)")
            elif op == "unflag":
                imap.uid("STORE", ids, "-FLAGS", "(\\Flagged)")
            elif op == "move":
                _copy(imap, ids, target)
                _expunge(imap, ids)
            elif op in ("delete", "empty"):
                _expunge(imap, ids)

    imap_session.get(acc, password).run(folder, run)


class FreeSpaceWorker(QThread):
    """Deletes the stored texts and pictures of one account and shrinks its database (a big file takes a while)."""

    def __init__(self, email: str, parent=None):
        super().__init__(parent)
        self.email = email

    def run(self):
        try:
            conn = db.connect(self.email)
            try:
                db.drop_bodies(conn)
            finally:
                conn.close()
        except Exception as e:
            if not is_shutting_down():
                _log.failure(log, "Freeing disk space failed", e)


class ActionWorker(QThread):
    finished_ok = Signal()
    failed = Signal(str)

    def __init__(self, acc: accounts.Account, password: str, folder: str, uids: list, op: str, target: str = "",
                 parent=None):
        super().__init__(parent)
        self.acc = acc
        self.folder = folder
        self.uids = uids
        self.op = op
        self.target = target
        self._password = password

    def run(self):
        try:
            perform_action(self.acc, self._password, self.folder, self.uids, self.op, self.target)
            self.finished_ok.emit()
        except Exception as e:
            _log.failure(log, f"Action {self.op} failed", e)
            self.failed.emit(_log.explain(e))
