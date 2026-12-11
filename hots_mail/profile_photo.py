"""The profile picture of a Google account, used as the default picture of that account in the program.

Right after a sign-in the picture address comes with the sign-in itself (the `picture` claim, which Google
only sends when the `profile` permission was granted). For an account that was signed in earlier, without
that permission, the picture is asked for with the account's access token; this only works if Google allows
it, otherwise the account has to be signed in once more.
"""
import json
import re
import urllib.error
import urllib.request

from . import accounts, oauth, remote_images
from . import log as _log

log = _log.get("profilephoto")

_USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
_PEOPLE_ME = "https://people.googleapis.com/v1/people/me?personFields=photos"
_SIZE = re.compile(r"=s\d+(-c)?$")
_MAX_BYTES = 2_000_000


def _get(token: str, url: str) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _is_default(url: str) -> bool:
    return "default-user" in url        # Google's grey silhouette for accounts without a picture


def photo_from_url(url: str):
    """Downloads a picture and returns it as image bytes (square 256 px), or None."""
    if not url or _is_default(url):
        return None
    url = _SIZE.sub("=s256-c", url)
    try:
        image = remote_images.to_image(remote_images.download(url, _MAX_BYTES) or b"", 256)
        return remote_images.encode_image(image)[0] if image is not None else None
    except Exception as e:
        log.warning("Could not download the account picture: %s", _log.explain(e))
        return None


def find_picture_url(token: str):
    """(url of the account's own picture or None, True when Google refused because the permission is missing)."""
    denied = False
    try:
        data = _get(token, _USERINFO)
        if "picture" in data:
            return (data["picture"] if not _is_default(data["picture"]) else None), False
        denied = True                    # no `picture` at all: the profile permission was not granted
    except urllib.error.HTTPError as e:
        log.warning("Google userinfo failed: HTTP %s", e.code)
        denied = e.code in (401, 403)
    try:
        for photo in _get(token, _PEOPLE_ME).get("photos", []):
            source = photo.get("metadata", {}).get("source", {}).get("type")
            if photo.get("url") and not photo.get("default") and source == "PROFILE":
                return photo["url"], False
    except urllib.error.HTTPError as e:
        log.warning("Google People (own profile) failed: HTTP %s", e.code)
    return None, denied


def fetch_for_account(acc):
    """(picture bytes or None, True when the account must be signed in again to allow it)."""
    secret = accounts.get_password(acc.email)
    if not secret:
        return None, False
    try:
        token = oauth.access_token(acc, secret)
        url, denied = find_picture_url(token)
    except (oauth.OAuthError, urllib.error.URLError, OSError, ValueError) as e:
        log.warning("Could not ask Google for the account picture: %s", _log.explain(e))
        return None, False
    if not url:
        return None, denied
    return photo_from_url(url), False
