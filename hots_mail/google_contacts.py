"""Sender photos taken from the user's own Google Contacts (People API).

Needs the contacts scopes granted when the Google account was signed in (see oauth.py).
Photos are cached on disk next to the other sender pictures; the list is refreshed every few hours.
Nothing is sent to third parties: only Google (the user's own account) is asked.
"""
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from . import accounts, oauth, remote_images
from . import log as _log
from .bg_tasks import is_shutting_down, register_qthread
from .constants import SETTINGS_PATH

log = _log.get("gcontacts")

_DIR = SETTINGS_PATH.parent / "icons_v2"
_API = "https://people.googleapis.com/v1/"
_LISTS = (  # (path, field with the people, field mask parameter)
    ("people/me/connections", "connections", "personFields"),
    ("otherContacts", "otherContacts", "readMask"),
)
_EVERY = 12 * 3600          # per account
_RECHECK_MS = 6 * 3600 * 1000
_SIZE = re.compile(r"=s\d+(-c)?$")

_worker = None
_timer = None


def _key(text: str) -> str:
    return hashlib.sha1(text.strip().lower().encode("utf-8")).hexdigest()[:20]


def photo_path(address: str):
    return _DIR / f"c_{_key(address)}.png"


def _index_path(account: str):
    return _DIR / f"contacts_{_key(account)}.json"


def _read_index(account: str) -> dict:
    try:
        return json.loads(_index_path(account).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ts": 0, "photos": {}}


def _api_get(token: str, path: str, params: dict) -> dict:
    url = _API + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _photos_of(token: str):
    """({address: photo url} of every Google contact and 'other contact' with a real picture, complete).
    One list failing (e.g. the 'other contacts' permission was not granted) does not lose the other;
    complete is False then, so nothing is treated as removed."""
    found = {}
    errors = []
    for path, field, mask in _LISTS:
        page = ""
        while not is_shutting_down():
            params = {mask: "emailAddresses,photos", "pageSize": 1000}
            if page:
                params["pageToken"] = page
            try:
                data = _api_get(token, path, params)
            except urllib.error.HTTPError as e:
                log.warning("Google Contacts list %s failed: HTTP %s", path, e.code)
                errors.append(e)
                break
            for person in data.get(field, []):
                photos = [p for p in person.get("photos", []) if p.get("url") and not p.get("default")]
                if not photos:
                    continue
                url = photos[0]["url"]
                for mail in person.get("emailAddresses", []):
                    address = (mail.get("value") or "").strip().lower()
                    if "@" in address:
                        found.setdefault(address, url)
            page = data.get("nextPageToken", "")
            if not page:
                break
    if len(errors) == len(_LISTS):
        raise errors[0]
    return found, not errors


def _save_photo(address: str, url: str) -> bool:
    url = _SIZE.sub("=s256", url)
    try:
        img = remote_images.to_image(remote_images.download(url, 2_000_000) or b"", 256)
        if img is None:
            return False
        img.save(str(photo_path(address)), "PNG")
        return True
    except Exception as e:
        log.warning("Could not download a contact photo: %s", _log.explain(e))
        return False


def _sync_account(acc) -> bool:
    secret = accounts.get_password(acc.email)
    if not secret:
        return False
    try:
        token = oauth.access_token(acc, secret)
        photos, complete = _photos_of(token)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            log.warning("Google Contacts are not available for %s (HTTP %s): sign the account in again "
                        "and allow access to contacts; People API must be enabled in the Google project",
                        _log.mask(acc.email), e.code)
        else:
            log.warning("Google Contacts request failed: HTTP %s", e.code)
        return False
    except (oauth.OAuthError, urllib.error.URLError, OSError, ValueError) as e:
        log.warning("Google Contacts request failed: %s", _log.explain(e))
        return False

    _DIR.mkdir(parents=True, exist_ok=True)
    old = _read_index(acc.email).get("photos", {})
    kept = {}
    changed = False
    for address, url in photos.items():
        if is_shutting_down():
            return changed
        if old.get(address) == url and photo_path(address).exists():
            kept[address] = url
        elif _save_photo(address, url):
            kept[address] = url
            changed = True
    for address in (set(old) - set(photos)) if complete else ():   # the picture was removed in Google Contacts
        try:
            photo_path(address).unlink(missing_ok=True)
            changed = True
        except OSError:
            pass
    _index_path(acc.email).write_text(json.dumps({"ts": time.time(), "photos": kept}), encoding="utf-8")
    log.info("Google Contacts: %d photos for %s", len(kept), _log.mask(acc.email))
    return changed


def _first(items: list, field: str) -> str:
    return next((str(i.get(field) or "").strip() for i in items if str(i.get(field) or "").strip()), "")


def _details_of(token: str) -> dict:
    """{address: {name, phone, company}} of the user's own Google contacts that have at least one of them."""
    found = {}
    page = ""
    while not is_shutting_down():
        params = {"personFields": "names,emailAddresses,phoneNumbers,organizations", "pageSize": 1000}
        if page:
            params["pageToken"] = page
        data = _api_get(token, "people/me/connections", params)
        for person in data.get("connections", []):
            details = {"name": _first(person.get("names", []), "displayName"),
                       "phone": _first(person.get("phoneNumbers", []), "value"),
                       "company": _first(person.get("organizations", []), "name")}
            if not any(details.values()):
                continue
            for mail in person.get("emailAddresses", []):
                address = (mail.get("value") or "").strip().lower()
                if "@" in address:
                    found.setdefault(address, details)
        page = data.get("nextPageToken", "")
        if not page:
            break
    return found


class DetailsWorker(QThread):
    done = Signal(dict, bool)       # {address: details}, True when no Google account could be read

    def __init__(self, emails: list):
        super().__init__()
        self._emails = emails

    def run(self):
        found, read = {}, 0
        for email in self._emails:
            acc = accounts.get_account(email)
            secret = accounts.get_password(email)
            if acc is None or not secret or is_shutting_down():
                continue
            try:
                for address, details in _details_of(oauth.access_token(acc, secret)).items():
                    found.setdefault(address, details)
                read += 1
            except urllib.error.HTTPError as e:
                log.warning("Google Contacts details failed for %s: HTTP %s", _log.mask(email), e.code)
            except (oauth.OAuthError, urllib.error.URLError, OSError, ValueError) as e:
                log.warning("Google Contacts details failed: %s", _log.explain(e))
        self.done.emit(found, read == 0)


def forget_account(email: str):
    """Removes the cached Google photos of an account that was removed (photos another account also has stay)."""
    own = _read_index(email).get("photos", {})
    others = set()
    for acc in accounts.load_accounts():
        if acc.email.lower() != email.lower():
            others |= set(_read_index(acc.email).get("photos", {}))
    try:
        for address in set(own) - others:
            photo_path(address).unlink(missing_ok=True)
        _index_path(email).unlink(missing_ok=True)
    except OSError:
        log.exception("Could not delete the cached contact photos")
    hub.updated.emit()


class _Hub(QObject):
    updated = Signal()

    @Slot(bool)
    def on_done(self, changed: bool):
        if changed:
            self.updated.emit()

    @Slot()
    def on_finished(self):
        global _worker
        _worker = None


hub = _Hub()


class _Worker(QThread):
    done = Signal(bool)

    def __init__(self, emails: list):
        super().__init__()
        self._emails = emails

    def run(self):
        changed = False
        for email in self._emails:
            acc = accounts.get_account(email)
            if acc is None or is_shutting_down():
                continue
            try:
                changed |= _sync_account(acc)
            except Exception:
                log.exception("Google Contacts sync failed")
        self.done.emit(changed)


def start(force: bool = False):
    """Refreshes the photos of all Google accounts that are due (call from the GUI thread)."""
    global _worker, _timer
    if _timer is None:
        _timer = QTimer()
        _timer.setInterval(_RECHECK_MS)
        _timer.timeout.connect(start)
        _timer.start()
    if _worker is not None or is_shutting_down():
        return
    due = [a.email for a in accounts.load_accounts()
           if a.auth == "google" and (force or time.time() - _read_index(a.email).get("ts", 0) > _EVERY)]
    if not due:
        return
    w = _Worker(due)
    w.done.connect(hub.on_done)
    w.finished.connect(hub.on_finished)
    register_qthread(w)
    _worker = w
    w.start()
