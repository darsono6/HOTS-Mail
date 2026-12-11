import base64
import json
import os
import re
import secrets
import socket
from email.utils import formataddr, getaddresses
from html import escape as _esc

from PySide6.QtCore import QBuffer, QByteArray, QThread, QUrl, Signal, QLocale, QDateTime, QTimer
from PySide6.QtGui import (
    QBrush, QFont, QFontDatabase, QImage, QTextImageFormat, QKeySequence, QShortcut, QTextBlockFormat, QTextCharFormat, QTextCursor,
    QTextDocument, QTextListFormat,
)
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget,
)

from .. import accounts, db, sender_icons
from .. import log as _log
from ..sync import perform_action
from ..bg_tasks import register_qthread, is_shutting_down, start_bg_thread
from ..constants import DARK, load_settings, save_settings, undo_send_seconds
from ..contact_photo import account_photo, avatar_pixmap, photo_pixmap
from ..home_page import Elided, avatar_for
from ..errors import friendly
from ..linkify import linkify_html
from ..i18n import T, current_lang
from ..spellcheck import SpellHighlighter, get_checker, is_skipped_line, word_at
from ..icons import FIF
from ..inbox_view import TOOLBAR_HINT_WIDTH, _HoverFilter, _HoverHint
from ..widgets_qt import HOTSPage, HOTSDialog, HOTSButton, HOTSContextMenu, SmoothWheel, attach_fluent_tip, attach_text_edit_context_menu, quiet_faulthandler
from .account_page import _field, _label
from .compose_widgets import AddressCompleter, AvatarBadge, BodyEdit, ColorPopup, ContactsDialog, DropButton, EmojiPopup, FmtButton, LinkInsertDialog, ListPopup

_FONT_SIZES = (8, 9, 10, 11, 12, 14, 16, 18, 20, 24, 28, 36)
_DEFAULT_FONT = QFont("Segoe UI", 11)


def _saved_font() -> QFont:
    """The font last chosen in the toolbar of a message (settings: compose_font, compose_font_size)."""
    settings = load_settings()
    family = str(settings.get("compose_font") or "")
    if family not in QFontDatabase.families():      # never chosen, or the font has been uninstalled since
        family = _DEFAULT_FONT.family()
    try:
        size = int(settings.get("compose_font_size"))
    except (TypeError, ValueError):
        size = 0
    return QFont(family, size if 6 <= size <= 96 else _DEFAULT_FONT.pointSize())

_IMAGE_MAX_WIDTH = 1600
_IMAGE_DEFAULT_WIDTH = 400
_IMAGE_SIZES = (("img_size_small", 200), ("img_size_medium", 400), ("img_size_large", 600))
_IMG_SRC = re.compile(r'(<img\b[^>]*?\bsrc=")([^"]+)(")')
_ADDRESS = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s.]{2,}$")
_AVATAR_SMALL = 34
_AVATAR_BIG = 64


def _encode_image(image: QImage):
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QBuffer.WriteOnly)
    kind = "image/png" if image.hasAlphaChannel() else "image/jpeg"
    image.save(buf, "PNG" if image.hasAlphaChannel() else "JPG", -1 if image.hasAlphaChannel() else 88)
    return kind, bytes(data)


def _addresses(text: str):
    found = [addr.strip() for _name, addr in getaddresses([text.replace(";", ",")]) if addr.strip()]
    if any("@" not in a or " " in a for a in found):
        return None
    return found


def _plain(body) -> str:
    if body is None:
        return ""
    if body["text"]:
        return body["text"]
    doc = QTextDocument()
    doc.setHtml(body["html"])
    return doc.toPlainText().replace("\ufffc", "")


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" if line else ">" for line in text.splitlines())


def _inner_html(page: str) -> str:
    page = re.sub(r"<script\b.*?</script>", "", page, flags=re.S | re.I)
    styles = "".join(re.findall(r"<style\b.*?</style>", page, flags=re.S | re.I))
    found = re.search(r"<body\b[^>]*>(.*)</body>", page, flags=re.S | re.I)
    return styles + (found.group(1) if found else page)


def _forward_html(page: str, fwd: dict) -> str:
    head = "<br>".join(_esc(line) for line in fwd["head"])
    block = f"<div><br>{head}<br><br></div><div>{_inner_html(fwd['html'])}</div>"
    return page.replace("</body>", block + "</body>", 1) if "</body>" in page else page + block


def _prefixed(subject: str, prefix: str) -> str:
    return subject if subject.lower().startswith(prefix.lower()) else f"{prefix} {subject}".strip()


# Gmail and Yahoo refuse messages over 25 MB *after* encoding, and base64 makes files a third bigger:
# 18 MB of files + text and headers stay under that. Other servers have their own limits: they decide.
_MAX_ATTACHMENTS_BYTES = 18 * 1024 * 1024
_STRICT_SMTP_HOSTS = ("smtp.gmail.com", "smtp.mail.yahoo.com")


def _file_size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _size_text(n: int) -> str:
    return f"{n / (1024 * 1024):.1f} MB" if n >= 1024 * 1024 else f"{max(1, round(n / 1024))} KB"


_ATTACHMENT_ROWS_SHOWN = 3


class _AttachmentRow(QFrame):
    remove_requested = Signal(str)

    def __init__(self, path: str):
        super().__init__()
        self.setStyleSheet(
            f"QFrame {{ background: {DARK['border_faint']}; border-radius: 4px; }}"
            f"QLabel {{ background: transparent; color: {DARK['fg']}; font-size: 9pt; }}"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 3, 8, 3)
        lay.setSpacing(8)
        name = Elided()          # a long file name ends with an ellipsis, so the remove button stays in reach
        name.set_full(f"{os.path.basename(path)}  ({_size_text(_file_size(path))})")
        lay.addWidget(name, 1)
        remove = QLabel("✕")
        remove.setCursor(Qt.PointingHandCursor)
        remove.mousePressEvent = lambda _e, p=path: self.remove_requested.emit(p)
        lay.addWidget(remove)


log = _log.get("compose")


def _delete_old_draft(acc, password, draft_ref):
    if draft_ref:
        try:
            perform_action(acc, password, draft_ref[0], [draft_ref[1]], "delete")
        except Exception:
            log.exception("Could not delete the previous draft")


def _missing_domain(addresses: list) -> str:
    for domain in dict.fromkeys(a.rpartition("@")[2].strip().lower() for a in addresses):
        try:
            socket.getaddrinfo(domain, None)
        except socket.gaierror as e:
            if e.errno == socket.EAI_NONAME:
                return domain
        except UnicodeError:
            return domain
    return ""


def _block_text(block) -> str:
    """The text of a paragraph; a link shown under another text is followed by its address in brackets."""
    parts, href, run = [], "", ""
    it = block.begin()
    while True:
        fmt = None if it.atEnd() else it.fragment().charFormat()
        now = fmt.anchorHref() if fmt is not None and fmt.isAnchor() else ""
        if fmt is None or now != href:
            shown = run.strip()
            same = shown == href or "mailto:" + shown == href
            parts.append(run if not href or same or not shown else f"{run} ({href})")
            run, href = "", now
        if fmt is None:
            break
        run += it.fragment().text()
        it += 1
    return "".join(parts)


def _document_text(doc: QTextDocument) -> str:
    lines = []
    block = doc.begin()
    while block.isValid():
        text = _block_text(block)
        items = block.textList()
        if items is not None:
            fmt = items.format()
            marker = "• " if fmt.style() == QTextListFormat.Style.ListDisc else f"{items.itemNumber(block) + 1}. "
            text = "  " * max(0, fmt.indent() - 1) + marker + text
        lines.append(text)
        block = block.next()
    return "\n".join(lines).replace("\u2028", "\n").replace("\ufffc", "")


def _do_send(acc, password, to, cc, bcc, subject, text, reply_id, refs, sent_folder, attachments, draft_ref, html,
             images, warned):
    domain = _missing_domain([a for a in to + cc + bcc if a.rpartition("@")[2].strip().lower() not in warned])
    if domain:
        # A domain that only receives mail (MX record, no web address) does not resolve either, so this is a warning:
        # the second Send goes through.
        warned.add(domain)
        return T("compose_err_domain", domain=domain)
    error = accounts.send_message(acc, password, to, cc, subject, text, reply_id, refs, sent_folder, attachments, html,
                                  images, bcc)
    if not error or error.startswith(accounts.PARTIAL):
        _delete_old_draft(acc, password, draft_ref)
    return error


def _do_save_draft(acc, password, folder, to, cc, bcc, subject, text, reply_id, refs, attachments, draft_ref, html,
                   images):
    error = accounts.save_draft(acc, password, folder, to, cc, subject, text, reply_id, refs, attachments, html, images,
                                bcc)
    if not error:
        _delete_old_draft(acc, password, draft_ref)
    return error


def _reply_all_recipients(row, body, own: str):
    sender = (body["reply_to"] or row["address"]) if body is not None else row["address"]
    seen = {own.lower(), sender.lower()}
    to = [sender]
    cc = []
    for header, target in ((body["to_addrs"] if body is not None else "", to),
                           (body["cc_addrs"] if body is not None else "", cc)):
        for _name, addr in getaddresses([header]):
            if addr and addr.lower() not in seen:
                seen.add(addr.lower())
                target.append(addr)
    return ", ".join(to), ", ".join(cc)


class _Job(QThread):
    done = Signal(str)

    def __init__(self, fn, args: tuple, parent=None):
        super().__init__(parent)
        self._fn = fn
        self._args = args

    def run(self):
        try:
            result = self._fn(*self._args)
        except Exception as e:
            log.exception("Background job failed")
            result = _log.explain(e)
        self.done.emit(result)


class _Link(QLabel):
    clicked = Signal()

    def __init__(self, text: str):
        super().__init__(text)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet(f"color: {DARK['accent']}; font-size: 9pt; background: transparent; border: none;")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()


class _RemoveLast(_Link):
    """Small x at the right edge of an address field: removes the last address."""

    def __init__(self):
        super().__init__("\u00d7")
        self.setFixedWidth(16)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet(f"color: {DARK['fg2']}; font-size: 12pt; background: transparent; border: none;")
        self.hide()

    def enterEvent(self, event):
        self.setStyleSheet(f"color: {DARK['red']}; font-size: 12pt; background: transparent; border: none;")

    def leaveEvent(self, event):
        self.setStyleSheet(f"color: {DARK['fg2']}; font-size: 12pt; background: transparent; border: none;")


_SPELL_START_DELAY_MS = 450      # dictionaries load after the page has finished sliding in


class ComposePage(HOTSPage):
    sent = Signal()
    send_failed = Signal()      # a send failed while this page was not on screen: the person has to be told
    closed = Signal()
    draft_saved = Signal()
    _contacts_ready = Signal(int, object)

    def __init__(self, parent=None):
        super().__init__("composeInterface", FIF.EDIT, T("mail_new"), parent)
        self._worker = None
        self._job = ""
        self._base_font = _saved_font()
        self._undo_left = 0
        self._undo_timer = QTimer(self)
        self._undo_timer.setInterval(1000)
        self._undo_timer.timeout.connect(self._undo_tick)
        self._draft_ref = None
        self._acct_email = ""
        self._can_choose_from = False
        self._reply_ids = ("", "")
        self._attachments: list = []
        self._unresolved: set = set()      # domains that did not resolve and the sender was told about
        self.sent_notice = ""               # set when a message went out but the server refused some recipients
        self._fwd = None
        self._images: dict = {}
        self._contacts: list = []
        self._contacts_gen = 0
        self._names: dict = {}
        self._recipient = None
        self._recipient_photo = None
        self._initial = ("", "", "", "", "", (), (), ())      # same shape as _state(), or a fresh window counts as edited
        self._build()
        self._contacts_ready.connect(self._apply_contacts)
        sender_icons.hub.changed.connect(self._on_icons_changed)

    def _tool_button(self, hint: _HoverHint, icon, label_key: str, slot, color: str) -> HOTSButton:
        btn = HOTSButton(icon, color, "", icon_size=22, radius=10, h_margins=(12, 12))
        btn.setFixedSize(46, 46)
        btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        btn.clicked.connect(lambda _c=False: slot())
        _HoverFilter(btn, hint, icon, T(label_key))
        return btn

    def _build_toolbar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("composeToolbar")
        bar.setFixedHeight(68)
        bar.setStyleSheet(
            f"#composeToolbar {{ background-color: {DARK['toolbar_bg']}; border: 1px solid {DARK['border_faint']}; "
            "border-radius: 6px; }"
        )
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 10, 16, 10)
        lay.setSpacing(8)
        hint = _HoverHint()
        hint.setFixedWidth(TOOLBAR_HINT_WIDTH)

        self._send_btn = HOTSButton(FIF.SHARE, "#ffffff", T("compose_send"), accent=True, radius=10)
        self._send_btn.setFixedHeight(46)
        self._send_btn.fit_to_content(min_width=110)
        self._send_btn.clicked.connect(self._send)
        lay.addWidget(self._send_btn)
        lay.addSpacing(6)
        self._attach_btn = self._tool_button(hint, FIF.DOCUMENT, "compose_attach", self._add_files, DARK["accent"])
        self._draft_btn = self._tool_button(hint, FIF.SAVE, "compose_save_draft", self._save_draft, DARK["accent"])
        self._discard_btn = self._tool_button(hint, FIF.DELETE, "compose_discard", self._discard, DARK["red"])
        for btn in (self._attach_btn, self._draft_btn, self._discard_btn):
            lay.addWidget(btn)
        lay.addStretch(1)
        lay.addWidget(hint)
        return bar

    def _build(self):
        cl = self.content_layout
        cl.addWidget(self._build_toolbar())
        cl.addSpacing(10)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)

        self._to = _field()
        self._cc = _field()
        self._bcc = _field()
        self._subject = _field()
        self._from_avatar = AvatarBadge(_AVATAR_SMALL)
        self._from_avatar.clicked.connect(self._choose_from)
        self._from_value = DropButton(icon_size=16, height=34)
        self._from_value.clicked.connect(self._choose_from)
        grid.addWidget(self._from_avatar, 0, 0, Qt.AlignCenter)
        grid.addWidget(self._from_value, 0, 1, Qt.AlignLeft)
        self._to_completer = AddressCompleter(self._to)
        self._cc_completer = AddressCompleter(self._cc)
        self._bcc_completer = AddressCompleter(self._bcc)

        self._to_btn = self._recipient_button("compose_to", self._to)
        self._cc_btn = self._recipient_button("compose_cc", self._cc)
        self._bcc_btn = self._recipient_button("compose_bcc", self._bcc)
        grid.addWidget(self._to_btn, 1, 0)
        grid.addWidget(self._to, 1, 1)
        grid.addWidget(self._cc_btn, 2, 0)
        grid.addWidget(self._cc, 2, 1)
        grid.addWidget(self._bcc_btn, 3, 0)
        grid.addWidget(self._bcc, 3, 1)
        subject_label = _label(T("compose_subject"))
        subject_label.setMinimumWidth(70)
        grid.addWidget(subject_label, 4, 0)
        grid.addWidget(self._subject, 4, 1)
        self._to_avatar = AvatarBadge(_AVATAR_BIG)
        grid.addWidget(self._to_avatar, 1, 2, 4, 1, Qt.AlignCenter)
        self._to.textChanged.connect(self._to_changed)
        self._to.editingFinished.connect(lambda: self._show_recipient(True))

        self._cc_link = _Link(T("compose_add_cc"))
        self._cc_link.clicked.connect(lambda: self._set_cc_visible(True, focus=True))
        self._bcc_link = _Link(T("compose_add_bcc"))
        self._bcc_link.clicked.connect(lambda: self._set_bcc_visible(True, focus=True))
        to_x = self._attach_remove_last(self._to)
        link_lay = QHBoxLayout(self._to)
        link_lay.setContentsMargins(0, 0, 12, 0)
        link_lay.setSpacing(12)
        link_lay.addStretch(1)
        link_lay.addWidget(self._cc_link)
        link_lay.addWidget(self._bcc_link)
        link_lay.addWidget(to_x)
        self._to.setTextMargins(
            0, 0, self._cc_link.sizeHint().width() + self._bcc_link.sizeHint().width() + 28 + 28, 0)
        for field in (self._cc, self._bcc):
            x = self._attach_remove_last(field)
            lay = QHBoxLayout(field)
            lay.setContentsMargins(0, 0, 12, 0)
            lay.addStretch(1)
            lay.addWidget(x)
            field.setTextMargins(0, 0, 28, 0)
        cl.addLayout(grid)
        cl.addSpacing(8)
        cl.addWidget(self._build_format_bar())
        cl.addSpacing(6)

        self._body = BodyEdit()
        SmoothWheel(self._body)
        self._body.setAcceptRichText(False)
        self._body.images_dropped.connect(self._insert_images)
        self._body.files_dropped.connect(self._attach_paths)
        self._spell = get_checker()
        self._spell_highlighter = SpellHighlighter(self._body, self._spell)
        attach_text_edit_context_menu(self._body, self._body_menu_items)
        self._body.document().setDefaultFont(self._base_font)
        self._body.setStyleSheet(
            f"QTextEdit {{ background-color: {DARK['indicator_bg']}; color: {DARK['fg']}; "
            f"border: 1px solid {DARK['border']}; border-radius: 4px; padding: 6px 8px; }}"
            f"QTextEdit:focus {{ border: 1px solid {DARK['accent']}; background-color: {DARK['panel_bg_strong']}; }}"
        )
        self._body.currentCharFormatChanged.connect(self._sync_format)
        for key, btn in ((QKeySequence.StandardKey.Bold, self._bold), (QKeySequence.StandardKey.Italic, self._italic),
                         (QKeySequence.StandardKey.Underline, self._underline)):
            shortcut = QShortcut(QKeySequence(key), self._body)
            shortcut.setContext(Qt.WidgetShortcut)
            shortcut.activated.connect(btn.click)
        link_key = QShortcut(QKeySequence("Ctrl+K"), self._body)
        link_key.setContext(Qt.WidgetShortcut)
        link_key.activated.connect(self._insert_link)
        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            send = QShortcut(QKeySequence(keys), self)
            send.setContext(Qt.WidgetWithChildrenShortcut)
            send.activated.connect(self._send)
        cl.addWidget(self._body, 1)

        self._fwd_note = QLabel(T("compose_fwd_note"))
        self._fwd_note.setWordWrap(True)
        self._fwd_note.setStyleSheet(f"color: {DARK['fg2']}; font-size: 9pt; background: transparent; padding-top: 6px;")
        self._fwd_note.setVisible(False)
        cl.addWidget(self._fwd_note)

        self._att_box = QWidget()
        self._att_box.setStyleSheet("background: transparent;")
        self._att_lay = QVBoxLayout(self._att_box)
        self._att_lay.setContentsMargins(0, 6, 0, 0)
        self._att_lay.setSpacing(3)
        # The list of attachments scrolls after a few rows; without that many files push the message field out of
        # a short window.
        self._att_scroll = QScrollArea()
        self._att_scroll.setWidgetResizable(True)
        self._att_scroll.setFrameShape(QFrame.NoFrame)
        self._att_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._att_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        SmoothWheel(self._att_scroll)
        self._att_scroll.setWidget(self._att_box)
        self._att_scroll.setVisible(False)
        cl.addWidget(self._att_scroll)

        self._msg = QLabel("")
        self._msg.setWordWrap(True)
        self._msg.setStyleSheet("color: #ff6060; font-size: 8pt; background: transparent;")
        cl.addSpacing(6)
        cl.addWidget(self._msg)
        self._set_cc_visible(False)
        self._set_bcc_visible(False)

    def _recipient_button(self, key: str, field) -> QPushButton:
        btn = QPushButton(T(key) + ":")
        btn.setMinimumWidth(70)
        btn.setFixedHeight(32)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFocusPolicy(Qt.NoFocus)
        attach_fluent_tip(btn, T("compose_contacts_title"))
        btn.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {DARK['fg2']}; border: 1px solid {DARK['border_faint']}; "
            "border-radius: 8px; padding: 0 10px; font-size: 9pt; }"
            f"QPushButton:hover {{ color: {DARK['accent']}; border-color: {DARK['accent']}; }}"
        )
        btn.clicked.connect(lambda _c=False: self._pick_contacts(field))
        return btn

    def _set_cc_visible(self, visible: bool, focus: bool = False):
        self._cc.setVisible(visible)
        self._cc_btn.setVisible(visible)
        self._cc_link.setVisible(not visible)
        if visible and focus:
            self._cc.setFocus()

    def _set_bcc_visible(self, visible: bool, focus: bool = False):
        self._bcc.setVisible(visible)
        self._bcc_btn.setVisible(visible)
        self._bcc_link.setVisible(not visible)
        if visible and focus:
            self._bcc.setFocus()

    def _load_contacts(self):
        self._contacts_gen += 1
        emails = [a.email for a in accounts.load_accounts()]
        start_bg_thread(self._read_contacts, self._contacts_gen, self._acct_email, emails)

    def _read_contacts(self, gen: int, own: str, emails: list):
        try:
            conn = db.connect(own)
            try:
                everyone = db.contacts(conn, own)
            finally:
                conn.close()
        except Exception:
            log.exception("Could not read the contacts")
            return
        trusted = set()
        for email in emails:
            try:
                conn = db.connect(email)
                try:
                    trusted |= db.trusted_addresses(conn)
                finally:
                    conn.close()
            except Exception:
                log.exception("Could not read the trusted contacts")
        if not is_shutting_down():
            self._contacts_ready.emit(gen, (everyone, trusted))

    def _apply_contacts(self, gen: int, data):
        if gen != self._contacts_gen:
            return
        everyone, trusted = data
        # only contacts marked with the star are offered; until the first one is marked, everybody is
        self._contacts = [c for c in everyone if c[1].lower() in trusted] or everyone
        self._names = {address.lower(): name for name, address in everyone if name}
        self._to_completer.set_contacts(self._contacts)
        self._cc_completer.set_contacts(self._contacts)
        self._bcc_completer.set_contacts(self._contacts)
        if self._recipient is not None:
            name, address = self._recipient
            known = self._names.get(address.lower())
            if known and known != name:
                self._recipient = (known, address)
                self._to_avatar.set_pixmap(self._recipient_pixmap(), max(0, len(self._recipients()) - 1))

    def _recipients(self) -> list:
        """(name, address) of every complete address typed in the To field."""
        found = getaddresses([self._to.text().replace(";", ",")])
        return [(name.strip(), addr.strip()) for name, addr in found if _ADDRESS.match(addr.strip())]

    def _to_changed(self, text: str):
        # the picture appears once an address is finished (comma, Tab/Enter, focus change), so half-typed
        # addresses are never looked up online
        self._show_recipient(text.rstrip().endswith((",", ";")))

    def _show_recipient(self, done: bool):
        found = self._recipients()
        if not found or not (done or found[0][1].lower() == (self._recipient or ("", ""))[1].lower()):
            self._recipient = None
            self._recipient_photo = None
            self._to_avatar.set_pixmap(None)
            return
        name, address = found[0]
        if self._recipient is None or address.lower() != self._recipient[1].lower():
            self._recipient = (self._names.get(address.lower()) or name, address)
            self._recipient_photo = photo_pixmap(self._contact_photo(address), _AVATAR_BIG * 2)
        self._to_avatar.set_pixmap(self._recipient_pixmap(), len(found) - 1)

    def _recipient_pixmap(self):
        name, address = self._recipient
        if self._recipient_photo is not None:
            return avatar_pixmap(name, address, self._recipient_photo, _AVATAR_BIG)
        return avatar_for(name or address, address, _AVATAR_BIG)

    def _on_icons_changed(self):
        if self._recipient is not None and self._recipient_photo is None and self.isVisible():
            found = self._recipients()
            self._to_avatar.set_pixmap(self._recipient_pixmap(), max(0, len(found) - 1))

    def _contact_photo(self, address: str):
        """Photo saved in Contacts (any account), or None."""
        emails = [self._acct_email] + [a.email for a in accounts.load_accounts()
                                       if a.email.lower() != self._acct_email.lower()]
        for email in emails:
            try:
                conn = db.connect(email)
                try:
                    data = db.contact_photo(conn, address)
                finally:
                    conn.close()
            except Exception:
                log.exception("Could not read the contact photo")
                continue
            if data:
                return data
        return account_photo(address)       # one of our own addresses: the picture of the account

    def _attach_remove_last(self, field) -> QWidget:
        x = _RemoveLast()
        x.clicked.connect(lambda: self._remove_last_address(field))
        field.textChanged.connect(lambda text: x.setVisible(bool(text.strip())))
        return x

    def _remove_last_address(self, field):
        found = [(n.strip(), a.strip()) for n, a in getaddresses([field.text().replace(";", ",")]) if a.strip()]
        field.setText(", ".join(formataddr((n, a)) if n else a for n, a in found[:-1]))
        if field is self._to:
            self._show_recipient(True)
        field.setFocus()

    def _pick_contacts(self, field):
        dialog = ContactsDialog(self, self._contacts)
        if dialog.exec() != QDialog.Accepted:
            return
        existing = {a.lower() for a in (_addresses(field.text()) or [])}
        new = [a for a in dialog.selected() if a.lower() not in existing]
        if new:
            text = field.text().strip().rstrip(",;").strip()
            field.setText((text + ", " if text else "") + ", ".join(new))
            if field is self._to:
                self._show_recipient(True)

    def _build_format_bar(self) -> QWidget:
        bar = QWidget()
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self._list_popup = ListPopup(self)
        self._font_box = DropButton()
        self._font_box.setFixedWidth(180)
        attach_fluent_tip(self._font_box, T("fmt_font"))
        self._font_box.clicked.connect(self._pick_font)
        lay.addWidget(self._font_box)

        self._size_box = DropButton()
        self._size_box.setFixedWidth(72)
        attach_fluent_tip(self._size_box, T("fmt_size"))
        self._size_box.clicked.connect(self._pick_size)
        lay.addWidget(self._size_box)
        lay.addSpacing(6)

        self._bold = FmtButton("B", T("fmt_bold"), True, "font-weight: bold;")
        self._bold.clicked.connect(lambda on: self._apply(
            lambda f: f.setFontWeight(QFont.Weight.Bold if on else QFont.Weight.Normal)))
        self._italic = FmtButton("I", T("fmt_italic"), True, "font-style: italic;")
        self._italic.clicked.connect(lambda on: self._apply(lambda f: f.setFontItalic(on)))
        self._underline = FmtButton("U", T("fmt_underline"), True, "text-decoration: underline;")
        self._underline.clicked.connect(lambda on: self._apply(lambda f: f.setFontUnderline(on)))
        self._color_btn = FmtButton("A", T("fmt_color"))
        self._color_btn.clicked.connect(self._pick_color)
        for btn in (self._bold, self._italic, self._underline, self._color_btn):
            lay.addWidget(btn)
        lay.addSpacing(6)

        self._bullets = FmtButton("•≡", T("fmt_bullets"))
        self._bullets.clicked.connect(lambda: self._toggle_list(QTextListFormat.Style.ListDisc))
        self._numbers = FmtButton("1.", T("fmt_numbers"))
        self._numbers.clicked.connect(lambda: self._toggle_list(QTextListFormat.Style.ListDecimal))
        self._align_btn = FmtButton("≡", T("fmt_align"))
        self._align_btn.clicked.connect(self._pick_alignment)
        for btn in (self._bullets, self._numbers, self._align_btn):
            lay.addWidget(btn)
        lay.addSpacing(6)

        self._image_btn = FmtButton("", T("compose_insert_image"))
        self._image_btn.set_icon(FIF.PHOTO)
        self._image_btn.clicked.connect(self._pick_image)
        lay.addWidget(self._image_btn)
        self._link_btn = FmtButton("", T("compose_link_tip"))
        self._link_btn.set_icon(FIF.GLOBE)
        self._link_btn.clicked.connect(self._insert_link)
        lay.addWidget(self._link_btn)
        self._emoji_btn = FmtButton("☺", T("fmt_emoji"))
        self._emoji_btn.clicked.connect(self._pick_emoji)
        self._clear_btn = FmtButton("✕", T("fmt_clear"))
        self._clear_btn.clicked.connect(self._clear_format)
        lay.addWidget(self._emoji_btn)
        lay.addWidget(self._clear_btn)
        lay.addStretch(1)
        self._color_popup = ColorPopup(self)
        self._color_popup.picked.connect(self._set_color)
        self._emoji_popup = EmojiPopup(self)
        self._emoji_popup.picked.connect(self._insert_emoji)
        self._sync_defaults()
        return bar

    def _sync_defaults(self):
        self._font_box.set_text(self._base_font.family())
        self._size_box.set_text(str(self._base_font.pointSize()))

    def _apply_saved_font(self):
        """A new message starts in the font last chosen (also what the sent mail gets as its base font)."""
        self._base_font = _saved_font()
        self._body.document().setDefaultFont(self._base_font)
        self._sync_defaults()

    def _remember_font(self, **values):
        """Only a choice made with nothing selected is the user's font for new messages; with a selection it is
        just the formatting of that piece of text."""
        if self._body.textCursor().hasSelection():
            return
        fresh = load_settings()
        fresh.update(values)
        save_settings(fresh)

    def _choose_font(self, family: str):
        self._remember_font(compose_font=family)
        self._apply(lambda f: f.setFontFamilies([family]))

    def _choose_size(self, size: str):
        self._remember_font(compose_font_size=int(size))
        self._apply(lambda f: f.setFontPointSize(float(size)))

    def _pick_font(self):
        self._list_popup.open(
            self._font_box, QFontDatabase.families(), self._choose_font,
            self._font_box.text(), preview_font=True, width=260)

    def _pick_size(self):
        self._list_popup.open(
            self._size_box, [str(n) for n in _FONT_SIZES], self._choose_size, self._size_box.text())

    def _apply(self, change):
        fmt = QTextCharFormat()
        change(fmt)
        self._body.mergeCurrentCharFormat(fmt)
        self._body.setFocus()

    def _sync_format(self, fmt: QTextCharFormat):
        self._bold.setChecked(int(fmt.fontWeight()) >= int(QFont.Weight.DemiBold))
        self._italic.setChecked(fmt.fontItalic())
        self._underline.setChecked(fmt.fontUnderline())
        families = fmt.fontFamilies()
        family = (families[0] if families else "") or self._base_font.family()
        self._font_box.set_text(family)
        self._size_box.set_text(str(round(fmt.fontPointSize() or self._base_font.pointSizeF())))
        brush = fmt.foreground()
        self._color_btn.set_underline_color(brush.color().name() if brush.style() != Qt.NoBrush else "")

    def _pick_color(self):
        self._color_popup.show_below(self._color_btn)

    def _set_color(self, color):
        self._apply(lambda f: f.setForeground(QBrush(color)))

    def _toggle_list(self, style):
        cursor = self._body.textCursor()
        cursor.beginEditBlock()
        current = cursor.currentList()
        if current is not None and current.format().style() == style:
            end = cursor.selectionEnd()
            block = self._body.document().findBlock(cursor.selectionStart())
            while block.isValid() and block.position() <= end:
                items = block.textList()
                if items is not None:
                    items.remove(block)
                fmt = QTextBlockFormat(block.blockFormat())
                fmt.setIndent(0)
                QTextCursor(block).setBlockFormat(fmt)
                block = block.next()
        else:
            cursor.createList(style)
        cursor.endEditBlock()
        self._body.setFocus()

    def _pick_alignment(self):
        items = [(glyph, DARK["accent"], T(key), lambda a=align: self._set_alignment(a)) for glyph, key, align in (
            (FIF.ALIGN_LEFT, "fmt_align_left", Qt.AlignLeft), (FIF.ALIGN_CENTER, "fmt_align_center", Qt.AlignHCenter),
            (FIF.ALIGN_RIGHT, "fmt_align_right", Qt.AlignRight))]
        menu = HOTSContextMenu(self._align_btn, items)
        self._align_menu = menu
        menu.popup(self._align_btn.mapToGlobal(self._align_btn.rect().bottomLeft()))

    def _set_alignment(self, alignment):
        self._body.setAlignment(alignment)
        self._body.setFocus()

    def _pick_emoji(self):
        self._emoji_popup.show_below(self._emoji_btn)

    def _insert_emoji(self, emoji: str):
        self._body.insertPlainText(emoji)
        self._body.setFocus()

    def _clear_format(self):
        cursor = self._body.textCursor()
        if cursor.hasSelection():
            cursor.setCharFormat(QTextCharFormat())
        else:
            self._body.setCurrentCharFormat(QTextCharFormat())
        self._body.setFocus()

    def _state(self) -> tuple:
        page = self._body.toHtml()
        return (self._to.text(), self._cc.text(), self._bcc.text(), self._subject.text(), self._body.toPlainText(),
                tuple(self._attachments), tuple(re.findall(r"<img\b[^>]*>", page)),
                tuple(re.findall(r"<a\b[^>]*>", page)))

    def _mail_html(self, link: bool = False) -> tuple:
        images = {}

        def embed(match):
            src = match.group(2)
            if src.startswith("data:image/"):
                head, _, payload = src.partition(",")
                try:
                    found = (head[5:].split(";")[0], base64.b64decode(payload))
                except ValueError:
                    return match.group(0)
            elif src in self._images:
                found = self._images[src]
            else:
                return match.group(0)
            cid = f"{len(images) + 1}.{secrets.token_hex(6)}@hotsmail"
            images[cid] = found
            return f"{match.group(1)}cid:{cid}{match.group(3)}"

        page = self._body.toHtml()
        if self._fwd:
            page = _forward_html(page, self._fwd)
        if link:
            page = linkify_html(page)
        return _IMG_SRC.sub(embed, page), images

    def _mail_text(self) -> str:
        text = _document_text(self._body.document())
        if self._fwd:
            text += "\n\n" + "\n".join(self._fwd["head"]) + "\n\n" + self._fwd["text"]
        return text

    def _insert_link(self):
        dialog = LinkInsertDialog(self, ask_text=not self._body.textCursor().hasSelection())
        if dialog.exec() == LinkInsertDialog.Accepted:
            self._body.put_link(dialog.result_url, dialog.result_text)
        self._body.setFocus()

    def _pick_image(self):
        with quiet_faulthandler():
            path, _filter = QFileDialog.getOpenFileName(self, T("compose_insert_image"), "", T("compose_image_filter"))
        if path:
            self._insert_images([QImage(path)])

    def _insert_images(self, images: list):
        for image in images:
            if image.isNull():
                self._set_message(T("compose_image_error"))
            else:
                self._insert_image(image)
        self._body.setFocus()

    def _insert_image(self, image: QImage, width: int = _IMAGE_DEFAULT_WIDTH):
        if image.width() > _IMAGE_MAX_WIDTH:
            image = image.scaledToWidth(_IMAGE_MAX_WIDTH, Qt.SmoothTransformation)
        name = f"img{len(self._images) + 1}.{secrets.token_hex(4)}"
        self._images[name] = _encode_image(image)
        self._body.document().addResource(QTextDocument.ImageResource, QUrl(name), image)
        fmt = QTextImageFormat()
        fmt.setName(name)
        self._set_image_width(fmt, min(width, image.width()), image.size())
        self._body.textCursor().insertImage(fmt)

    @staticmethod
    def _set_image_width(fmt: QTextImageFormat, width: int, natural):
        fmt.setWidth(width)
        fmt.setHeight(round(natural.height() * width / natural.width()))

    def _body_menu_items(self, pos) -> list:
        spelling = self._spell_menu_items(pos)
        images = self._image_menu_items(pos)
        return spelling + ([None] if spelling and images else []) + images

    def _spell_menu_items(self, pos) -> list:
        if not self._spell.ready:
            return []
        cursor = self._body.cursorForPosition(self._body.viewport().mapFrom(self._body, pos))
        block = cursor.block()
        following = block.next()
        if is_skipped_line(block.text(), following.text() if following.isValid() else ""):
            return []
        found = word_at(block.text(), cursor.positionInBlock())
        if found is None or self._spell.is_correct(found[2]):
            return []
        start, end, word = found
        first = block.position() + start
        last = block.position() + end

        def replace(text: str):
            target = QTextCursor(self._body.document())
            target.setPosition(first)
            target.setPosition(last, QTextCursor.KeepAnchor)
            target.insertText(text, target.charFormat())

        items = [("", DARK["accent"], text, lambda t=text: replace(t)) for text in self._spell.suggestions(word)]
        items.append((FIF.CLOSE, DARK["accent"], T("spell_ignore"), lambda: self._spell.ignore_word(word)))
        items.append((FIF.ADD, DARK["accent"], T("spell_add"), lambda: self._spell.add_word(word)))
        return items

    def _image_menu_items(self, pos) -> list:
        found = self._body.image_at(pos)
        if found is None:
            return []
        index, fmt = found
        natural = self._body.natural_size(fmt.name())
        items = []
        if natural is not None:
            sizes = [(T(key), width) for key, width in _IMAGE_SIZES if width < natural.width()]
            sizes.append((T("img_size_original"), natural.width()))
            for label, width in sizes:
                current = round(fmt.width()) == width
                items.append((FIF.ACCEPT if current else "", DARK["accent"], label,
                              lambda _w=width: self._resize_image(index, _w)))
        items.append((FIF.FOLDER, DARK["accent"], T("img_replace"), lambda: self._replace_image(index, fmt)))
        items.append((FIF.DELETE, DARK["red"], T("img_remove"), lambda: self._remove_image(index)))
        return items

    def _image_cursor(self, index: int) -> QTextCursor:
        cursor = QTextCursor(self._body.document())
        cursor.setPosition(index)
        cursor.setPosition(index + 1, QTextCursor.KeepAnchor)
        return cursor

    def _resize_image(self, index: int, width: int):
        cursor = self._image_cursor(index)
        fmt = cursor.charFormat().toImageFormat()
        natural = self._body.natural_size(fmt.name())
        if natural is None:
            return
        self._set_image_width(fmt, width, natural)
        cursor.setCharFormat(fmt)

    def _remove_image(self, index: int):
        self._image_cursor(index).removeSelectedText()

    def _replace_image(self, index: int, old: QTextImageFormat):
        with quiet_faulthandler():
            path, _filter = QFileDialog.getOpenFileName(self, T("img_replace"), "", T("compose_image_filter"))
        if not path:
            return
        image = QImage(path)
        if image.isNull():
            self._set_message(T("compose_image_error"))
            return
        cursor = self._image_cursor(index)
        cursor.removeSelectedText()
        self._body.setTextCursor(cursor)
        self._insert_image(image, round(old.width()) or _IMAGE_DEFAULT_WIDTH)

    def _refresh_attachments(self):
        while self._att_lay.count():
            item = self._att_lay.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        for path in self._attachments:
            row = _AttachmentRow(path)
            row.remove_requested.connect(self._remove_file)
            self._att_lay.addWidget(row)
        if self._attachments:
            # counted by hand: the layout's own size is not up to date yet right after rows were swapped
            row_h = row.sizeHint().height()
            shown = min(len(self._attachments), _ATTACHMENT_ROWS_SHOWN)
            self._att_scroll.setFixedHeight(6 + shown * row_h + (shown - 1) * 3)
        self._att_scroll.setVisible(bool(self._attachments))

    def _add_files(self):
        with quiet_faulthandler():
            paths, _filter = QFileDialog.getOpenFileNames(self, T("compose_attach"))
        self._attach_paths(paths)

    def _attach_paths(self, paths: list):
        acc = accounts.get_account(self._acct_email)
        limited = acc is not None and acc.smtp_host.lower() in _STRICT_SMTP_HOSTS
        total = sum(_file_size(p) for p in self._attachments)
        for path in paths:
            if path in self._attachments:
                continue
            total += _file_size(path)
            if limited and total > _MAX_ATTACHMENTS_BYTES:
                self._set_message(T("compose_err_size", mb=_MAX_ATTACHMENTS_BYTES // (1024 * 1024)))
                break
            self._attachments.append(path)
            self._set_message("", error=False)
        self._refresh_attachments()

    def _remove_file(self, path: str):
        if path in self._attachments:
            self._attachments.remove(path)
        self._refresh_attachments()

    def _is_dirty(self) -> bool:
        return self._state() != self._initial

    def has_unsent(self) -> bool:
        """A message that was written (or failed to go) and is neither on its way nor saved as a draft."""
        return self._worker is None and not self._undo_left and self._is_dirty()

    def _fill(self, to: str, subject: str, body: str, title: str, reply_ids=("", ""), cc: str = "",
              draft_ref=None, html: str = "", bcc: str = ""):
        self._apply_saved_font()
        self.set_title(title)
        self._to.setText(to)
        self._show_recipient(True)
        self._cc.setText(cc)
        self._bcc.setText(bcc)
        self._draft_ref = draft_ref
        self._subject.setText(subject)
        if html:
            self._body.setHtml(html)
        else:
            self._body.setPlainText(body)
        self._body.setCurrentCharFormat(QTextCharFormat())
        self._set_cc_visible(bool(cc))
        self._set_bcc_visible(bool(bcc))
        self._reply_ids = reply_ids
        self._attachments = []
        self._unresolved = set()
        self._fwd = None
        self._fwd_note.setVisible(False)
        self._images = {}
        self._refresh_attachments()
        self._initial = self._state()
        self._msg.setText("")
        if to:
            self._body.setFocus()
            cursor = self._body.textCursor()
            cursor.movePosition(cursor.MoveOperation.Start)
            self._body.setTextCursor(cursor)
        else:
            self._to.setFocus()

    def _show_from(self):
        """Shows the sender; with a drop-down arrow and a hand cursor when it can be changed."""
        choose = self._can_choose_from and len(accounts.load_accounts()) > 1
        self._from_value.set_text(self._acct_email)
        self._from_value.set_choosable(choose)
        attach_fluent_tip(self._from_value, T("compose_from_choose") if choose else "")
        acc = accounts.get_account(self._acct_email)
        self._from_avatar.set_pixmap(avatar_pixmap(
            (acc.name if acc and acc.name else self._acct_email), self._acct_email,
            photo_pixmap(account_photo(self._acct_email), _AVATAR_SMALL * 2), _AVATAR_SMALL))
        self._from_avatar.set_clickable(choose)
        tip = f"{T('compose_h_from')}: {self._acct_email}"
        attach_fluent_tip(self._from_avatar, f"{tip}\n{T('compose_from_choose')}" if choose else tip)

    def _choose_from(self):
        if self._worker is not None or self._undo_left:
            return
        items = [(FIF.ACCEPT if a.email.lower() == self._acct_email.lower() else "", DARK["accent"], a.email,
                  lambda e=a.email: self._set_from(e)) for a in accounts.load_accounts()]
        menu = HOTSContextMenu(self._from_value, items)
        self._from_menu = menu
        menu.popup(self._from_value.mapToGlobal(self._from_value.rect().bottomLeft()))

    def _set_from(self, email: str):
        if email.lower() == self._acct_email.lower():
            return
        clean = not self._is_dirty()
        old = self._signature()
        self._acct_email = email
        self._load_contacts()
        new = self._signature()
        if old and self._swap_signature(old, new):
            pass
        elif new and not self._body.toPlainText().strip():
            self._body.setPlainText("\n\n" + f"-- \n{new}")
        if clean:
            self._initial = self._state()
        self._show_from()

    def _swap_signature(self, old: str, new: str) -> bool:
        """Replaces the signature block in place, so the formatting and images of the message stay intact."""
        lines = ["-- "] + old.split("\n")
        block = self._body.document().begin()
        while block.isValid():
            probe, last = block, None
            for line in lines:
                if not probe.isValid() or probe.text() != line:
                    break
                last, probe = probe, probe.next()
            else:
                cursor = QTextCursor(block)
                cursor.setPosition(block.position())
                cursor.setPosition(last.position() + last.length() - 1, QTextCursor.MoveMode.KeepAnchor)
                cursor.beginEditBlock()
                if new:
                    cursor.insertText(f"-- \n{new}")
                else:
                    cursor.removeSelectedText()
                cursor.endEditBlock()
                return True
            block = block.next()
        return False

    def _signature(self) -> str:
        acc = accounts.get_account(self._acct_email)
        return acc.signature.strip("\n") if acc and acc.signature.strip() else ""

    def start(self, mode: str, row=None, body=None, folder: str = "", own_email: str = "", to: str = "",
              subject: str = "", text: str = "", cc: str = "", bcc: str = ""):
        if self._worker is not None:
            return
        if self._is_dirty() and not HOTSDialog.ask(self, T("mail_new"), T("compose_replace_msg")):
            return
        if mode == "new" and not (subject or text):
            last = str(load_settings().get("last_sender", ""))
            if last and accounts.get_account(last) is not None:
                own_email = accounts.get_account(last).email
        self._acct_email = own_email
        self._load_contacts()
        self._can_choose_from = mode in ("new", "forward")
        self._show_from()
        sig = self._signature()
        prefix = "\n\n" + (f"-- \n{sig}\n\n" if sig else "")
        if mode == "new" or row is None:
            self._fill(to, subject, text or (prefix.rstrip("\n") if sig else ""), T("mail_new"), cc=cc, bcc=bcc)
            return

        if mode == "draft":
            if body is not None and json.loads(body["attachments"] or "[]") and not HOTSDialog.ask(
                    self, T("folder_drafts"), T("compose_draft_attachments_warn")):
                return
            ours = body is not None and 'name="qrichtext"' in body["html"]
            self._fill(body["to_addrs"] if body is not None else "", row["subject"], _plain(body),
                       T("folder_drafts"), cc=body["cc_addrs"] if body is not None else "",
                       bcc=body["bcc_addrs"] if body is not None else "",
                       draft_ref=(folder, row["uid"]), html=body["html"] if ours else "")
            return

        loc = QLocale(current_lang())
        when = loc.toString(QDateTime.fromSecsSinceEpoch(row["date_ts"]), "d MMMM yyyy, HH:mm") if row["date_ts"] else ""
        original = _plain(body)
        if mode in ("reply", "reply_all"):
            ids = (body["message_id"], body["refs"]) if body is not None else ("", "")
            header = T("compose_quote_header", date=when, sender=row["sender"])
            text = f"{prefix}{header}\n{_quote(original)}\n"
            if mode == "reply_all":
                to, cc = _reply_all_recipients(row, body, own_email)
                self._fill(to, _prefixed(row["subject"], "Re:"), text, T("mail_reply_all"), ids, cc)
            else:
                reply_to = (body["reply_to"] if body is not None else "") or row["address"]
                self._fill(reply_to, _prefixed(row["subject"], "Re:"), text, T("mail_reply"), ids)
        else:
            head = [
                T("compose_fwd_header"),
                f"{T('compose_h_from')}: {row['sender']} <{row['address']}>",
                f"{T('compose_h_date')}: {when}",
                f"{T('compose_h_subject')}: {row['subject']}",
            ]
            if body is not None and body["html"]:
                self._fill("", _prefixed(row["subject"], "Fwd:"), prefix.rstrip("\n") if sig else "", T("mail_forward"))
                self._fwd = {"head": head, "html": body["html"], "text": original}
                self._fwd_note.setVisible(True)
            else:
                self._fill("", _prefixed(row["subject"], "Fwd:"), prefix + "\n".join(head + ["", original]), T("mail_forward"))

    def _set_message(self, text: str, error: bool = True):
        color = "#ff6060" if error else DARK["fg2"]
        self._msg.setStyleSheet(f"color: {color}; font-size: 8pt; background: transparent;")
        self._msg.setText(text)

    def _context(self, need_recipient: bool):
        acc = accounts.get_account(self._acct_email)
        password = accounts.get_password(acc.email) if acc else ""
        if acc is None or not password:
            self._set_message(T("compose_err_account"))
            return None
        to = _addresses(self._to.text())
        cc = _addresses(self._cc.text())
        bcc = _addresses(self._bcc.text())
        if to is None or cc is None or bcc is None or (need_recipient and not (to or cc or bcc)):
            self._set_message(T("compose_err_to"))
            return None
        return acc, password, to, cc, bcc

    def _set_busy(self, busy: bool):
        self._send_btn.setEnabled(not busy)
        self._draft_btn.setEnabled(not busy)
        if busy:
            self.begin_busy()
        else:
            self.end_busy()

    def _start_job(self, job: str, fn, args: tuple):
        self._job = job
        self._set_busy(True)
        self._worker = _Job(fn, args, self)
        self._worker.done.connect(self._on_done)
        self._worker.finished.connect(self._on_worker_finished)
        register_qthread(self._worker)
        self._worker.start()

    def _send(self):
        if self._undo_left:
            self._end_undo()
            self._set_message("")
            return
        if self._worker is not None:
            return
        delay = undo_send_seconds(load_settings())
        if delay and self._context(need_recipient=True) is not None:
            self._undo_left = delay
            self._show_undo()
            self._undo_timer.start()
            return
        self._dispatch_send()

    def _show_undo(self):
        self._send_btn.set_label(T("compose_undo", n=self._undo_left))
        self._send_btn.fit_to_content(min_width=110)
        self._draft_btn.setEnabled(False)
        self._set_message(T("compose_undo_hint"), error=False)

    def _undo_tick(self):
        self._undo_left -= 1
        if self._undo_left > 0:
            self._show_undo()
        else:
            self.flush_pending_send()

    def _end_undo(self):
        self._undo_timer.stop()
        self._undo_left = 0
        self._send_btn.set_label(T("compose_send"))
        self._send_btn.fit_to_content(min_width=110)
        self._draft_btn.setEnabled(True)

    def flush_pending_send(self):
        if self._undo_left:
            self._end_undo()
            self._dispatch_send()

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(_SPELL_START_DELAY_MS, self._start_spell)

    def _start_spell(self):
        if self.isVisible():
            self._spell.set_active(True)

    def hideEvent(self, event):
        super().hideEvent(event)
        self._spell.set_active(False)
        self.flush_pending_send()

    def _dispatch_send(self):
        if self._worker is not None:
            return
        ctx = self._context(need_recipient=True)
        if ctx is None:
            return
        acc, password, to, cc, bcc = ctx
        self._set_message(T("compose_sending"), error=False)
        conn = db.connect(self._acct_email)
        try:
            sent_folder = db.folder_by_role(conn, "sent") or ""
        finally:
            conn.close()
        self._start_job("send", _do_send, (
            acc, password, to, cc, bcc, self._subject.text().strip(), self._mail_text(),
            self._reply_ids[0], self._reply_ids[1], sent_folder, list(self._attachments), self._draft_ref,
            *self._mail_html(link=True), self._unresolved))

    def _save_draft(self):
        if self._worker is not None:
            return
        ctx = self._context(need_recipient=False)
        if ctx is None:
            return
        acc, password, to, cc, bcc = ctx
        conn = db.connect(self._acct_email)
        try:
            folder = db.folder_by_role(conn, "drafts")
        finally:
            conn.close()
        if not folder:
            self._set_message(T("compose_err_drafts"))
            return
        self._set_message(T("compose_sending"), error=False)
        self._start_job("draft", _do_save_draft, (
            acc, password, folder, to, cc, bcc, self._subject.text().strip(), self._mail_text(),
            self._reply_ids[0], self._reply_ids[1], list(self._attachments), self._draft_ref, *self._mail_html()))

    def _on_worker_finished(self):
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.deleteLater()

    def _on_done(self, error: str):
        if is_shutting_down():
            return
        self._set_busy(False)
        job = self._job
        self.sent_notice = ""
        if error.startswith(accounts.PARTIAL):      # it was sent, just not to everybody: not a failure
            self.sent_notice = T("compose_sent_partial", addresses=error[len(accounts.PARTIAL):])
            error = ""
        if error:
            key = "compose_draft_failed" if job == "draft" else "compose_send_failed"
            self._set_message(T(key, error=friendly(error, sep=" ")))
            if job != "draft" and not self.isVisible():
                self.send_failed.emit()         # the person left this page meanwhile and would never see the error
            return
        if self._draft_ref:
            conn = db.connect(self._acct_email)
            try:
                db.delete_message(conn, self._draft_ref[0], self._draft_ref[1])
            finally:
                conn.close()
        if job != "draft":
            fresh = load_settings()
            fresh["last_sender"] = self._acct_email
            save_settings(fresh)
        self._fill("", "", "", T("mail_new"))
        (self.draft_saved if job == "draft" else self.sent).emit()

    def take_sent_notice(self) -> str:
        notice, self.sent_notice = self.sent_notice, ""
        return notice

    def _discard(self):
        if self._worker is not None:
            return
        if self._undo_left:
            self._end_undo()
            self._set_message("")
        if self._is_dirty() and not HOTSDialog.ask(self, T("compose_discard"), T("compose_discard_msg")):
            return
        self._fill("", "", "", T("mail_new"))
        self.closed.emit()
