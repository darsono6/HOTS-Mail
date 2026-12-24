from __future__ import annotations

from email import message_from_bytes
from email.parser import BytesParser
from email.policy import EmailPolicy


class _TolerantPolicy(EmailPolicy):
    def header_fetch_parse(self, name, value):
        try:
            return super().header_fetch_parse(name, value)
        except Exception:
            raw = value.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
            return " ".join(raw.split())


_POLICY = _TolerantPolicy()


def parse_message(raw: bytes):
    try:
        return message_from_bytes(raw, policy=_POLICY)
    except RecursionError:
        msg = BytesParser(policy=_POLICY).parsebytes(raw, headersonly=True)
        del msg["Content-Type"]
        return msg
