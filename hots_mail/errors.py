import re

from .i18n import T

_RULES = (
    ("err_gone", re.compile(r"Message not found on the server")),
    ("err_blocked", re.compile(r"\b10013\b")),
    ("err_reauth", re.compile(r"invalid_grant")),
    ("err_content", re.compile(r"potential\s+security\s+issue|BlockedMessage|\b552\b[\s-]+5\.7\.0", re.I)),
    ("err_size", re.compile(r"\b552\b|\b5\.3\.4\b|message size|too large|size limit|exceeds.*size", re.I)),
    ("err_login", re.compile(r"AUTHENTICATIONFAILED|Invalid credentials|LOGIN failed|authentication failed|\b535\b", re.I)),
    ("err_cert", re.compile(r"CERTIFICATE_VERIFY_FAILED|SSLCertVerificationError")),
    ("err_dns", re.compile(r"getaddrinfo|\b1100[14]\b|Name or service not known|nodename nor servname")),
    ("err_timeout", re.compile(r"timed out|TimeoutError|\b10060\b")),
    ("err_refused", re.compile(r"\b100(?:54|61)\b|refused|reset by peer|closed the connection|connection aborted|EOF occurred|^abort", re.I)),
    ("err_denied", re.compile(r"PermissionError|Permission denied")),
)

_NONE = re.compile(r"\s*\bNone\b")


def friendly(raw: str, short: bool = False, sep: str = "\n", details: bool = False) -> str:
    for key, pattern in _RULES:
        if pattern.search(raw):
            head, _, advice = T(key).partition("\n")
            if short:
                return head
            text = f"{head}{sep}{advice}"
            if details:
                text += ("\n\n" if sep == "\n" else " ") + f"({_NONE.sub('', raw)[:200]})"
            return text
    return raw
