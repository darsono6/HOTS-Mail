import ctypes
import threading
import uuid

_CLSID_FACTORY = "7ab36653-1796-484b-bdfa-e74f1db7c1dc"
_IID_FACTORY = "8e018a9d-2415-4677-bf08-794ea61f94bb"
_CLSCTX_INPROC_SERVER = 1
_S_OK = 0
_REGIONS = {"en": "en-US", "pl": "pl-PL", "de": "de-DE", "fr": "fr-FR", "es": "es-ES"}
_FUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
_local = threading.local()
_supported = None


def _ole32():
    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    ole32.CoCreateInstance.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p,
                                       ctypes.POINTER(ctypes.c_void_p)]
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None
    return ole32


def _call(obj, index: int, argtypes: tuple, *args) -> int:
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    method = _FUNCTYPE(ctypes.c_int32, ctypes.c_void_p, *argtypes)(vtable[index])
    return method(obj, *args)


def _release(obj):
    if obj:
        _call(obj, 2, ())


def _create_factory():
    factory = ctypes.c_void_p()
    hr = _ole32().CoCreateInstance(uuid.UUID(_CLSID_FACTORY).bytes_le, None, _CLSCTX_INPROC_SERVER,
                                   uuid.UUID(_IID_FACTORY).bytes_le, ctypes.byref(factory))
    return factory if hr == _S_OK else None


def _read_strings(strings, ole32) -> list:
    found = []
    item, fetched = ctypes.c_void_p(), ctypes.c_uint32()
    while _call(strings, 3, (ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p),
                1, ctypes.byref(item), ctypes.byref(fetched)) == _S_OK:
        found.append(ctypes.wstring_at(item))
        ole32.CoTaskMemFree(item)
    return found


def _create_checker(tag: str):
    factory = _create_factory()
    if factory is None:
        return None
    try:
        supported = ctypes.c_int32()
        hr = _call(factory, 4, (ctypes.c_wchar_p, ctypes.c_void_p), tag, ctypes.byref(supported))
        if hr != _S_OK or not supported.value:
            return None
        checker = ctypes.c_void_p()
        hr = _call(factory, 5, (ctypes.c_wchar_p, ctypes.c_void_p), tag, ctypes.byref(checker))
        return checker if hr == _S_OK else None
    finally:
        _release(factory)


class WindowsDictionary:
    def __init__(self, tag: str):
        self.tag = tag

    def _checker(self):
        checkers = getattr(_local, "checkers", None)
        if checkers is None:
            _ole32().CoInitializeEx(None, 0)
            checkers = _local.checkers = {}
        if self.tag not in checkers:
            checkers[self.tag] = _create_checker(self.tag)
        return checkers[self.tag]

    def lookup(self, word: str) -> bool:
        checker = self._checker()
        if checker is None:
            return True
        errors = ctypes.c_void_p()
        if _call(checker, 4, (ctypes.c_wchar_p, ctypes.c_void_p), word, ctypes.byref(errors)) != _S_OK:
            return True
        try:
            error = ctypes.c_void_p()
            found = _call(errors, 3, (ctypes.c_void_p,), ctypes.byref(error)) == _S_OK
            _release(error)
            return not found
        finally:
            _release(errors)

    def suggest(self, word: str) -> list:
        ole32 = _ole32()
        initialized = ole32.CoInitializeEx(None, 0) >= 0
        try:
            return self._suggest(ole32, word)
        finally:
            if initialized:
                ole32.CoUninitialize()

    def _suggest(self, ole32, word: str) -> list:
        checker = _create_checker(self.tag)
        if checker is None:
            return []
        strings = ctypes.c_void_p()
        try:
            if _call(checker, 5, (ctypes.c_wchar_p, ctypes.c_void_p), word, ctypes.byref(strings)) < 0:
                return []
            return _read_strings(strings, ole32)
        finally:
            _release(strings)
            _release(checker)


def supported_tags() -> list:
    global _supported
    if _supported is None:
        _supported = _list_supported()
    return _supported


def _list_supported() -> list:
    if not hasattr(ctypes, "WinDLL"):
        return []
    try:
        ole32 = _ole32()
        initialized = ole32.CoInitializeEx(None, 0) >= 0
        try:
            factory = _create_factory()
            if factory is None:
                return []
            strings = ctypes.c_void_p()
            try:
                if _call(factory, 3, (ctypes.c_void_p,), ctypes.byref(strings)) != _S_OK:
                    return []
                return _read_strings(strings, ole32)
            finally:
                _release(strings)
                _release(factory)
        finally:
            if initialized:
                ole32.CoUninitialize()
    except (OSError, ValueError, AttributeError) as e:
        print(f"spellcheck: cannot list Windows spell checking languages: {e!r}", flush=True)
        return []


def open_dictionary(code: str):
    if not hasattr(ctypes, "WinDLL"):
        return None
    tag = _REGIONS.get(code, code)
    try:
        dictionary = WindowsDictionary(tag)
        ole32 = _ole32()
        initialized = ole32.CoInitializeEx(None, 0) >= 0
        try:
            checker = _create_checker(tag)
            supported = checker is not None
            _release(checker)
        finally:
            if initialized:
                ole32.CoUninitialize()
        return dictionary if supported else None
    except (OSError, ValueError, AttributeError) as e:
        print(f"spellcheck: Windows spell checker unavailable for {tag!r}: {e!r}", flush=True)
        return None
