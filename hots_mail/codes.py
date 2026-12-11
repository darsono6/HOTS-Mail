import re

_KEY = re.compile(
    r"\b(?:code|codes|security|kod|kodu|kodem|codice|c[oó]digo|pin|otp|passcode|verification|verify|weryfikac\w*|"
    r"potwierdz\w*|best[aä]tigungs\w*|sicherheits\w*|jednorazow\w*|one-time|sign[- ]?in|log[- ]?in|logowani\w*|"
    r"authenticat\w*|autoryzac\w*|confirm\w*)\b", re.I)
_NUMBER = re.compile(r"(?<![\w.,@/+-])(?<!\d[ -])(\d{3}[ -]\d{3}|\d{4,8})(?![\w@/]|[.,]\d|[ -]\d)")
_BEFORE = 40
_AFTER = 60


def find_code(*texts: str) -> str:
    for text in texts:
        if not text:
            continue
        text = text[:2000]
        for key in _KEY.finditer(text):
            window = text[max(0, key.start() - _BEFORE):key.end() + _AFTER]
            for number in _NUMBER.finditer(window):
                digits = re.sub(r"\D", "", number.group(1))
                if len(digits) == 4 and digits[:2] in ("19", "20"):
                    continue
                return digits
    return ""
