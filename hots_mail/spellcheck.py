"""Spell checking for the message editor.

Hunspell dictionaries (the same ones LibreOffice and Firefox use) are read by the
pure-Python `spylls` library, so nothing has to be compiled.

* The five interface languages ship in the `dictionaries` folder next to the program.
* Any other language can be downloaded from the settings; it lands in
  %APPDATA%\\HOTS Mail\\dictionaries and is picked up like a bundled one.
* Dictionaries are only held in memory while the compose window is open (plus a short
  grace period), because spylls needs 40-300 MB of RAM per language.
"""
from __future__ import annotations

import os
import re
import shutil
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from PySide6.QtCore import QLocale, QObject, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat

from .bg_tasks import is_shutting_down, start_bg_thread
from .constants import SETTINGS_PATH, load_settings, save_settings, setting_flag
from .resource_utils import resource_path

try:
    from spylls.hunspell import Dictionary as _Dictionary
except Exception as _e:                      # spylls missing: the editor simply works without spell checking
    _Dictionary = None
    print(f"spellcheck: spylls is not available: {_e!r}", flush=True)


USER_DICT_DIR = SETTINGS_PATH.parent / "dictionaries"
USER_WORDS_PATH = SETTINGS_PATH.parent / "user_dictionary.txt"

_UNLOAD_AFTER_MS = 60_000
_SWITCH_DEFAULT = sys.getswitchinterval()
_SWITCH_WHILE_LOADING = 0.0005      # the pure-Python loader would otherwise hold the GIL for 5 ms at a time and make the UI stutter
_SUGGEST_WAIT = 1.0
_SUGGEST_LIMIT = 5
_CACHE_LIMIT = 50_000

# Dictionaries are downloaded from this exact commit of the wooorm/dictionaries repository
# (a mirror of the LibreOffice dictionaries). Pinned so that a later change upstream cannot
# alter what users download; to update, change the commit and re-test.
_SOURCE_COMMIT = "8cfea406b505e4d7df52d5a19bce525df98c54ab"
_SOURCE_URL = f"https://raw.githubusercontent.com/wooorm/dictionaries/{_SOURCE_COMMIT}/dictionaries"
_FILES = (("index.dic", True), ("index.aff", True), ("license", False))
_MAX_FILE_BYTES = 40 * 1024 * 1024
_CODE_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")

# Languages offered for download, with the approximate RAM (MB) spylls needs for each while it is
# loaded. Measured with spylls 0.1.7. Left out on purpose: Greek, Mongolian, Turkmen and
# Kinyarwanda (500 MB to 2 GB), Armenian (spylls cannot read it) and Klingon.
CATALOG: dict[str, int] = {
    "bg": 76, "br": 259, "ca": 187, "ca-valencia": 188, "cs": 225, "cy": 69, "da": 202, "de": 81,
    "de-AT": 80, "de-CH": 80, "en": 54, "en-AU": 53, "en-CA": 53, "en-GB": 53, "en-ZA": 58, "eo": 39,
    "es": 66, "es-AR": 66, "es-BO": 65, "es-CL": 66, "es-CO": 70, "es-CR": 65, "es-CU": 65,
    "es-DO": 65, "es-EC": 65, "es-GT": 65, "es-HN": 65, "es-MX": 68, "es-NI": 66, "es-PA": 65,
    "es-PE": 66, "es-PH": 75, "es-PR": 65, "es-PY": 65, "es-SV": 65, "es-US": 65, "es-UY": 65,
    "es-VE": 65, "et": 287, "eu": 230, "fa": 141, "fo": 120, "fr": 93, "fur": 43, "fy": 346,
    "ga": 115, "gd": 147, "gl": 278, "he": 307, "hr": 58, "hu": 212, "hyw": 114, "ia": 55, "ie": 33,
    "is": 178, "it": 98, "ka": 125, "ko": 355, "la": 131, "lb": 144, "lt": 89, "ltg": 27, "lv": 99,
    "mk": 100, "nb": 280, "nds": 23, "ne": 50, "nl": 169, "nn": 202, "oc": 134, "pl": 283, "pt": 282,
    "pt-PT": 51, "ro": 153, "ru": 131, "sk": 224, "sl": 211, "sr": 214, "sr-Latn": 216, "sv": 145,
    "sv-FI": 144, "tr": 415, "uk": 291, "vi": 19,
}


def valid_code(code) -> bool:
    return isinstance(code, str) and bool(_CODE_RE.match(code))


def language_name(code: str) -> str:
    """Native name of a dictionary language, e.g. 'polski', 'español (México)'."""
    if code == "en":
        return "English"
    loc = QLocale(code.replace("-", "_"))
    name = loc.nativeLanguageName()
    if not name:
        return code
    name = name[:1].upper() + name[1:]
    territory = code.partition("-")[2]
    if territory and len(territory) == 2:
        place = loc.nativeTerritoryName()
        if place and place not in name:          # "Australian English", not "... (Australia)"
            name = f"{name} ({place})"
    elif territory:
        name = f"{name} ({territory})"
    return name


def installed_languages() -> dict[str, str]:
    """{code: path to the dictionary without extension} for every dictionary on disk."""
    found: dict[str, str] = {}
    for root in (Path(resource_path("dictionaries")), USER_DICT_DIR):
        try:
            entries = list(root.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.name in found or not valid_code(entry.name):
                continue
            if (entry / "index.dic").is_file() and (entry / "index.aff").is_file():
                found[entry.name] = str(entry / "index")
    return dict(sorted(found.items()))


def chosen_languages(settings: dict | None = None) -> list[str]:
    """Languages the person ticked; by default the interface language (or English)."""
    settings = load_settings() if settings is None else settings
    available = installed_languages()
    saved = settings.get("spell_langs")
    if isinstance(saved, list):
        return [c for c in saved if c in available]
    from .i18n import pick_lang
    ui = pick_lang(settings)
    for code in (ui, "en"):
        if code in available:
            return [code]
    return []


def status() -> tuple[str, dict]:
    """What the settings page shows: (i18n key, format arguments)."""
    if _Dictionary is None:
        return "spell_status_nolib", {"cmd": f'"{sys.executable}" -m pip install spylls'}
    found = installed_languages()
    if not found:
        return "spell_status_nodicts", {"path": str(resource_path("dictionaries"))}
    failed = sorted(get_checker()._failed)
    if failed:
        return "spell_status_failed", {"langs": ", ".join(failed)}
    return "spell_status_ok", {"n": len(found)}


def set_chosen_languages(codes: list[str]):
    fresh = load_settings()
    fresh["spell_langs"] = list(codes)
    save_settings(fresh)


# --------------------------------------------------------------------------- tokenising

_SKIP = re.compile(r"(?:https?://|ftp://|www\.)\S+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.I)
_WORD = re.compile(r"(?<!\w)[^\W\d_]+(?:['’\-][^\W\d_]+)*(?!\w)")
_JOINERS = re.compile(r"['’\-]")


def find_words(text: str) -> list[tuple[int, int, str]]:
    """Words worth checking as (start, end, word). Addresses, links, words with digits,
    ALL-CAPS words and CamelCase names are left out: they are almost never real typos."""
    skips = [m.span() for m in _SKIP.finditer(text)]
    out = []
    for m in _WORD.finditer(text):
        start, end = m.span()
        word = m.group()
        if len(word) < 2 or word.isupper() or any(c.isupper() for c in word[1:]):
            continue
        if any(a <= start < b for a, b in skips):
            continue
        out.append((start, end, word))
    return out


def is_skipped_line(text: str, next_text: str) -> bool:
    """Quoted reply lines ('> ...') and the attribution line right above them."""
    stripped = text.lstrip()
    if stripped.startswith(">"):
        return True
    return stripped.rstrip().endswith(":") and next_text.lstrip().startswith(">")


# --------------------------------------------------------------------------- checker

class SpellChecker(QObject):
    """One shared checker for the whole program; use `get_checker()`."""

    changed = Signal()                       # results may differ now: highlighters re-run
    _loaded = Signal()

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self._dicts: dict = {}
        self._loading: set = set()
        self._failed: set = set()
        self._wanted: list = []
        self._enabled = True
        self._active = False
        self._cache: dict = {}
        self._suggestions: dict = {}
        self._ignored: set = set()
        self._user: set = set()
        self._load_user_words()
        self._loaded.connect(self._on_loaded)
        self._unload_timer = QTimer(self)
        self._unload_timer.setSingleShot(True)
        self._unload_timer.setInterval(_UNLOAD_AFTER_MS)
        self._unload_timer.timeout.connect(self._unload)

    # ---- state
    @property
    def ready(self) -> bool:
        """True when checking is on and every wanted dictionary has been loaded."""
        with self._lock:
            return (self._enabled and bool(self._dicts) and not self._loading
                    and all(c in self._dicts or c in self._failed for c in self._wanted))

    def set_active(self, active: bool):
        """The compose window calls this when it is shown (True) or hidden (False)."""
        self._active = active
        if active:
            self._unload_timer.stop()
            self.refresh()
            print(f"spellcheck: compose window opened, enabled={self._enabled}, languages={self._wanted}, "
                  f"spylls={'yes' if _Dictionary is not None else 'MISSING'}", flush=True)
        else:
            self._unload_timer.start()

    def refresh(self):
        """Re-read the settings (language list, on/off) and load what is missing."""
        settings = load_settings()
        self._enabled = _Dictionary is not None and setting_flag(settings, "spellcheck", True)
        available = installed_languages()
        self._wanted = [c for c in chosen_languages(settings) if c in available] if self._enabled else []
        to_start = []
        with self._lock:
            for code in list(self._dicts):
                if code not in self._wanted:
                    del self._dicts[code]
            self._failed.intersection_update(self._wanted)
            if self._active:
                for code in self._wanted:
                    if code not in self._dicts and code not in self._loading and code not in self._failed:
                        self._loading.add(code)
                        to_start.append((code, available[code]))
        if to_start:
            sys.setswitchinterval(_SWITCH_WHILE_LOADING)
        for code, path in to_start:
            if start_bg_thread(self._load, code, path) is None:
                with self._lock:
                    self._loading.discard(code)
                    if not self._loading:
                        sys.setswitchinterval(_SWITCH_DEFAULT)
        self._cache.clear()
        self._suggestions.clear()
        self.changed.emit()

    def _load(self, code: str, path: str):
        dictionary = None
        started = time.monotonic()
        try:
            dictionary = _Dictionary.from_files(path)
            print(f"spellcheck: loaded {code!r} in {time.monotonic() - started:.1f} s", flush=True)
        except Exception as e:
            print(f"spellcheck: cannot load dictionary {code!r} from {path!r}: {e!r}", flush=True)
        with self._lock:
            self._loading.discard(code)
            if not self._loading:
                sys.setswitchinterval(_SWITCH_DEFAULT)
            if dictionary is not None and self._active and code in self._wanted:
                self._dicts[code] = dictionary
            elif dictionary is None:
                self._failed.add(code)
        if not is_shutting_down():
            self._loaded.emit()

    def _on_loaded(self):
        self._cache.clear()
        self.changed.emit()

    def _unload(self):
        with self._lock:
            self._dicts.clear()
        self._cache.clear()
        self._suggestions.clear()
        import gc
        gc.collect()

    # ---- words
    def _load_user_words(self):
        try:
            lines = USER_WORDS_PATH.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        self._user = {w.strip().lower() for w in lines if w.strip()}

    def add_word(self, word: str):
        word = word.strip()
        if not word:
            return
        if word.lower() in self._user:
            self._cache.clear()
            self.changed.emit()
            return
        self._user.add(word.lower())
        try:
            USER_WORDS_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(USER_WORDS_PATH, "a", encoding="utf-8") as f:
                f.write(word + "\n")
        except OSError as e:
            print(f"spellcheck: cannot save the personal dictionary: {e!r}", flush=True)
        self._cache.clear()
        self.changed.emit()

    def ignore_word(self, word: str):
        """Ignores a word until the program is closed."""
        self._ignored.add(word.strip().lower())
        self._cache.clear()
        self.changed.emit()

    def is_correct(self, word: str) -> bool:
        cached = self._cache.get(word)
        if cached is not None:
            return cached
        with self._lock:
            dicts = list(self._dicts.values())
        if not dicts:
            return True
        result = self._check(word.replace("’", "'"), dicts)
        if len(self._cache) > _CACHE_LIMIT:
            self._cache.clear()
        self._cache[word] = result
        return result

    def _known(self, word: str, dicts: list) -> bool:
        low = word.lower()
        if low in self._user or low in self._ignored:
            return True
        return any(d.lookup(word) for d in dicts)

    def _check(self, word: str, dicts: list) -> bool:
        if self._known(word, dicts):
            return True
        parts = [p for p in _JOINERS.split(word) if p]
        if len(parts) > 1:                       # "l'homme", "e-mail": fine when every part is
            return all(len(p) == 1 or self._known(p, dicts) for p in parts)
        return False

    def suggestions(self, word: str) -> list[str]:
        """Up to a few corrections. The slow part of spylls runs in the background; whatever it
        found within about a second is returned, and the full list is cached for next time."""
        key = word
        cached = self._suggestions.get(key)
        if cached is not None:
            return cached
        with self._lock:
            dicts = list(self._dicts.values())
        if not dicts:
            return []
        word = word.replace("’", "'")
        buckets = [[] for _ in dicts]
        events = [threading.Event() for _ in dicts]

        def work(dictionary, bucket, event):
            try:
                for s in dictionary.suggest(word):
                    if s not in bucket:
                        bucket.append(s)
                    if len(bucket) >= _SUGGEST_LIMIT:
                        break
            except Exception as e:
                print(f"spellcheck: suggest failed: {e!r}", flush=True)
            finally:
                event.set()

        for d, bucket, event in zip(dicts, buckets, events):
            if start_bg_thread(work, d, bucket, event) is None:
                event.set()
        deadline = time.monotonic() + _SUGGEST_WAIT
        for event in events:
            event.wait(max(0.0, deadline - time.monotonic()))
        merged = _interleave(buckets)[:_SUGGEST_LIMIT]
        if all(e.is_set() for e in events):
            self._suggestions[key] = merged
        else:
            threading.Thread(target=self._finish_suggestions, args=(key, buckets, events), daemon=True).start()
        return merged

    def _finish_suggestions(self, key, buckets, events):
        for event in events:
            event.wait(30)
        self._suggestions[key] = _interleave(buckets)[:_SUGGEST_LIMIT]


def _interleave(buckets: list) -> list:
    out, seen = [], set()
    for i in range(max((len(b) for b in buckets), default=0)):
        for b in buckets:
            if i < len(b) and b[i] not in seen:
                seen.add(b[i])
                out.append(b[i])
    return out


_checker: SpellChecker | None = None


def get_checker() -> SpellChecker:
    global _checker
    if _checker is None:
        _checker = SpellChecker()
    return _checker


# --------------------------------------------------------------------------- highlighter

class SpellHighlighter(QSyntaxHighlighter):
    """Red wavy underline under misspelled words. It only draws over the text; the message
    itself (and the HTML that is sent) is not touched."""

    def __init__(self, editor, checker: SpellChecker):
        super().__init__(editor.document())
        self._editor = editor
        self._checker = checker
        self._fmt = QTextCharFormat()
        self._fmt.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
        self._fmt.setUnderlineColor(QColor("#ff5555"))
        self._caret_block = -1
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(500)
        self._settle.timeout.connect(self._rehighlight_caret_blocks)
        checker.changed.connect(self.rehighlight)
        editor.cursorPositionChanged.connect(self._settle.start)

    def highlightBlock(self, text: str):
        if not text or not self._checker.ready:
            return
        block = self.currentBlock()
        following = block.next()
        if is_skipped_line(text, following.text() if following.isValid() else ""):
            return
        caret = -1
        if self._editor.hasFocus():
            cursor = self._editor.textCursor()
            if cursor.blockNumber() == block.blockNumber():
                caret = cursor.positionInBlock()
                self._caret_block = block.blockNumber()
        for start, end, word in find_words(text):
            if start < caret <= end:             # still being typed (caret inside or right after the word)
                continue
            if not self._checker.is_correct(word):
                self.setFormat(start, end - start, self._fmt)

    def _rehighlight_caret_blocks(self):
        doc = self.document()
        numbers = {self._caret_block, self._editor.textCursor().blockNumber()}
        for n in numbers:
            block = doc.findBlockByNumber(n) if n >= 0 else None
            if block is not None and block.isValid():
                self.rehighlightBlock(block)
        self._caret_block = self._editor.textCursor().blockNumber()


def word_at(text: str, pos: int):
    """(start, end, word) of the checkable word at a position in a line, or None."""
    for start, end, word in find_words(text):
        if start <= pos <= end:
            return start, end, word
    return None


# --------------------------------------------------------------------------- downloading

class DictionaryDownloader(QThread):
    """Downloads one language into %APPDATA%\\HOTS Mail\\dictionaries."""

    finished_ok = Signal(str)
    failed = Signal(str, str)                # code, reason

    def __init__(self, code: str, parent=None):
        super().__init__(parent)
        self._code = code

    def run(self):
        code = self._code
        tmp = None
        try:
            if code not in CATALOG or not valid_code(code):
                raise ValueError("unknown language")
            USER_DICT_DIR.mkdir(parents=True, exist_ok=True)
            tmp = USER_DICT_DIR / f".{code}_{os.getpid()}_{os.urandom(4).hex()}.part"
            tmp.mkdir()
            for name, required in _FILES:
                if is_shutting_down():
                    return
                data = self._fetch(f"{_SOURCE_URL}/{code}/{name}", required)
                if data is not None:
                    (tmp / name).write_bytes(data)
            final = USER_DICT_DIR / code
            if final.exists():
                shutil.rmtree(final, ignore_errors=True)
            os.replace(tmp, final)
            tmp = None
            self.finished_ok.emit(code)
        except (urllib.error.URLError, ConnectionError, TimeoutError, ssl.SSLError):
            from .i18n import T
            self.failed.emit(code, T("spell_err_network"))
        except Exception as e:
            self.failed.emit(code, str(e) or type(e).__name__)
        finally:
            if tmp is not None:
                shutil.rmtree(tmp, ignore_errors=True)

    @staticmethod
    def _fetch(url: str, required: bool):
        from .dialogs._about_shared import _build_ssl_context
        request = urllib.request.Request(url, headers={"User-Agent": "HOTS-Mail-Dictionaries"})
        try:
            with urllib.request.urlopen(request, timeout=30, context=_build_ssl_context()) as resp:
                data = resp.read(_MAX_FILE_BYTES + 1)
        except urllib.error.HTTPError as e:
            if e.code == 404 and not required:
                return None
            raise
        if len(data) > _MAX_FILE_BYTES:
            raise ValueError("file too large")
        return data
