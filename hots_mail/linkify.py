"""Turns bare web addresses into real links: in a mail that is being sent and in a mail that is being read."""
import re
from html import escape

# http(s)://... or www.domain.tld..., never glued to the end of a word or an e-mail address
_URL = re.compile(r"(?<![\w@.])(?:https?://|www\.(?=[\w-]+\.\w))[^\s<>\"]+", re.I)
_VALID = re.compile(r"(?:https?://|www\.)[^\s/?#]", re.I)
_ENTITY_CUT = re.compile(r"&(?:quot|lt|gt|nbsp|apos|#34|#39|#160);")
_ENTITY_END = re.compile(r"&#?\w{1,12};$")      # looked for in the last few characters only
_TRAIL = ".,;:!?'\u2019\u201d"
_CLOSERS = {")": "(", "]": "[", "}": "{"}
_LT = re.compile(r"<")
_MARKUP = re.compile(r"<[^<>]*>")
_TAG = re.compile(r"<(/?)([a-zA-Z][\w:-]*)")
_SKIP = frozenset(("a", "head", "style", "script", "title", "textarea", "button"))


def _trim(url: str, escaped: bool) -> str:
    counts = {ch: url.count(ch) for ch in "()[]{}"}
    end = len(url)
    while end:
        last = url[end - 1]
        if last == ";" and escaped and _ENTITY_END.search(url[max(0, end - 16):end]):
            break
        if last in _TRAIL or (last in _CLOSERS and counts[last] > counts[_CLOSERS[last]]):
            if last in counts:
                counts[last] -= 1
            end -= 1
        else:
            break
    return url[:end]


def _link_text(text: str, escaped: bool) -> str:
    """`text` is either plain text (escaped=False) or the text between two tags of an HTML page (escaped=True)."""
    put = (lambda s: s) if escaped else escape
    out, pos = [], 0
    for m in _URL.finditer(text):
        url = m.group(0)
        cut = _ENTITY_CUT.search(url) if escaped else None
        if cut:
            url = url[:cut.start()]
        url = _trim(url, escaped)
        if not _VALID.match(url):
            continue
        out.append(put(text[pos:m.start()]))
        href = put(url)
        if url[:4].lower() == "www.":
            href = "https://" + href
        out.append(f'<a href="{href}">{put(url)}</a>')
        pos = m.start() + len(url)
    out.append(put(text[pos:]))
    return "".join(out)


def find_urls(text: str):
    """(start, end, url) of every web address in a line of plain text."""
    for m in _URL.finditer(text):
        url = _trim(m.group(0), False)
        if _VALID.match(url):
            yield m.start(), m.start() + len(url), url


def linkify_text(text: str) -> str:
    """Plain text -> escaped HTML in which every web address is a link."""
    return _link_text(text, False)


def _pieces(html: str) -> list:
    """The page cut into text (even places) and markup - a comment or a tag - (odd places), in linear time: a regex
    with a lazy `.*?` is quadratic on a mail made of unclosed comments, and a mail can be made so on purpose."""
    out, pos, comments = [], 0, True
    for m in _LT.finditer(html):
        start = m.start()
        if start < pos:
            continue
        if comments and html.startswith("<!--", start):
            end = html.find("-->", start + 4)
            if end < 0:
                comments = False        # no later comment can end either
            else:
                out += [html[pos:start], html[start:end + 3]]
                pos = end + 3
                continue
        tag = _MARKUP.match(html, start)
        if tag:
            out += [html[pos:start], tag.group(0)]
            pos = tag.end()
    out.append(html[pos:])
    return out


def linkify_html(html: str) -> str:
    """Wraps web addresses written as plain text in an HTML page; existing links, styles and attributes stay as they are."""
    low = html.lower()
    if "http" not in low and "www." not in low:
        return html
    out, skip = [], 0
    for index, part in enumerate(_pieces(html)):
        if index % 2:
            tag = _TAG.match(part)
            if tag and tag.group(2).lower() in _SKIP:
                if tag.group(1):
                    skip = max(0, skip - 1)
                elif not part.endswith("/>"):
                    skip += 1
            out.append(part)
        elif skip or not part.strip():
            out.append(part)
        else:
            out.append(_link_text(part, True))
    return "".join(out)
