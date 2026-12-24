from __future__ import annotations

import os
import re

_DIRECTION_MARKS = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")

_MAX_NAME = 150


def clean_name(text: str, default: str = "") -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f-\x9f]', "_", _DIRECTION_MARKS.sub("", text))
    cleaned = cleaned.strip(". ")
    if len(cleaned) > _MAX_NAME:
        stem, ext = os.path.splitext(cleaned)
        cleaned = stem[:_MAX_NAME - len(ext[:20])] + ext[:20]
    return cleaned or default


def safe_filename(name: str, default: str = "attachment") -> str:
    return clean_name(name.replace("\\", "/").rsplit("/", 1)[-1], default)


def mark_as_downloaded(path):
    try:
        with open(f"{path}:Zone.Identifier", "w", encoding="ascii") as f:
            f.write("[ZoneTransfer]\r\nZoneId=3\r\n")
    except OSError:
        pass
