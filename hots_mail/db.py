import html as _html
import json
import re
import shutil
import sqlite3
import threading
import time
import unicodedata
from email.utils import getaddresses
from functools import lru_cache
from pathlib import Path

from . import image_store
from . import log as _log
from .constants import MAIL_DIR, SETTINGS_PATH

log = _log.get("db")

LEGACY_DB_PATH = SETTINGS_PATH.parent / "mail.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS folders (
    name TEXT PRIMARY KEY,
    uidvalidity INTEGER,
    role TEXT NOT NULL DEFAULT '',
    total INTEGER NOT NULL DEFAULT 0,
    keep INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
    folder TEXT NOT NULL,
    uid INTEGER NOT NULL,
    subject TEXT NOT NULL,
    sender TEXT NOT NULL,
    address TEXT NOT NULL,
    date_ts INTEGER NOT NULL,
    unread INTEGER NOT NULL,
    category TEXT NOT NULL,
    flagged INTEGER NOT NULL DEFAULT 0,
    auth INTEGER NOT NULL DEFAULT -1,
    PRIMARY KEY (folder, uid)
);
CREATE TABLE IF NOT EXISTS bodies (
    folder TEXT NOT NULL,
    uid INTEGER NOT NULL,
    html TEXT NOT NULL,
    text TEXT NOT NULL,
    attachments TEXT NOT NULL,
    message_id TEXT NOT NULL,
    refs TEXT NOT NULL,
    reply_to TEXT NOT NULL,
    to_addrs TEXT NOT NULL,
    cc_addrs TEXT NOT NULL,
    preview TEXT NOT NULL DEFAULT '',
    unsub TEXT NOT NULL DEFAULT '',
    unsub_post INTEGER NOT NULL DEFAULT 0,
    bcc_addrs TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (folder, uid)
);
CREATE INDEX IF NOT EXISTS idx_messages_date ON messages (folder, date_ts DESC);
CREATE INDEX IF NOT EXISTS idx_bodies_message_id ON bodies (message_id);
CREATE INDEX IF NOT EXISTS idx_messages_address ON messages (lower(address), folder, date_ts DESC);
CREATE TABLE IF NOT EXISTS snoozed (
    folder TEXT NOT NULL,
    uid INTEGER NOT NULL,
    until_ts INTEGER NOT NULL,
    PRIMARY KEY (folder, uid)
);
CREATE TABLE IF NOT EXISTS pending (
    folder TEXT NOT NULL,
    uid INTEGER NOT NULL,
    PRIMARY KEY (folder, uid)
);
CREATE TABLE IF NOT EXISTS contact_edits (
    address TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    hidden INTEGER NOT NULL DEFAULT 0,
    phone TEXT NOT NULL DEFAULT '',
    company TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    photo BLOB,
    trusted INTEGER NOT NULL DEFAULT 0
);
"""

# Gmail's "All Mail" (the archive) also holds everything that is still in the inbox: such copies are not shown there,
# so the archive lists what was really archived. The copy is recognised by its headers (same time, sender and subject).
_GMAIL_ARCHIVE_COPY = ("(m.folder LIKE '[Gmail]/%' OR m.folder LIKE '[Google Mail]/%') "
                       "AND EXISTS (SELECT 1 FROM folders f WHERE f.name = m.folder AND f.role = 'archive') "
                       "AND EXISTS (SELECT 1 FROM messages i WHERE i.folder = 'INBOX' AND i.date_ts = m.date_ts "
                       "AND i.address = m.address AND i.subject = m.subject)")

_VISIBLE = ("NOT EXISTS (SELECT 1 FROM snoozed s WHERE s.folder = m.folder AND s.uid = m.uid) "
            "AND NOT EXISTS (SELECT 1 FROM pending p WHERE p.folder = m.folder AND p.uid = m.uid) "
            f"AND NOT ({_GMAIL_ARCHIVE_COPY})")


_HIDDEN = re.compile(r"[\u200b-\u200f\u034f\u00ad\u2060\ufeff\u00a0]+")
_BLOCK_OPEN = re.compile(r"<(style|script|head)\b", re.I)
_BLOCK_CLOSE = {name: re.compile(rf"</{name}\s*>", re.I) for name in ("style", "script", "head")}
_TAGS = re.compile(r"<[^<>]*>")


def _without_blocks(html: str) -> str:
    """Drops <style>/<script>/<head> blocks in linear time (a lazy regex is quadratic on unclosed tags)."""
    parts, pos, unclosed = [], 0, set()
    for m in _BLOCK_OPEN.finditer(html):
        name = m.group(1).lower()
        if m.start() < pos or name in unclosed:
            continue
        close = _BLOCK_CLOSE[name].search(html, m.end())
        if close is None:
            unclosed.add(name)
            continue
        parts.append(html[pos:m.start()])
        pos = close.end()
    parts.append(html[pos:])
    return " ".join(parts)


def plain_text(html: str, text: str) -> str:
    source = _TAGS.sub(" ", _without_blocks(html)) if html else text
    return " ".join(_HIDDEN.sub(" ", _html.unescape(source)).split())


def make_preview(html: str, text: str) -> str:
    return plain_text(html, text)[:160]


# ---- searching inside the messages --------------------------------------------------------------------------
# The text of every message is kept in a full-text index (SQLite FTS5), so a search finds words anywhere in a
# mail, not only in the sender and subject. Words are matched by their beginning, ignoring case and accents.

_SEARCH_SCHEMA = """
CREATE TABLE IF NOT EXISTS indexed (
    id INTEGER PRIMARY KEY,
    folder TEXT NOT NULL,
    uid INTEGER NOT NULL,
    UNIQUE (folder, uid)
);
CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(text, tokenize = 'unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS messages_unindex AFTER DELETE ON messages BEGIN
    DELETE FROM search_fts WHERE rowid IN (SELECT id FROM indexed WHERE folder = old.folder AND uid = old.uid);
    DELETE FROM indexed WHERE folder = old.folder AND uid = old.uid;
END;
"""
_TEXT_LIMIT = 20_000
_fts = None


def fts_available() -> bool:
    """False when this SQLite was built without FTS5: the search then only covers sender, subject and address."""
    global _fts
    if _fts is None:
        try:
            sqlite3.connect(":memory:").execute("CREATE VIRTUAL TABLE t USING fts5(x)")
            _fts = True
        except sqlite3.Error:
            _fts = False
    return _fts


def fold(text) -> str:
    """Lower case without accents ('Łódź' -> 'lodz'), so a word is found however it was typed."""
    text = text or ""
    if text.isascii():
        return text.lower()
    text = text.lower().replace("ł", "l").replace("đ", "d").replace("ø", "o").replace("ß", "ss")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def _attachment_names(raw: str) -> str:
    try:
        return " ".join(str(item[0]) for item in json.loads(raw or "[]"))
    except (ValueError, TypeError, IndexError):
        return ""


def index_messages(conn, folder: str, items: list):
    """items: (uid, text). A message with no text still gets an entry, which marks it as done."""
    if not fts_available() or not items:
        return
    with conn:
        for uid, text in items:
            row = conn.execute("SELECT id FROM indexed WHERE folder = ? AND uid = ?", (folder, uid)).fetchone()
            if row:
                conn.execute("DELETE FROM search_fts WHERE rowid = ?", (row[0],))
                rowid = row[0]
            else:
                rowid = conn.execute("INSERT INTO indexed (folder, uid) VALUES (?, ?)", (folder, uid)).lastrowid
            conn.execute("INSERT INTO search_fts (rowid, text) VALUES (?, ?)", (rowid, fold(text)[:_TEXT_LIMIT]))


def index_from_bodies(conn, folder: str, limit: int = 500):
    if not fts_available():
        return
    rows = conn.execute(
        "SELECT b.uid, b.html, b.text, b.attachments FROM bodies b "
        "LEFT JOIN indexed i ON i.folder = b.folder AND i.uid = b.uid "
        "WHERE b.folder = ? AND i.id IS NULL LIMIT ?", (folder, limit)).fetchall()
    index_messages(conn, folder, [(r["uid"], f"{plain_text(r['html'], r['text'])} {_attachment_names(r['attachments'])}")
                                  for r in rows])


def unindexed_uids(conn, folder: str, limit: int) -> list:
    return [r[0] for r in conn.execute(
        "SELECT m.uid FROM messages m LEFT JOIN indexed i ON i.folder = m.folder AND i.uid = m.uid "
        "WHERE m.folder = ? AND i.id IS NULL ORDER BY m.uid DESC LIMIT ?", (folder, limit))]


def indexed_count(conn, folder: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM indexed WHERE folder = ?", (folder,)).fetchone()[0]


def folder_role(conn, folder: str) -> str:
    row = conn.execute("SELECT role FROM folders WHERE name = ?", (folder,)).fetchone()
    return row[0] if row else ""


def _load_hits(conn, folder: str, needle: str) -> bool:
    """Puts the UIDs whose text contains every word of `needle` (as a word beginning) into a temporary table."""
    words = [w for w in needle.split() if re.search(r"\w", w)]
    if not words or not fts_available():
        return False
    query = " AND ".join('"' + w.replace('"', '""') + '"*' for w in words)
    try:
        uids = [r[0] for r in conn.execute(
            "SELECT uid FROM indexed WHERE folder = ? AND id IN (SELECT rowid FROM search_fts WHERE search_fts MATCH ?)",
            (folder, query))]
    except sqlite3.Error:
        return False
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS _hits (uid INTEGER PRIMARY KEY)")
    conn.execute("DELETE FROM _hits")
    conn.executemany("INSERT INTO _hits (uid) VALUES (?)", [(u,) for u in uids])
    return bool(uids)


_migrated = set()
_migrate_lock = threading.Lock()


def _path(account: str):
    return MAIL_DIR / (re.sub(r"[^A-Za-z0-9._@-]", "_", account.lower()) + ".db")


def adopt_legacy(account: str):
    target = _path(account)
    if LEGACY_DB_PATH.exists() and not target.exists():
        MAIL_DIR.mkdir(parents=True, exist_ok=True)
        try:
            LEGACY_DB_PATH.rename(target)
        except OSError:
            pass


def _images_folder(conn):
    row = conn.execute("PRAGMA database_list").fetchone()
    return Path(row[2]).with_suffix(".images") if row and row[2] else None


def _forget_images(conn, folder=None, uids=None):
    images = _images_folder(conn)
    if images is None or not images.exists():
        return
    try:
        if uids is None:
            query, args = "SELECT html FROM bodies", ()
            if folder is not None:
                query, args = query + " WHERE folder = ?", (folder,)
            pages = [r[0] for r in conn.execute(query, args)]
        else:
            pages = []
            for i in range(0, len(uids), 400):
                chunk = uids[i:i + 400]
                marks = ",".join("?" * len(chunk))
                pages += [r[0] for r in conn.execute(
                    f"SELECT html FROM bodies WHERE folder = ? AND uid IN ({marks})", [folder, *chunk])]
        image_store.forget_html(images, pages)
    except sqlite3.Error as e:
        log.info("Saved pictures of deleted mail were not removed: %s", _log.explain(e))


def delete_db(account: str) -> bool:
    base = _path(account)
    shutil.rmtree(base.with_suffix(".images"), ignore_errors=True)
    _migrated.discard(base)
    for path in (base, *(base.with_name(base.name + suffix) for suffix in ("-journal", "-wal", "-shm"))):
        for attempt in range(5):
            try:
                path.unlink(missing_ok=True)
                break
            except OSError as e:
                if attempt == 4:
                    log.warning("Could not delete %s: %s", path.name, _log.explain(e))
                    return False
                time.sleep(0.2)
    return True


def connect(account: str) -> sqlite3.Connection:
    path = _path(account)
    ready = path in _migrated and path.exists()
    if not ready:
        MAIL_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    # WAL: readers (the window) are not blocked by the synchronisation writing, and a commit does not wait for the
    # disk twice. NORMAL is safe with WAL (a power cut can lose the last commit, never corrupt the file).
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    except sqlite3.Error as e:
        log.warning("Could not switch the database to WAL: %s", _log.explain(e))
    if not ready:
        with _migrate_lock:
            _migrate(conn)
            _migrated.add(path)
    return conn


def _migrate(conn: sqlite3.Connection):
    old_bodies = [r[1] for r in conn.execute("PRAGMA table_info(bodies)")]
    old_folders = [r[1] for r in conn.execute("PRAGMA table_info(folders)")]
    if (old_bodies and "to_addrs" not in old_bodies) or (old_folders and "role" not in old_folders):
        conn.executescript("DROP TABLE IF EXISTS bodies; DROP TABLE IF EXISTS messages; DROP TABLE IF EXISTS folders;")
    if old_bodies and "preview" not in old_bodies:
        with conn:
            conn.execute("ALTER TABLE bodies ADD COLUMN preview TEXT NOT NULL DEFAULT ''")
            conn.executemany(
                "UPDATE bodies SET preview = ? WHERE folder = ? AND uid = ?",
                [(make_preview(r["html"], r["text"]), r["folder"], r["uid"])
                 for r in conn.execute("SELECT folder, uid, html, text FROM bodies").fetchall()])
    if any(r[1] == "uid" for r in conn.execute("PRAGMA table_info(messages)")) and not any(
            r[1] == "flagged" for r in conn.execute("PRAGMA table_info(messages)")):
        with conn:
            conn.execute("ALTER TABLE messages ADD COLUMN flagged INTEGER NOT NULL DEFAULT 0")
    conn.executescript(_SCHEMA)
    if "auth" not in {r[1] for r in conn.execute("PRAGMA table_info(messages)")}:
        # 1: the sender's domain was verified by our mail server, 0: it was checked and not verified, -1: unknown
        with conn:
            conn.execute("ALTER TABLE messages ADD COLUMN auth INTEGER NOT NULL DEFAULT -1")
    if fts_available():
        conn.executescript(_SEARCH_SCHEMA)
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version < 2:
        # Cached bodies are fetched again once when the way they were stored has changed: attachments were
        # numbered differently (signed mails, nameless parts) and pictures embedded in the mail were cut at 600 KB.
        with conn:
            conn.execute("DELETE FROM bodies WHERE attachments != '[]' OR html LIKE '%cid:%'")
        conn.execute("PRAGMA user_version = 2")
    if "unsub" not in {r[1] for r in conn.execute("PRAGMA table_info(bodies)")}:
        with conn:
            conn.execute("ALTER TABLE bodies ADD COLUMN unsub TEXT NOT NULL DEFAULT ''")
            conn.execute("ALTER TABLE bodies ADD COLUMN unsub_post INTEGER NOT NULL DEFAULT 0")
            conn.execute("UPDATE bodies SET unsub_post = -1 WHERE EXISTS (SELECT 1 FROM messages m WHERE "
                         "m.folder = bodies.folder AND m.uid = bodies.uid AND m.category = 'newsletters')")
    if "bcc_addrs" not in {r[1] for r in conn.execute("PRAGMA table_info(bodies)")}:
        with conn:
            conn.execute("ALTER TABLE bodies ADD COLUMN bcc_addrs TEXT NOT NULL DEFAULT ''")
    folder_cols = {r[1] for r in conn.execute("PRAGMA table_info(folders)")}
    for column in ("total", "keep", "top_uid"):
        if column not in folder_cols:
            with conn:
                conn.execute(f"ALTER TABLE folders ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
    have = {r[1] for r in conn.execute("PRAGMA table_info(contact_edits)")}
    for column, kind in (("phone", "TEXT NOT NULL DEFAULT ''"), ("company", "TEXT NOT NULL DEFAULT ''"),
                         ("note", "TEXT NOT NULL DEFAULT ''"), ("photo", "BLOB"),
                         ("trusted", "INTEGER NOT NULL DEFAULT 0")):
        if column not in have:
            with conn:
                conn.execute(f"ALTER TABLE contact_edits ADD COLUMN {column} {kind}")


def folder_state(conn, folder: str):
    row = conn.execute("SELECT uidvalidity FROM folders WHERE name = ?", (folder,)).fetchone()
    top = conn.execute("SELECT MAX(uid) FROM messages WHERE folder = ?", (folder,)).fetchone()[0]
    seen = conn.execute("SELECT top_uid FROM folders WHERE name = ?", (folder,)).fetchone()
    # the highest UID ever stored, not only the highest one still stored: deleting or moving the newest
    # messages must not make the next synchronisation download them again while the server still lists them
    return (row[0] if row else None), max(top or 0, seen[0] if seen else 0)


def reset_folder(conn, folder: str, uidvalidity: int):
    _forget_images(conn, folder)
    with conn:
        conn.execute("DELETE FROM messages WHERE folder = ?", (folder,))
        conn.execute("DELETE FROM bodies WHERE folder = ?", (folder,))
        conn.execute(
            "INSERT INTO folders (name, uidvalidity) VALUES (?, ?) "
            "ON CONFLICT(name) DO UPDATE SET uidvalidity = excluded.uidvalidity, top_uid = 0",
            (folder, uidvalidity),
        )


def upsert(conn, folder: str, rows: list):
    with conn:
        conn.executemany(
            "INSERT OR REPLACE INTO messages (folder, uid, subject, sender, address, date_ts, unread, category, flagged, auth) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(folder, r["uid"], r["subject"], r["sender"], r["address"], r["date_ts"], r["unread"], r["category"],
              r["flagged"], r.get("auth", -1)) for r in rows],
        )


def update_flags(conn, folder: str, flags_by_uid: dict) -> list:
    """Stores the flags the server reported. Returns the UIDs that were read here but are unread on the server."""
    if not flags_by_uid:
        return []
    was_read = {r[0] for r in conn.execute(
        "SELECT uid FROM messages WHERE folder = ? AND unread = 0 AND uid BETWEEN ? AND ?",
        (folder, min(flags_by_uid), max(flags_by_uid)))}
    with conn:
        conn.executemany(
            "UPDATE messages SET unread = ?, flagged = ? WHERE folder = ? AND uid = ?",
            [(int(unread), int(flagged), folder, uid) for uid, (unread, flagged) in flags_by_uid.items()],
        )
    return sorted(uid for uid, (unread, _flagged) in flags_by_uid.items() if unread and uid in was_read)


def set_flagged_many(conn, folder: str, uids: list, flagged: bool):
    with conn:
        conn.executemany("UPDATE messages SET flagged = ? WHERE folder = ? AND uid = ?",
                         [(int(flagged), folder, uid) for uid in uids])


def uids(conn, folder: str) -> list:
    return [r[0] for r in conn.execute("SELECT uid FROM messages WHERE folder = ? ORDER BY uid", (folder,))]


_SEARCH_OPERATOR = re.compile(r"(is|has|from|after|before):(\S+)", re.I)


class SearchQuery:
    """What was typed in the search box: words to look for, plus the operators
    is:unread  is:read  is:flagged  has:attachment  from:name@host (exactly that address) or from:text
    after:YYYY-MM-DD  before:YYYY-MM-DD. An operator that is not understood stays an ordinary word."""
    __slots__ = ("words", "sender", "unread", "flagged", "attachment", "after", "before")

    def __init__(self):
        self.words, self.sender = "", ""
        self.unread, self.flagged, self.attachment, self.after, self.before = None, False, False, None, None


def _day_start(value: str):
    try:
        return int(time.mktime(time.strptime(value, "%Y-%m-%d")))
    except (ValueError, OverflowError):
        return None


def parse_search(text: str) -> SearchQuery:
    query, words = SearchQuery(), []
    for token in (text or "").split():
        found = _SEARCH_OPERATOR.fullmatch(token)
        if found:
            name, value = found[1].lower(), found[2].lower()
            if name == "is" and value in ("unread", "read", "flagged", "starred"):
                if value in ("unread", "read"):
                    query.unread = value == "unread"
                else:
                    query.flagged = True
                continue
            if name == "has" and value in ("attachment", "attachments"):
                query.attachment = True
                continue
            if name == "from" and not query.sender:
                query.sender = value
                continue
            if name in ("after", "before") and _day_start(value) is not None:
                setattr(query, name, _day_start(value))
                continue
        words.append(token)
    query.words = " ".join(words)
    return query


def sender_filter(search: str) -> str:
    """'from:name@host' limits the search to mails sent from exactly that address; returns the address or ''."""
    sender = parse_search(search).sender
    return sender if "@" in sender else ""


def _row_value(row, key: str, default):
    try:
        return row[key]
    except (KeyError, IndexError):
        return default


def _addressed_to(rcpt: str, address: str) -> bool:
    return bool(rcpt) and any(a.strip().lower() == address for _n, a in _recipients(rcpt))


def _is_sent_folder(conn, folder: str) -> bool:
    row = conn.execute("SELECT role FROM folders WHERE name = ?", (folder,)).fetchone()
    return bool(row) and row[0] == "sent"


def sent_to(conn, address: str, limit: int = 5) -> tuple:
    """(count, [(date_ts, subject), ...] newest first) of the mail this account sent to address (To, Cc or Bcc).
    In the Sent folder the stored address is our own, so the recipient is looked up in the downloaded headers."""
    key = address.strip().lower()
    found = []
    for folder in folder_names_by_role(conn, "sent"):
        for ts, subject, to, cc, bcc in conn.execute(
                "SELECT m.date_ts, m.subject, b.to_addrs, b.cc_addrs, b.bcc_addrs FROM messages m "
                "JOIN bodies b ON b.folder = m.folder AND b.uid = m.uid WHERE m.folder = ? "
                "AND (instr(lower(b.to_addrs), ?) > 0 OR instr(lower(b.cc_addrs), ?) > 0 "
                "OR instr(lower(b.bcc_addrs), ?) > 0)", (folder, key, key, key)):
            if _addressed_to(f"{to}, {cc}, {bcc}", key):
                found.append((ts, subject))
    found.sort(reverse=True)
    return len(found), found[:limit]


def search_matches(query: SearchQuery, row) -> bool:
    """The same rules as messages(), for a row that is already loaded (the list narrows while the person types)."""
    address = (row["address"] or "").lower()
    if query.sender:
        if "@" in query.sender:
            if address != query.sender and not _addressed_to(_row_value(row, "rcpt", ""), query.sender):
                return False
        elif fold(query.sender) not in fold(address) and fold(query.sender) not in fold(row["sender"]):
            return False
    if query.unread is not None and bool(row["unread"]) != query.unread:
        return False
    if query.flagged and not row["flagged"]:
        return False
    if query.attachment and not _row_value(row, "has_att", True):
        return False
    if query.after is not None and row["date_ts"] < query.after:
        return False
    if query.before is not None and row["date_ts"] >= query.before:
        return False
    if query.words:
        needle = fold(query.words)
        if not any(needle in fold(row[key]) for key in ("sender", "subject", "address")):
            return False
    return True


def messages(conn, folder: str, limit: int = -1, offset: int = 0, *, unread_only: bool = False, category: str = "",
             search: str = "", flagged_only: bool = False) -> list:
    where, args = f"m.folder = ? AND {_VISIBLE}", [folder]
    query = parse_search(search)
    conn.create_function("plower", 1, fold, deterministic=True)
    sent = _is_sent_folder(conn, folder)
    if sent:
        conn.create_function("addressed_to", 2, _addressed_to, deterministic=True)
    if query.sender:
        if "@" in query.sender and sent:
            where += (" AND (lower(m.address) = ? OR addressed_to("
                      "COALESCE(b.to_addrs, '') || ', ' || COALESCE(b.cc_addrs, '') || ', ' || COALESCE(b.bcc_addrs, ''), ?))")
            args += [query.sender, query.sender]
        elif "@" in query.sender:
            where += " AND lower(m.address) = ?"
            args.append(query.sender)
        else:
            where += " AND (instr(plower(m.address), ?) > 0 OR instr(plower(m.sender), ?) > 0)"
            args += [fold(query.sender)] * 2
    if query.unread is not None:
        where += " AND m.unread = ?"
        args.append(int(query.unread))
    if query.flagged:
        where += " AND m.flagged = 1"
    if query.attachment:
        where += " AND COALESCE(b.attachments, '[]') NOT IN ('', '[]')"
    if query.after is not None:
        where += " AND m.date_ts >= ?"
        args.append(query.after)
    if query.before is not None:
        where += " AND m.date_ts < ?"
        args.append(query.before)
    if query.words:
        needle = fold(query.words)
        clause = ("instr(plower(m.sender), ?) > 0 OR instr(plower(m.subject), ?) > 0"
                  " OR instr(plower(m.address), ?) > 0")
        args += [needle] * 3
        if _load_hits(conn, folder, needle):
            clause += " OR m.uid IN (SELECT uid FROM _hits)"
        where += f" AND ({clause})"
    if unread_only:
        where += " AND m.unread = 1"
    if flagged_only:
        where += " AND m.flagged = 1"
    if category:
        where += " AND m.category = ?"
        args.append(category)
    rcpt = ("COALESCE(b.to_addrs, '') || ', ' || COALESCE(b.cc_addrs, '') || ', ' || COALESCE(b.bcc_addrs, '')"
            if sent else "''")
    return conn.execute(
        f"SELECT m.*, COALESCE(b.preview, '') AS preview, {rcpt} AS rcpt, "
        "(COALESCE(b.attachments, '[]') NOT IN ('', '[]')) AS has_att FROM messages m "
        "LEFT JOIN bodies b ON b.folder = m.folder AND b.uid = m.uid "
        f"WHERE {where} ORDER BY m.date_ts DESC, m.uid DESC LIMIT ? OFFSET ?", (*args, limit, offset)
    ).fetchall()


def stored_count(conn, folder: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM messages WHERE folder = ?", (folder,)).fetchone()[0]


def lowest_uid(conn, folder: str) -> int:
    return conn.execute("SELECT MIN(uid) FROM messages WHERE folder = ?", (folder,)).fetchone()[0] or 0


def folder_total(conn, folder: str) -> int:
    row = conn.execute("SELECT total FROM folders WHERE name = ?", (folder,)).fetchone()
    return row[0] if row else 0


def set_folder_total(conn, folder: str, total: int):
    with conn:
        conn.execute("UPDATE folders SET total = ? WHERE name = ?", (total, folder))


def unread_uids(conn, folder: str, category: str = "") -> list:
    where, args = f"m.folder = ? AND m.unread = 1 AND {_VISIBLE}", [folder]
    if category:
        where += " AND m.category = ?"
        args.append(category)
    return [row[0] for row in conn.execute(f"SELECT m.uid FROM messages m WHERE {where}", args)]


def set_sender_category(conn, address: str, category: str):
    with conn:
        conn.execute("UPDATE messages SET category = ? WHERE lower(address) = ?", (category, address.strip().lower()))


def unread_counts(conn, folder: str) -> dict:
    counts = {"people": 0, "newsletters": 0, "notifications": 0}
    for cat, n in conn.execute(
            f"SELECT m.category, COUNT(*) FROM messages m WHERE m.folder = ? AND m.unread = 1 AND {_VISIBLE} "
            "GROUP BY m.category", (folder,)):
        counts[cat] = n
    return counts


def clear(conn):
    images = _images_folder(conn)
    if images is not None:
        image_store.clear(images)
    with conn:
        conn.execute("DELETE FROM messages")
        conn.execute("DELETE FROM bodies")
        conn.execute("DELETE FROM folders")
    conn.execute("VACUUM")


# "Name" <a@b>, Name <a@b>, <a@b>, a@b: what getaddresses() finds, several times faster (it is the slow part of
# reading the contacts of a big mailbox). Headers with comments or groups still go through getaddresses().
_RECIPIENT = re.compile(r'\s*(?:"((?:[^"\\]|\\.)*)"|([^<>",;]*?))\s*<([^<>\s]*)>|([^\s<>",;]+@[^\s<>",;]+)')
_HARD_HEADER = re.compile(r"[(\\:]")


@lru_cache(maxsize=8192)
def _recipients(header: str) -> tuple:
    if not header:
        return ()
    if len(header) > 4000 or _HARD_HEADER.search(header):      # the fast regex is quadratic on a long header
        return tuple(getaddresses([header]))
    found = []
    for quoted, plain, bracketed, bare in _RECIPIENT.findall(header):
        if bare:
            found.append(("", bare))
        else:
            name = re.sub(r"\\(.)", r"\1", quoted) if quoted else plain
            found.append((name.strip(), bracketed.strip()))
    return tuple(found)


_contacts_cache: dict = {}      # own address -> (signature, result)


def contacts(conn, own: str) -> list:
    """Everybody this account has written to or received mail from. Reading every stored To/Cc header is slow on
    a big mailbox, so the result is kept until the stored mail or the contact edits change."""
    edits = conn.execute("SELECT address, name, hidden FROM contact_edits").fetchall()
    signature = (
        tuple(conn.execute("SELECT COUNT(*), MAX(rowid) FROM messages").fetchone()),
        tuple(conn.execute("SELECT COUNT(*), MAX(rowid) FROM bodies").fetchone()),
        tuple(tuple(r) for r in edits),
    )
    cached = _contacts_cache.get(own)
    if cached is not None and cached[0] == signature:
        return list(cached[1])
    result = _read_contacts(conn, own, edits)
    _contacts_cache[own] = (signature, result)
    return list(result)


def _read_contacts(conn, own: str, edits) -> list:
    found = {}

    def add(name: str, address: str, weight: int):
        key = address.strip().lower()
        if not key or "@" not in key or key == own.lower():
            return
        entry = found.setdefault(key, [address.strip(), "", 0])
        entry[2] += weight
        if name and name.lower() != key and not entry[1]:
            entry[1] = name

    for address, sender, count in conn.execute(
            "SELECT address, MAX(sender), COUNT(*) FROM messages WHERE category = 'people' AND address != '' "
            "GROUP BY lower(address)"):
        add(sender or "", address, count)
    for to_addrs, cc_addrs in conn.execute("SELECT to_addrs, cc_addrs FROM bodies WHERE to_addrs != '' OR cc_addrs != ''"):
        for header in (to_addrs, cc_addrs):
            for name, address in _recipients(header):
                add(name, address, 1)
    for key, name, hidden in edits:
        if hidden:
            found.pop(key, None)
            continue
        add(name, key, 0)
        if name and key in found:
            found[key][1] = name
    ranked = sorted(found.values(), key=lambda e: (-e[2], (e[1] or e[0]).lower()))
    return [(name, address) for address, name, _n in ranked]


_CONTACT_FIELDS = ("name", "phone", "company", "note", "photo", "trusted")


def contact_set(conn, address: str, **fields):
    key = address.strip().lower()
    values = {k: (v.strip() if isinstance(v, str) else v) for k, v in fields.items() if k in _CONTACT_FIELDS and v is not None}
    with conn:
        conn.execute("INSERT OR IGNORE INTO contact_edits (address) VALUES (?)", (key,))
        assignments = "".join(f", {k} = ?" for k in values)
        conn.execute(f"UPDATE contact_edits SET hidden = 0{assignments} WHERE address = ?", [*values.values(), key])


def contact_set_many(conn, entries: list):
    """entries: (address, {field: value}) - all saved in one transaction (one commit instead of one per contact)."""
    with conn:
        for address, fields in entries:
            key = address.strip().lower()
            values = {k: (v.strip() if isinstance(v, str) else v) for k, v in fields.items()
                      if k in _CONTACT_FIELDS and v is not None}
            conn.execute("INSERT OR IGNORE INTO contact_edits (address) VALUES (?)", (key,))
            assignments = "".join(f", {k} = ?" for k in values)
            conn.execute(f"UPDATE contact_edits SET hidden = 0{assignments} WHERE address = ?", [*values.values(), key])


def contact_hide_many(conn, addresses: list):
    with conn:
        conn.executemany("INSERT OR REPLACE INTO contact_edits (address, hidden) VALUES (?, 1)",
                         [(a.strip().lower(),) for a in addresses])


def contact_details(conn) -> dict:
    return {r["address"]: {"phone": r["phone"], "company": r["company"], "note": r["note"], "photo": r["photo"],
                           "trusted": r["trusted"]}
            for r in conn.execute("SELECT address, phone, company, note, photo, trusted FROM contact_edits "
                                  "WHERE hidden = 0")}


def trusted_addresses(conn) -> set:
    return {r[0] for r in conn.execute("SELECT address FROM contact_edits WHERE trusted = 1 AND hidden = 0")}


def contact_photo(conn, address: str):
    row = conn.execute("SELECT photo FROM contact_edits WHERE address = ? AND hidden = 0",
                       (address.strip().lower(),)).fetchone()
    return row[0] if row is not None and row[0] else None


def contact_hide(conn, address: str):
    with conn:
        conn.execute("INSERT OR REPLACE INTO contact_edits (address, hidden) VALUES (?, 1)",
                     (address.strip().lower(),))


def message(conn, folder: str, uid: int):
    return conn.execute("SELECT * FROM messages WHERE folder = ? AND uid = ?", (folder, uid)).fetchone()


def body(conn, folder: str, uid: int):
    return conn.execute("SELECT * FROM bodies WHERE folder = ? AND uid = ?", (folder, uid)).fetchone()


def has_body_twin(conn, folder: str, uid: int) -> bool:
    """Gmail only: the same mail also sits in another folder (inbox and All Mail, sent and All Mail) and that
    copy is already downloaded. Only a cheap guess by the headers; copy_body_twin makes sure."""
    if conn.execute("SELECT 1 FROM folders WHERE name LIKE '[Gmail]/%' OR name LIKE '[Google Mail]/%' LIMIT 1"
                    ).fetchone() is None:
        return False
    return conn.execute(
        "SELECT 1 FROM messages m JOIN messages t ON t.folder != m.folder AND t.date_ts = m.date_ts "
        "AND t.address = m.address AND t.subject = m.subject "
        "JOIN bodies b ON b.folder = t.folder AND b.uid = t.uid "
        "WHERE m.folder = ? AND m.uid = ? AND b.unsub_post >= 0 LIMIT 1", (folder, uid)).fetchone() is not None


def copy_body_twin(conn, folder: str, uid: int, message_id: str) -> bool:
    if not message_id:
        return False
    b = conn.execute("SELECT * FROM bodies WHERE message_id = ? AND unsub_post >= 0 AND NOT (folder = ? AND uid = ?) "
                     "LIMIT 1", (message_id, folder, uid)).fetchone()
    if b is None:
        return False
    save_body(conn, folder, uid, b["html"], b["text"], b["attachments"], b["message_id"], b["refs"], b["reply_to"],
              b["to_addrs"], b["cc_addrs"], b["unsub"], b["unsub_post"], b["bcc_addrs"])
    return True


def save_body(conn, folder: str, uid: int, html: str, text: str, attachments: str,
              message_id: str = "", refs: str = "", reply_to: str = "", to_addrs: str = "", cc_addrs: str = "",
              unsub: str = "", unsub_post: int = 0, bcc_addrs: str = ""):
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO bodies "
            "(folder, uid, html, text, attachments, message_id, refs, reply_to, to_addrs, cc_addrs, preview, "
            "unsub, unsub_post, bcc_addrs) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (folder, uid, html, text, attachments, message_id, refs, reply_to, to_addrs, cc_addrs,
             make_preview(html, text), unsub, unsub_post, bcc_addrs),
        )
    index_messages(conn, folder, [(uid, f"{plain_text(html, text)} {_attachment_names(attachments)}")])


def uids_without_body_since(conn, folder: str, since_ts: int, limit: int, skip=(), unread_since_ts=None) -> list:
    """Newest first: mails of the folder dated `since_ts` or later whose text is not stored yet. Unread mail counts
    as wanted from the (earlier) `unread_since_ts` on: it is what gets clicked first."""
    if unread_since_ts is None or unread_since_ts >= since_ts:
        unread_since_ts = since_ts
    rows = conn.execute(
        "SELECT m.uid FROM messages m LEFT JOIN bodies b ON b.folder = m.folder AND b.uid = m.uid "
        "WHERE m.folder = ? AND b.uid IS NULL AND (m.date_ts >= ? OR (m.unread = 1 AND m.date_ts >= ?)) "
        "ORDER BY m.date_ts DESC, m.uid DESC LIMIT ?",
        (folder, since_ts, unread_since_ts, limit + len(skip)))
    return [r[0] for r in rows if r[0] not in skip][:limit]


def folder_names_by_role(conn, role: str) -> list:
    return [r[0] for r in conn.execute("SELECT name FROM folders WHERE role = ?", (role,))]


def set_read(conn, folder: str, uid: int):
    with conn:
        conn.execute("UPDATE messages SET unread = 0 WHERE folder = ? AND uid = ?", (folder, uid))


def drop_bodies(conn):
    """Frees disk space: the stored texts of messages and the saved pictures go, the list of messages, the contacts and
    the search index stay. A text is downloaded again when its message is opened (or in the background)."""
    with conn:
        conn.execute("DELETE FROM bodies")
    images = _images_folder(conn)
    if images is not None:
        image_store.clear(images)
    conn.execute("VACUUM")      # without it the file keeps its size
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")      # the journal holds the whole rebuilt file until emptied


def disk_usage(account: str) -> int:
    base = _path(account)
    total = 0
    for path in (base, *(base.with_name(base.name + suffix) for suffix in ("-wal", "-shm"))):
        try:
            total += path.stat().st_size
        except OSError:
            pass
    return total + image_store.size(base.with_suffix(".images"))


def set_folder_list(conn, entries: list):
    names = {name for name, _role in entries}
    with conn:
        for name, role in entries:
            conn.execute(
                "INSERT INTO folders (name, role) VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET role = excluded.role",
                (name, role),
            )
        for (name,) in conn.execute("SELECT name FROM folders").fetchall():
            if name not in names:
                _forget_images(conn, name)
                conn.execute("DELETE FROM folders WHERE name = ?", (name,))
                conn.execute("DELETE FROM messages WHERE folder = ?", (name,))
                conn.execute("DELETE FROM bodies WHERE folder = ?", (name,))


def list_folders(conn) -> list:
    return conn.execute("SELECT name, role, total FROM folders").fetchall()


def folder_by_role(conn, role: str):
    row = conn.execute("SELECT name FROM folders WHERE role = ? LIMIT 1", (role,)).fetchone()
    return row[0] if row else None


def unread_by_folder(conn) -> dict:
    return {name: n for name, n in conn.execute(
        f"SELECT m.folder, COUNT(*) FROM messages m WHERE m.unread = 1 AND {_VISIBLE} GROUP BY m.folder")}


def delete_message(conn, folder: str, uid: int):
    _forget_images(conn, folder, [uid])
    with conn:
        conn.execute("DELETE FROM messages WHERE folder = ? AND uid = ?", (folder, uid))
        conn.execute("DELETE FROM bodies WHERE folder = ? AND uid = ?", (folder, uid))


def set_unread(conn, folder: str, uid: int, unread: bool):
    with conn:
        conn.execute("UPDATE messages SET unread = ? WHERE folder = ? AND uid = ?", (int(unread), folder, uid))


def delete_messages(conn, folder: str, uids: list):
    _forget_images(conn, folder, uids)
    with conn:
        if uids:
            conn.execute("UPDATE folders SET top_uid = MAX(top_uid, ?) WHERE name = ?", (max(uids), folder))
        conn.executemany("DELETE FROM messages WHERE folder = ? AND uid = ?", [(folder, u) for u in uids])
        conn.executemany("DELETE FROM bodies WHERE folder = ? AND uid = ?", [(folder, u) for u in uids])
        conn.executemany("DELETE FROM pending WHERE folder = ? AND uid = ?", [(folder, u) for u in uids])


def set_unread_many(conn, folder: str, uids: list, unread: bool):
    with conn:
        conn.executemany("UPDATE messages SET unread = ? WHERE folder = ? AND uid = ?",
                         [(int(unread), folder, u) for u in uids])


def messages_by_uids(conn, folder: str, uids: list) -> list:
    rows = []
    for i in range(0, len(uids), 400):
        chunk = uids[i:i + 400]
        marks = ",".join("?" * len(chunk))
        rows += conn.execute(f"SELECT * FROM messages WHERE folder = ? AND uid IN ({marks})", [folder, *chunk]).fetchall()
    return rows


def snooze(conn, folder: str, uids: list, until_ts: int):
    with conn:
        conn.executemany("INSERT OR REPLACE INTO snoozed (folder, uid, until_ts) VALUES (?, ?, ?)",
                         [(folder, u, until_ts) for u in uids])


def due_snoozed(conn, now_ts: int) -> list:
    return conn.execute("SELECT folder, uid FROM snoozed WHERE until_ts <= ?", (now_ts,)).fetchall()


def hide(conn, folder: str, uids: list):
    with conn:
        conn.executemany("INSERT OR IGNORE INTO pending (folder, uid) VALUES (?, ?)", [(folder, u) for u in uids])


def unhide(conn, folder: str, uids: list):
    with conn:
        conn.executemany("DELETE FROM pending WHERE folder = ? AND uid = ?", [(folder, u) for u in uids])


def clear_hidden(conn):
    with conn:
        conn.execute("DELETE FROM pending")


def unsnooze(conn, folder: str, uids: list):
    with conn:
        conn.executemany("DELETE FROM snoozed WHERE folder = ? AND uid = ?", [(folder, u) for u in uids])
