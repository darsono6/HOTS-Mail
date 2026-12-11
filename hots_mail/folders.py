import base64
import re

from .i18n import T

INBOX = "INBOX"

_FLAG_ROLES = {
    "\\sent": "sent", "\\drafts": "drafts", "\\trash": "trash",
    "\\junk": "junk", "\\archive": "archive", "\\all": "archive",
}
_NAME_ROLES = {
    "sent": "sent", "sent items": "sent", "sent mail": "sent", "sent messages": "sent", "wysłane": "sent",
    "elementy wysłane": "sent", "gesendet": "sent", "gesendete elemente": "sent", "éléments envoyés": "sent",
    "enviados": "sent",
    "drafts": "drafts", "draft": "drafts", "szkice": "drafts", "wersje robocze": "drafts", "entwürfe": "drafts",
    "brouillons": "drafts", "borradores": "drafts",
    "trash": "trash", "deleted items": "trash", "deleted": "trash", "deleted messages": "trash", "kosz": "trash",
    "elementy usunięte": "trash", "papierkorb": "trash", "gelöschte elemente": "trash", "corbeille": "trash",
    "papelera": "trash",
    "junk": "junk", "spam": "junk", "junk email": "junk", "junk e-mail": "junk", "bulk mail": "junk",
    "wiadomości-śmieci": "junk", "courrier indésirable": "junk", "correo no deseado": "junk",
    "archive": "archive", "archiwum": "archive", "archives": "archive",
}
_LIST_LINE = re.compile(r'\((?P<flags>[^)]*)\)\s+(?P<delim>"(?:[^"\\]|\\.)*"|NIL)\s+(?P<name>.+)$')
_ROLE_ORDER = ("inbox", "drafts", "sent", "archive", "junk", "trash")


def quote(name: str) -> str:
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def decode_utf7(name: str) -> str:
    def chunk(m):
        data = m.group(1)
        if not data:
            return "&"
        raw = base64.b64decode(data.replace(",", "/") + "=" * (-len(data) % 4))
        return raw.decode("utf-16-be", "replace")

    return re.sub(r"&([^-]*)-", chunk, name)


def role_for(name: str, flags: list) -> str:
    if name.upper() == INBOX:
        return "inbox"
    for flag in flags:
        role = _FLAG_ROLES.get(flag.lower())
        if role:
            return role
    return _NAME_ROLES.get(decode_utf7(name.rpartition("/")[2].rpartition(".")[2]).lower(), "")


def parse_list(lines: list) -> list:
    result = []
    for line in lines:
        if not isinstance(line, bytes):
            continue
        m = _LIST_LINE.match(line.decode("utf-8", "replace"))
        if m is None:
            continue
        flags = m.group("flags").split()
        if any(f.lower() == "\\noselect" for f in flags):
            continue
        name = m.group("name").strip()
        if name.startswith('"') and name.endswith('"'):
            name = re.sub(r"\\(.)", r"\1", name[1:-1])
        if name.upper() == INBOX:       # Outlook lists it as "Inbox"; the rest of the program uses exactly "INBOX"
            name = INBOX
        result.append((name, role_for(name, flags)))
    return result


def display_name(name: str, role: str) -> str:
    return T("folder_" + role) if role else decode_utf7(name)


def sort_key(entry: tuple):
    name, role = entry[0], entry[1]
    rank = _ROLE_ORDER.index(role) if role in _ROLE_ORDER else len(_ROLE_ORDER)
    return rank, display_name(name, role).lower()
