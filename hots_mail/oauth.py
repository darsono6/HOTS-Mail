import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

from . import log as _log
from .constants import load_settings

log = _log.get("oauth")

DEFAULT_CLIENTS = {
    "google": {"client_id": "", "client_secret": ""},
    "microsoft": {"client_id": "56e03141-390f-486d-b9a1-9b6932982dda", "client_secret": ""},
}

PROVIDERS = {
    "google": {
        "label": "Google",
        "auth_url": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_url": "https://oauth2.googleapis.com/token",
        "scope": ("https://mail.google.com/ openid email profile "
                  "https://www.googleapis.com/auth/contacts.readonly "
                  "https://www.googleapis.com/auth/contacts.other.readonly"),
        "refresh_scope": "",
        "extra": {"access_type": "offline", "prompt": "consent"},
        "redirect_host": "127.0.0.1",
        "imap": ("imap.gmail.com", 993),
        "smtp": ("smtp.gmail.com", 587),
    },
    "microsoft": {
        "label": "Microsoft",
        "auth_url": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
        "token_url": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
        "scope": ("offline_access openid email profile https://outlook.office.com/IMAP.AccessAsUser.All "
                  "https://outlook.office.com/SMTP.Send"),
        "refresh_scope": ("offline_access https://outlook.office.com/IMAP.AccessAsUser.All "
                          "https://outlook.office.com/SMTP.Send"),
        "extra": {"prompt": "select_account"},
        "redirect_host": "localhost",
        "imap": ("outlook.office365.com", 993),
        "smtp": ("smtp.office365.com", 587),
    },
}

_CONSUMER_DOMAINS = ("outlook.", "hotmail.", "live.", "msn.")
_cache: dict = {}
_cache_lock = threading.Lock()


class OAuthError(Exception):
    pass


def servers_for(provider: str, email: str) -> tuple:
    p = PROVIDERS[provider]
    smtp_host = p["smtp"][0]
    domain = email.rpartition("@")[2].lower()
    if provider == "microsoft" and domain.startswith(_CONSUMER_DOMAINS):
        smtp_host = "smtp-mail.outlook.com"
    return p["imap"][0], p["imap"][1], smtp_host, p["smtp"][1]


def client_config(provider: str) -> tuple:
    override = (load_settings().get("oauth") or {}).get(provider) or {}
    base = DEFAULT_CLIENTS.get(provider, {})
    return (override.get("client_id") or base.get("client_id", ""),
            override.get("client_secret") or base.get("client_secret", ""))


def xoauth2(email: str, token: str) -> str:
    return f"user={email}\x01auth=Bearer {token}\x01\x01"


def _post(url: str, data: dict) -> dict:
    request = urllib.request.Request(
        url, data=urllib.parse.urlencode(data).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8"))
            detail = f"{body.get('error', e.code)}: {body.get('error_description', '')}".strip(": ")
        except Exception:
            detail = f"HTTP {e.code}"
        raise OAuthError(detail) from None
    except (urllib.error.URLError, OSError) as e:
        raise OAuthError(f"Network error: {getattr(e, 'reason', e)}") from None


def _jwt_claims(token: str) -> dict:
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except Exception:
        return {}


def _pkce() -> tuple:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


class _Callback(BaseHTTPRequestHandler):
    timeout = 5

    def do_GET(self):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        state = (query.get("state") or [""])[0]
        if not secrets.compare_digest(state.encode(), self.server.state.encode()):
            self.send_response(400)
            self.end_headers()
            return
        if "code" in query or "error" in query:
            self.server.result = {k: v[0] for k, v in query.items()}
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write("<html><body style='font-family:sans-serif'><h3>HOTS Mail</h3>"
                         "<p>You can close this tab and return to the program.</p></body></html>".encode())

    def log_message(self, *_args):
        pass


def authorize(provider: str, login_hint: str = "", timeout: int = 180, cancel=None, open_browser=None) -> dict:
    p = PROVIDERS[provider]
    client_id, client_secret = client_config(provider)
    if not client_id:
        raise OAuthError("no_client")

    state = secrets.token_urlsafe(24)
    server = HTTPServer(("127.0.0.1", 0), _Callback)
    server.result = None
    server.state = state
    server.timeout = 1
    redirect_uri = f"http://{p['redirect_host']}:{server.server_address[1]}/"
    verifier, challenge = _pkce()
    params = {
        "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "scope": p["scope"],
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256", **p["extra"],
    }
    if login_hint:
        params["login_hint"] = login_hint
    url = p["auth_url"] + "?" + urllib.parse.urlencode(params)

    log.info("Starting %s sign-in (redirect %s)", provider, redirect_uri)
    try:
        (open_browser or webbrowser.open)(url)
        deadline = time.time() + timeout
        while server.result is None and time.time() < deadline:
            if cancel is not None and cancel.is_set():
                raise OAuthError("cancelled")
            server.handle_request()
    finally:
        server.server_close()

    result = server.result
    if result is None:
        raise OAuthError("timeout")
    if "error" in result:
        raise OAuthError(f"{result['error']}: {result.get('error_description', '')}".strip(": "))

    data = {"grant_type": "authorization_code", "code": result["code"], "redirect_uri": redirect_uri,
            "client_id": client_id, "code_verifier": verifier}
    if client_secret:
        data["client_secret"] = client_secret
    tokens = _post(p["token_url"], data)
    if not tokens.get("refresh_token"):
        raise OAuthError("no refresh token was returned")
    claims = _jwt_claims(tokens.get("id_token", ""))
    email = claims.get("email") or claims.get("preferred_username") or login_hint
    expires_at = time.time() + int(tokens.get("expires_in", 3600))
    if tokens.get("access_token") and email:
        with _cache_lock:
            _cache[email.lower()] = (tokens["access_token"], expires_at)
    log.info("%s sign-in completed", provider)
    picture = claims.get("picture", "") if provider == "google" else ""
    return {"email": email, "refresh_token": tokens["refresh_token"], "access_token": tokens.get("access_token", ""),
            "expires_at": expires_at, "picture": picture if isinstance(picture, str) else ""}


def forget_token(email: str):
    with _cache_lock:
        _cache.pop(email.lower(), None)


_refresh_locks: dict = {}


def _cached_token(key: str) -> str:
    with _cache_lock:
        cached = _cache.get(key)
        return cached[0] if cached and cached[1] > time.time() + 60 else ""


def access_token(acc, refresh_token: str) -> str:
    key = acc.email.lower()
    token = _cached_token(key)
    if token:
        return token
    with _cache_lock:
        lock = _refresh_locks.setdefault(key, threading.Lock())
    with lock:      # the synchronisation, the IDLE watcher and the reader may all ask at once: one refresh is enough
        token = _cached_token(key)
        if token:
            return token
        return _refresh_token(acc, refresh_token, key)


def _refresh_token(acc, refresh_token: str, key: str) -> str:
    from . import accounts
    refresh_token = accounts.get_password(acc.email) or refresh_token
    p = PROVIDERS[acc.auth]
    client_id, client_secret = client_config(acc.auth)
    if not client_id:
        raise OAuthError("no_client")
    data = {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id}
    if client_secret:
        data["client_secret"] = client_secret
    if p["refresh_scope"]:
        data["scope"] = p["refresh_scope"]
    log.info("Refreshing the %s access token for %s", acc.auth, _log.mask(acc.email))
    try:
        tokens = _post(p["token_url"], data)
    except OAuthError as e:
        log.warning("Token refresh failed for %s (%s): %s", _log.mask(acc.email), acc.auth, e)
        raise
    token = tokens.get("access_token", "")
    if not token:
        raise OAuthError("no access token was returned")
    with _cache_lock:
        _cache[key] = (token, time.time() + int(tokens.get("expires_in", 3600)))
    rotated = tokens.get("refresh_token")
    if rotated and rotated != refresh_token:
        accounts.set_password(acc.email, rotated, oauth=True)
    return token
