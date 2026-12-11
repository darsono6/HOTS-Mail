"""Pictures of mails kept on disk, one folder per account (next to its database: <account>.images), so a mail with
many pictures opens at once, also after a restart.

One file per picture address. The oldest files of an account go when its folder grows too big, the pictures of a
mail go when the mail is deleted (forget_html), and the whole folder goes when the account's data is cleared or the
account is removed. Nothing here needs Qt: the database uses it too.
"""
import hashlib
import os
import re
import shutil
from html import unescape
from pathlib import Path

from . import log as _log
from .constants import MAIL_DIR

log = _log.get("images")

DISK_BYTES = 150_000_000    # per account: the least recently used files are deleted beyond this
_puts = {}
_legacy_checked = False
_IMG_SRC = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", re.I)


def account_dir(account: str) -> Path:
    from . import db        # the folder sits next to the account's database (db imports this module too)
    return db._path(account).with_suffix(".images")


def _drop_legacy():
    """The first version kept all pictures in one shared folder: it is only a cache, so it is simply removed."""
    global _legacy_checked
    if not _legacy_checked:
        _legacy_checked = True
        shutil.rmtree(MAIL_DIR / "img_cache", ignore_errors=True)


def _file(folder: Path, url: str) -> Path:
    return folder / hashlib.sha256(url.encode("utf-8")).hexdigest()


def get(account: str, url: str):
    """(image bytes, mime) saved earlier for this account, or None. No account (a mail file opened from disk): None."""
    if not account:
        return None
    path = _file(account_dir(account), url)
    try:
        mime, _sep, data = path.read_bytes().partition(b"\n")
        if not data or not mime.startswith(b"image/"):
            return None
        os.utime(path, None)        # the least recently used files are the ones deleted first
        return data, mime
    except OSError:
        return None


def put(account: str, url: str, got: tuple):
    if not account:
        return
    _drop_legacy()
    folder = account_dir(account)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = _file(folder, url)
        temp = path.with_suffix(".tmp")
        temp.write_bytes(got[1] + b"\n" + got[0])
        os.replace(temp, path)      # a file is either complete or not there
        _puts[folder] = _puts.get(folder, 0) + 1
        if _puts[folder] % 40 == 1:
            prune(folder)
    except OSError as e:
        log.info("Picture not saved on disk: %s", e)


def prune(folder: Path):
    try:
        files = [(f.stat().st_mtime, f.stat().st_size, f) for f in folder.iterdir() if f.is_file()]
    except OSError:
        return
    total = sum(size for _t, size, _f in files)
    for _t, size, f in sorted(files, key=lambda x: x[0]):
        if total <= DISK_BYTES:
            break
        try:
            f.unlink()
            total -= size
        except OSError:
            pass


def size(folder: Path) -> int:
    try:
        return sum(f.stat().st_size for f in folder.iterdir() if f.is_file())
    except OSError:
        return 0


def clear(folder: Path):
    shutil.rmtree(folder, ignore_errors=True)


def forget_html(folder: Path, pages: list):
    """Deletes the saved pictures of mails whose HTML is given (the mails are being deleted). A picture that
    other mails use too is simply downloaded again when one of them is opened."""
    if not folder.exists():
        return
    for page in pages:
        for match in _IMG_SRC.finditer(page or ""):
            src = unescape(next(g for g in match.groups() if g is not None)).strip()
            if src.lower().startswith("//"):
                src = "https:" + src
            if src.lower().startswith(("http://", "https://")):
                try:
                    _file(folder, src).unlink(missing_ok=True)
                except OSError:
                    pass
