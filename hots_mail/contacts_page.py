import csv
import io
import re

from PySide6.QtCore import QDateTime, QLocale, QRectF, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPlainTextEdit, QScrollArea, QStackedWidget, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from . import accounts, db, google_contacts, sender_icons
from .bg_tasks import is_shutting_down, register_qthread, start_bg_thread
from .contact_photo import PhotoAvatar, account_photo, paint_avatar, photo_pixmap
from .constants import DARK
from .folders import INBOX
from .dialogs.account_page import _field, _label
from .i18n import T, current_lang
from . import log as _log
from .icons import FIF
from .nav_rail import _css_color
from .ui_parts import TransparentToolButton, list_card_colors
from .widgets_qt import (
    HOTSButton, HOTSContextMenu, HOTSDialog, HOTSPage, HOTSSwitch, attach_fluent_tip, attach_text_edit_context_menu,
    SmoothWheel, attach_label_context_menu, colored_svg_icon, quiet_faulthandler,
)


_ADDRESS = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")
_HEADERS = {
    "full": {"name", "display name", "full name", "nazwa", "imię i nazwisko", "nom", "nombre"},
    "first": {"first name", "given name", "imię", "prénom", "vorname", "nombre de pila"},
    "last": {"last name", "family name", "nazwisko", "nom de famille", "nachname", "apellido"},
    "phone": {"phone", "telefon", "phone 1 - value", "mobile", "mobile phone", "primary phone", "téléphone", "teléfono"},
    "company": {"company", "firma", "organization", "organization 1 - name", "organization name", "entreprise", "empresa"},
    "note": {"note", "notes", "notatka", "notatki", "comment", "comments", "remarque", "notiz", "nota"},
}


def _decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1250"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def parse_contacts(text: str) -> list:
    first = text.splitlines()[0] if text.strip() else ""
    delimiter = max(",;\t", key=first.count)
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delimiter) if any(c.strip() for c in r)]
    header = [c.strip().lower() for c in rows[0]] if rows and not any("@" in c for c in rows[0]) else []
    columns = {key: [i for i, h in enumerate(header) if h in names] for key, names in _HEADERS.items()}
    name_cols = columns["full"] or columns["first"] + columns["last"]

    def cell(row, indexes):
        return " ".join(row[i].strip() for i in indexes[:1] if i < len(row) and row[i].strip())

    found = {}
    for row in rows[1 if header else 0:]:
        address = next((c.strip() for c in row if _ADDRESS.match(c.strip())), "")
        if not address:
            continue
        if name_cols:
            name = " ".join(row[i].strip() for i in name_cols if i < len(row) and row[i].strip())
        else:
            name = next((c.strip() for c in row if c.strip() and c.strip() != address), "")
        found.setdefault(address.lower(), {
            "name": name, "address": address, "phone": cell(row, columns["phone"]),
            "company": cell(row, columns["company"]), "note": cell(row, columns["note"])})
    return list(found.values())


class ContactEditDialog(HOTSDialog):
    def __init__(self, parent, address: str = "", details: dict = None):
        details = details or {}
        editing = bool(address)
        super().__init__(parent, T("contacts_edit_title") if editing else T("contacts_add"), min_width=440, min_height=560)
        self._photo = None
        self._photo_data = details.get("photo") or None
        cl = self.body_layout
        cl.setContentsMargins(20, 14, 20, 14)
        cl.setSpacing(6)

        self._avatar = PhotoAvatar(88, presets=True)
        self._avatar.changed.connect(self._set_photo)
        cl.addWidget(self._avatar, 0, Qt.AlignHCenter)
        cl.addSpacing(6)

        cl.addWidget(_label(T("contacts_name")))
        self._name = _field()
        self._name.setText(details.get("name", ""))
        self._name.textChanged.connect(self._refresh_avatar)
        cl.addWidget(self._name)
        cl.addWidget(_label(T("contacts_address")))
        self._address = _field()
        self._address.setText(address)
        self._address.setEnabled(not editing)
        self._address.textChanged.connect(self._refresh_avatar)
        cl.addWidget(self._address)
        cl.addWidget(_label(T("contacts_phone")))
        self._phone = _field()
        self._phone.setText(details.get("phone", ""))
        cl.addWidget(self._phone)
        cl.addWidget(_label(T("contacts_company")))
        self._company = _field()
        self._company.setText(details.get("company", ""))
        cl.addWidget(self._company)
        cl.addWidget(_label(T("contacts_note")))
        self._note = QPlainTextEdit()
        self._note.setPlainText(details.get("note", ""))
        self._note.setFixedHeight(72)
        self._note.setStyleSheet(
            f"QPlainTextEdit {{ background-color: {DARK['indicator_bg']}; color: {DARK['fg']}; "
            f"border: 1px solid {DARK['border']}; border-radius: 4px; padding: 4px 6px; }}"
            f"QPlainTextEdit:focus {{ border: 1px solid {DARK['accent']}; }}")
        attach_text_edit_context_menu(self._note)
        cl.addWidget(self._note)

        self._error = QLabel(T("contacts_bad_address"))
        self._error.setStyleSheet(f"color: {DARK['red']}; font-size: 9pt; background: transparent;")
        self._error.setVisible(False)
        cl.addWidget(self._error)
        cl.addStretch(1)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        ok = HOTSButton(FIF.ACCEPT, "#ffffff", T("btn_ok"), accent=True)
        ok.fit_to_content(min_width=110)
        ok.clicked.connect(self._accept)
        row.addWidget(ok)
        cancel = HOTSButton(FIF.CLOSE, DARK["red"], T("btn_cancel"))
        cancel.fit_to_content(min_width=110)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        row.addStretch(1)
        cl.addLayout(row)

        self.resize(460, 600)
        self.center_on_parent()
        self._refresh_avatar()
        (self._name if editing else self._address).setFocus()

    def _refresh_avatar(self):
        self._avatar.set_contact(self._name.text().strip(), self._address.text().strip(), photo_pixmap(self._photo_data))

    def _set_photo(self, data: bytes):
        self._photo = data
        self._photo_data = data or None
        self._refresh_avatar()

    def _accept(self):
        address = self._address.text().strip()
        if not _ADDRESS.match(address):
            self._error.setVisible(True)
            return
        self.accept()

    def address(self) -> str:
        return self._address.text().strip()

    def values(self) -> dict:
        return {"name": self._name.text(), "phone": self._phone.text(), "company": self._company.text(),
                "note": self._note.toPlainText(), "photo": self._photo}


class _DeleteDialog(HOTSDialog):
    def __init__(self, parent, title: str, message: str):
        super().__init__(parent, title, min_width=460, min_height=190)
        cl = self.body_layout
        cl.setContentsMargins(24, 18, 24, 14)
        cl.setSpacing(14)
        msg = QLabel(message)
        msg.setWordWrap(True)
        msg.setAlignment(Qt.AlignCenter)
        msg.setStyleSheet(f"color: {DARK['fg']}; background: transparent;")
        cl.addWidget(msg)
        self._mails = HOTSSwitch(T("contacts_delete_mails"), font_pt=9, spacing=10)
        cl.addWidget(self._mails, 0, Qt.AlignHCenter)
        cl.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        yes = HOTSButton(FIF.ACCEPT, "#4ec94e", T("btn_ok"), accent=True)
        yes.fit_to_content(min_width=90)
        yes.clicked.connect(self.accept)
        row.addWidget(yes)
        no = HOTSButton(FIF.CLOSE, DARK["red"], T("btn_cancel"))
        no.fit_to_content(min_width=90)
        no.clicked.connect(self.reject)
        row.addWidget(no)
        row.addStretch(1)
        cl.addLayout(row)
        self.adjustSize()
        self.center_on_parent()

    def with_messages(self) -> bool:
        return self._mails.isChecked()


class _RowDelegate(QStyledItemDelegate):
    HEADER = Qt.UserRole + 1

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hover, self._selected, self._selected_edge = list_card_colors()

    def sizeHint(self, option, index):
        return QSize(0, 30 if index.data(self.HEADER) else 54)

    def paint(self, painter, option, index):
        painter.save()
        rect = option.rect
        if index.data(self.HEADER):
            font = QFont(option.font)
            font.setBold(True)
            font.setPointSizeF(10)
            painter.setFont(font)
            painter.setPen(_css_color(DARK["accent"]))
            painter.drawText(rect.adjusted(16, 6, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, index.data(Qt.DisplayRole))
            painter.restore()
            return
        name, address = index.data(Qt.UserRole)
        from PySide6.QtWidgets import QStyle
        card = rect.adjusted(8, 2, -8, -2)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        if option.state & QStyle.State_Selected:
            painter.setBrush(self._selected)
            painter.setPen(QPen(self._selected_edge, 1))
            painter.drawRoundedRect(card.adjusted(0, 0, -1, -1), 10, 10)
        elif option.state & QStyle.State_MouseOver:
            painter.setBrush(self._hover)
            painter.drawRoundedRect(card, 10, 10)
        paint_avatar(painter, QRectF(rect.left() + 20, rect.top() + 9, 36, 36), name, address, index.data(Qt.UserRole + 2))
        text_left = rect.left() + 68
        width = rect.width() - 68 - 14
        top = QFont(option.font)
        top.setPointSizeF(10)
        top.setBold(bool(name))
        painter.setFont(top)
        painter.setPen(_css_color(DARK["fg"]))
        title = name or address
        painter.drawText(text_left, rect.top() + 8, width, 20, Qt.AlignLeft | Qt.AlignVCenter,
                         QFontMetrics(top).elidedText(title, Qt.ElideRight, width))
        if name:
            sub = QFont(option.font)
            sub.setPointSizeF(9)
            painter.setFont(sub)
            painter.setPen(_css_color(DARK["fg2"]))
            painter.drawText(text_left, rect.top() + 28, width, 18, Qt.AlignLeft | Qt.AlignVCenter,
                             QFontMetrics(sub).elidedText(address, Qt.ElideRight, width))
        painter.restore()


def _shrinkable(label: QLabel) -> QLabel:
    """A wrapped label asks for the width of its longest word, and one long word (a name, an address, a link)
    would then push the whole card wider than the window and the buttons out of it. With a minimum of one pixel
    the label takes what the card gives it."""
    label.setMinimumWidth(1)
    return label


def _card() -> QFrame:
    card = QFrame()
    card.setObjectName("contactsCard")
    card.setStyleSheet(
        f"#contactsCard {{ background: {DARK['indicator_bg']}; border: 1px solid {DARK['border']}; border-radius: 10px; }}")
    return card


class ContactsPage(HOTSPage):
    compose_to = Signal(str)
    show_messages = Signal(str)
    delete_messages = Signal(list)
    _loaded = Signal(int, object)

    def __init__(self, parent=None):
        super().__init__("contactsInterface", FIF.CONTACTS, T("contacts_title"), parent)
        self._all: list = []
        self._load_gen = 0
        self._applied_gen = 0
        self._stamp = None
        self._loaded.connect(self._apply_loaded)
        self._details: dict = {}
        self._pixmaps: dict = {}
        self._trusted: set = set()
        self._known: set = set()        # added contacts + our own addresses; everyone else is "unknown"
        self._unknown_open = False
        self._google_worker = None
        self._build()

    def _action_button(self, icon, color, key, handler):
        btn = HOTSButton(icon, color, T(key))
        btn.fit_to_content(min_width=110)
        btn.clicked.connect(handler)
        return btn

    @staticmethod
    def _square_button(icon, color, key, handler):
        btn = HOTSButton(icon, color, "")
        btn.setFixedWidth(42)
        attach_fluent_tip(btn, T(key))
        btn.clicked.connect(handler)
        return btn

    @staticmethod
    def _icon_button(icon, color, key, handler):
        btn = TransparentToolButton()
        btn.setFixedSize(30, 30)
        btn.setIconSize(QSize(16, 16))
        btn.setIcon(colored_svg_icon(icon, QColor(color), sizes=(16,)))
        attach_fluent_tip(btn, T(key))
        btn.clicked.connect(handler)
        return btn

    def _build(self):
        body = QHBoxLayout()
        body.setSpacing(14)
        body.addWidget(self._build_list_card(), 0)
        body.addWidget(self._build_detail_card(), 1)
        self.content_layout.addLayout(body, 1)
        self._on_selection()

    def _build_list_card(self) -> QFrame:
        card = _card()
        card.setFixedWidth(400)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        self._search = _field(T("contacts_search"))
        # the list is rebuilt item by item, so wait until the typing pauses (thousands of contacts lag otherwise)
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(150)
        self._filter_timer.timeout.connect(lambda: self._filter(self._search.text()))
        self._search.textChanged.connect(lambda _text: self._filter_timer.start())
        top.addWidget(self._search, 1)
        lay.addLayout(top)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        add = HOTSButton(FIF.ADD, DARK["accent"], T("contacts_add"))
        add.setMinimumWidth(150)
        add.clicked.connect(self._add)
        tools.addWidget(add, 1)
        self._csv_btn = HOTSButton(FIF.DOCUMENT, DARK["accent"], T("contacts_csv"))
        self._csv_btn.setMinimumWidth(150)
        self._csv_btn.clicked.connect(self._open_csv_menu)
        tools.addWidget(self._csv_btn, 1)
        lay.addLayout(tools)

        self._list = QListWidget()
        self._list.setFrameShape(QFrame.NoFrame)
        self._list.setMouseTracking(True)
        self._list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self._list.setItemDelegate(_RowDelegate(self._list))
        self._list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self._list.verticalScrollBar().setSingleStep(18)
        SmoothWheel(self._list, step_px=18)
        self._list.setStyleSheet("QListWidget { background: transparent; border: none; outline: 0; }")
        self._list.itemSelectionChanged.connect(self._on_selection)
        self._list.itemDoubleClicked.connect(lambda _i: self._write())
        lay.addWidget(self._list, 1)

        self._unknown_btn = HOTSButton(FIF.PERSON, DARK["accent"], T("contacts_show_unknown"))
        self._unknown_btn.clicked.connect(self._toggle_unknown)
        lay.addWidget(self._unknown_btn)

        self._bulk_bar = QWidget()
        bar = QHBoxLayout(self._bulk_bar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(8)
        self._select_all_btn = HOTSButton(FIF.ACCEPT, DARK["accent"], T("contacts_select_all"))
        self._select_all_btn.setMinimumWidth(150)
        self._select_all_btn.clicked.connect(self._toggle_select_all)
        bar.addWidget(self._select_all_btn, 1)
        self._delete_btn = HOTSButton(FIF.DELETE, DARK["red"], T("contacts_delete"))
        self._delete_btn.setMinimumWidth(150)
        self._delete_btn.clicked.connect(self._delete)
        bar.addWidget(self._delete_btn, 1)
        lay.addWidget(self._bulk_bar)

        self._info = QLabel()
        self._info.setWordWrap(True)
        self._info.setStyleSheet(f"color: {DARK['fg2']}; font-size: 9pt; background: transparent; padding: 0 6px;")
        lay.addWidget(self._info)
        return card

    def _build_detail_card(self) -> QFrame:
        card = _card()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(24, 22, 24, 20)
        self._stack = QStackedWidget()
        self._stack.setStyleSheet("background: transparent;")
        lay.addWidget(self._stack)

        placeholder = QLabel(T("contacts_pick"))
        placeholder.setAlignment(Qt.AlignCenter)
        placeholder.setWordWrap(True)
        placeholder.setStyleSheet(f"color: {DARK['fg2']}; font-size: 10pt; background: transparent;")
        self._stack.addWidget(placeholder)

        single = QWidget()
        sl = QVBoxLayout(single)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        head = QHBoxLayout()
        head.setSpacing(18)
        self._avatar = PhotoAvatar(80, presets=True)
        self._avatar.changed.connect(self._photo_changed)
        head.addWidget(self._avatar, 0, Qt.AlignTop)
        names = QVBoxLayout()
        names.setSpacing(4)
        self._name_lbl = _shrinkable(QLabel())
        self._name_lbl.setWordWrap(True)
        self._name_lbl.setStyleSheet(f"color: {DARK['fg']}; font-size: 12pt; font-weight: 600; background: transparent;")
        self._address_lbl = _shrinkable(QLabel())
        self._address_lbl.setWordWrap(True)
        attach_label_context_menu(self._address_lbl)
        self._address_lbl.setStyleSheet(f"color: {DARK['accent']}; font-size: 10pt; background: transparent;")
        names.addStretch(1)
        names.addWidget(self._name_lbl)
        names.addWidget(self._address_lbl)
        names.addStretch(1)
        head.addLayout(names, 1)
        corner = QHBoxLayout()
        corner.setSpacing(2)
        corner.addWidget(self._icon_button(FIF.EDIT, DARK["accent"], "contacts_edit", self._edit))
        corner.addWidget(self._icon_button(FIF.DELETE, DARK["red"], "contacts_delete", self._delete))
        head.addLayout(corner)
        head.setAlignment(corner, Qt.AlignTop)
        sl.addLayout(head)
        sl.addSpacing(14)

        actions = QVBoxLayout()
        actions.setSpacing(8)
        self._write_btn = self._action_button(FIF.MAIL, DARK["accent"], "contacts_write", self._write)
        self._messages_btn = self._action_button(FIF.MAIL_MULTIPLE, DARK["accent"], "contacts_messages",
                                                 self._show_messages)
        self._trust_btn = self._square_button(FIF.ADD, DARK["accent"], "contacts_trust", lambda: self._set_trusted(True))
        self._untrust_btn = self._square_button(FIF.CLOSE, DARK["fg2"], "contacts_untrust", lambda: self._set_trusted(False))
        row = QHBoxLayout()
        row.setSpacing(8)
        for btn in (self._write_btn, self._messages_btn, self._trust_btn, self._untrust_btn):
            row.addWidget(btn)
        row.addStretch(1)
        actions.addLayout(row)
        sl.addLayout(actions)
        sl.addSpacing(16)

        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background: {DARK['border_soft2']}; border: none;")
        sl.addWidget(line)
        sl.addSpacing(12)

        info = QGridLayout()
        info.setHorizontalSpacing(16)
        info.setVerticalSpacing(8)
        info.setColumnStretch(1, 1)
        self._info_rows = {}
        for row, key in enumerate(("phone", "company", "note")):
            title = QLabel(T(f"contacts_{key}"))
            title.setStyleSheet(f"color: {DARK['fg2']}; font-size: 9pt; background: transparent;")
            value = _shrinkable(QLabel())
            value.setWordWrap(True)
            attach_label_context_menu(value)
            value.setStyleSheet(f"color: {DARK['fg']}; font-size: 10pt; background: transparent;")
            info.addWidget(title, row, 0, Qt.AlignTop)
            info.addWidget(value, row, 1)
            self._info_rows[key] = (title, value)
        sl.addLayout(info)
        self._info_gap = QWidget()
        self._info_gap.setFixedHeight(16)
        sl.addWidget(self._info_gap)

        self._count_lbl = QLabel()
        self._count_lbl.setStyleSheet(f"color: {DARK['fg2']}; font-size: 9pt; background: transparent;")
        sl.addWidget(self._count_lbl)
        sl.addSpacing(10)
        self._recent_title = QLabel(T("contacts_recent"))
        self._recent_title.setStyleSheet(f"color: {DARK['accent']}; font-size: 10pt; font-weight: 600; background: transparent;")
        sl.addWidget(self._recent_title)
        sl.addSpacing(6)
        self._recent_lbl = _shrinkable(QLabel())
        self._recent_lbl.setWordWrap(True)
        self._recent_lbl.setTextFormat(Qt.RichText)
        self._recent_lbl.setStyleSheet(f"color: {DARK['fg']}; font-size: 9.5pt; background: transparent;")
        sl.addWidget(self._recent_lbl)
        sl.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        SmoothWheel(scroll)
        single.setStyleSheet("background: transparent;")
        scroll.setWidget(single)
        self._stack.addWidget(scroll)

        multi = QWidget()
        ml = QVBoxLayout(multi)
        ml.setSpacing(16)
        ml.addStretch(1)
        self._multi_lbl = QLabel()
        self._multi_lbl.setAlignment(Qt.AlignCenter)
        self._multi_lbl.setStyleSheet(f"color: {DARK['fg']}; font-size: 12pt; background: transparent;")
        ml.addWidget(self._multi_lbl)
        self._trust_multi = self._action_button(FIF.ADD, DARK["accent"], "contacts_trust",
                                                lambda: self._set_trusted(True))
        self._untrust_multi = self._action_button(FIF.CLOSE, DARK["fg2"], "contacts_untrust",
                                                  lambda: self._set_trusted(False))
        multi_delete = self._action_button(FIF.DELETE, DARK["red"], "contacts_delete", self._delete)
        for btn in (self._trust_multi, self._untrust_multi, multi_delete):
            ml.addWidget(btn, 0, Qt.AlignHCenter)
        ml.addStretch(1)
        self._stack.addWidget(multi)
        return card

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Delete and self._list.hasFocus():
            self._delete()
        else:
            super().keyPressEvent(event)

    @staticmethod
    def _read(emails: list):
        merged = {}
        details = {}
        for email in emails:
            conn = db.connect(email)
            try:
                for name, address in db.contacts(conn, email):
                    entry = merged.setdefault(address.lower(), [name, address])
                    if name and not entry[0]:
                        entry[0] = name
                for key, fields in db.contact_details(conn).items():
                    target = details.setdefault(key, {})
                    for field, value in fields.items():
                        if value and not target.get(field):
                            target[field] = value
            finally:
                conn.close()
        return merged, details

    def refresh(self):
        self._apply(self._read([acc.email for acc in accounts.load_accounts()]))

    def reload_async(self):
        self._load_gen += 1
        start_bg_thread(self._load, self._load_gen, [acc.email for acc in accounts.load_accounts()])

    def _load(self, gen: int, emails: list):
        try:
            data = self._read(emails)
        except Exception:
            _log.get("contacts").exception("Could not read the contacts")
            return
        if not is_shutting_down():
            self._loaded.emit(gen, data)

    def _apply_loaded(self, gen: int, data):
        # An older read that finishes first is still shown (the page is not empty while a newer one runs);
        # one that finishes after a newer one is dropped.
        if gen > self._applied_gen:
            self._applied_gen = gen
            self._apply(data)

    def _apply(self, data):
        merged, details = data
        own = {acc.email.lower(): account_photo(acc.email.lower()) for acc in accounts.load_accounts()}
        stamp = (merged, details, own)
        if stamp == self._stamp:        # nothing changed since the list was built: keep it, its selection and scroll
            return
        self._stamp = stamp
        self._details = {key: dict(fields) for key, fields in details.items()}
        self._all = sorted(((n, a) for n, a in merged.values()), key=lambda c: (c[0] or c[1]).lower())
        for key, photo in own.items():
            if photo and not self._details.get(key, {}).get("photo"):
                self._details.setdefault(key, {})["photo"] = photo
        self._trusted = {key for key, d in self._details.items() if d.get("trusted")}
        self._known = self._trusted | {acc.email.lower() for acc in accounts.load_accounts()}
        self._pixmaps = {key: pix for key, d in self._details.items() if (pix := photo_pixmap(d.get("photo")))}
        self._filter(self._search.text())

    @staticmethod
    def _group(name: str, address: str) -> str:
        first = (name or address)[:1].upper()
        return first if first.isalpha() else "#"

    def _filter(self, text: str):
        needle = text.strip().lower()
        selected = set(self._selected_addresses())
        shown = [(n, a) for n, a in self._all if not needle or needle in f"{n} {a}".lower()]
        known = [c for c in shown if c[1].lower() in self._known]
        unknown = [c for c in shown if c[1].lower() not in self._known]
        everything_unknown = sum(1 for _n, a in self._all if a.lower() not in self._known)
        if not everything_unknown:
            self._unknown_open = False
        only_unknown = self._unknown_open
        self._unknown_btn.setVisible(everything_unknown > 0)
        self._bulk_bar.setVisible(only_unknown)
        self._list.blockSignals(True)
        self._list.clear()
        letter = None

        def add(name, address):
            item = QListWidgetItem(name or address)
            item.setData(Qt.UserRole, (name, address))
            item.setData(Qt.UserRole + 2, self._pixmaps.get(address.lower()))
            self._list.addItem(item)
            if address in selected:
                item.setSelected(True)

        for name, address in ([] if only_unknown else known):
            group = self._group(name, address)
            if group != letter:
                letter = group
                header = QListWidgetItem(group)
                header.setData(_RowDelegate.HEADER, True)
                header.setFlags(Qt.ItemIsEnabled)
                self._list.addItem(header)
            add(name, address)
        opened = only_unknown or bool(needle)
        self._unknown_btn.set_label(T("contacts_hide_unknown" if only_unknown else "contacts_show_unknown"))
        if unknown and opened:
            header = QListWidgetItem(f"{T('contacts_unknown')} ({len(unknown)})")
            header.setData(_RowDelegate.HEADER, True)
            header.setFlags(Qt.ItemIsEnabled)
            self._list.addItem(header)
            for name, address in unknown:
                add(name, address)
        self._list.blockSignals(False)
        total = (0 if only_unknown else len(known)) + (len(unknown) if opened else 0)
        if not self._all:
            self._info.setText(T("contacts_empty"))
        elif not shown or (only_unknown and not unknown):
            self._info.setText(T("contacts_none_found"))
        elif not known and not opened:
            self._info.setText(T("contacts_no_known"))
        else:
            self._info.setText(T("contacts_count", n=total))
        self._on_selection()

    def _toggle_unknown(self):
        self._unknown_open = not self._unknown_open
        self._filter(self._search.text())

    def _selected(self) -> list:
        return [item.data(Qt.UserRole) for item in self._list.selectedItems()]

    def _selected_addresses(self) -> list:
        return [address for _name, address in self._selected()]

    def _toggle_select_all(self):
        if self._all_selected():
            self._list.clearSelection()
        else:
            self._list.selectAll()

    def _all_selected(self) -> bool:
        total = sum(1 for i in range(self._list.count()) if not self._list.item(i).data(_RowDelegate.HEADER))
        return total > 0 and len(self._list.selectedItems()) == total

    def _on_selection(self):
        chosen = self._selected()
        self._select_all_btn.set_label(T("contacts_deselect_all" if self._all_selected() else "contacts_select_all"))
        self._delete_btn.setEnabled(bool(chosen))
        added = [a.lower() in self._trusted for _n, a in chosen]
        for btn in (self._trust_btn, self._trust_multi):
            btn.setVisible(not all(added))
        for btn in (self._untrust_btn, self._untrust_multi):
            btn.setVisible(bool(added) and all(added))
        if not chosen:
            self._stack.setCurrentIndex(0)
        elif len(chosen) == 1:
            self._show_contact(*chosen[0])
            self._stack.setCurrentIndex(1)
        else:
            self._multi_lbl.setText(T("contacts_selected", n=len(chosen)))
            self._stack.setCurrentIndex(2)

    def _history(self, address: str) -> tuple:
        """(received count, sent count, [(date_ts, subject, sent), ...] the 5 newest of both kinds)."""
        key = address.lower()
        count, sent_count, rows = 0, 0, []
        for conn in self._each_db():
            count += conn.execute("SELECT COUNT(*) FROM messages WHERE lower(address) = ? AND folder = ?",
                                  (key, INBOX)).fetchone()[0]
            rows += [(r[0], r[1], False) for r in conn.execute(
                "SELECT date_ts, subject FROM messages WHERE lower(address) = ? AND folder = ? "
                "ORDER BY date_ts DESC LIMIT 5", (key, INBOX))]
            n, sent_rows = db.sent_to(conn, key)
            sent_count += n
            rows += [(ts, subject, True) for ts, subject in sent_rows]
        rows.sort(key=lambda r: r[0] or 0, reverse=True)
        return count, sent_count, rows[:5]

    def _show_contact(self, name: str, address: str):
        details = self._details.get(address.lower(), {})
        self._avatar.set_contact(name, address, self._pixmaps.get(address.lower()))
        breakable = lambda text: re.sub(r"([@._+-])", "\\1\u200b", text)
        self._name_lbl.setText(breakable(name or address))
        self._address_lbl.setText(breakable(address) if name else "")
        shown = False
        for key, (title, value) in self._info_rows.items():
            text = details.get(key, "")
            title.setVisible(bool(text))
            value.setVisible(bool(text))
            value.setText(text)
            shown = shown or bool(text)
        self._info_gap.setVisible(shown)
        count, sent_count, rows = self._history(address)
        counts = ([T("contacts_received", n=count)] if count else []) + \
                 ([T("contacts_sent", n=sent_count)] if sent_count else [])
        self._count_lbl.setText("\n".join(counts) if counts else T("contacts_no_messages"))
        self._recent_title.setVisible(bool(rows))
        self._recent_lbl.setVisible(bool(rows))
        locale = QLocale(current_lang())
        lines = []
        for ts, subject, sent in rows:
            when = locale.toString(QDateTime.fromSecsSinceEpoch(ts), "d MMM yyyy") if ts else ""
            text = (subject or "").replace("&", "&amp;").replace("<", "&lt;")
            arrow = "&#8599; " if sent else ""
            lines.append(f'<span style="color:{DARK["fg2"]}">{when}</span> &nbsp; {arrow}{text}')
        self._recent_lbl.setText("<br>".join(lines))

    def _each_db(self):
        for acc in accounts.load_accounts():
            conn = db.connect(acc.email)
            try:
                yield conn
            finally:
                conn.close()

    def _add(self):
        dialog = ContactEditDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return
        self._save(dialog.address(), {**dialog.values(), "trusted": 1})     # added on purpose = trusted
        self.refresh()

    def _save(self, address: str, values: dict):
        self._save_many([(address, values)])

    def _save_many(self, entries: list):
        for conn in self._each_db():
            db.contact_set_many(conn, entries)
        for address, values in entries:
            if values.get("photo") is not None:
                sender_icons.set_contact_photo(address, values["photo"])

    def _photo_changed(self, data: bytes):
        chosen = self._selected()
        if len(chosen) == 1:
            self._save(chosen[0][1], {"photo": data})
            self.refresh()

    def _edit(self):
        chosen = self._selected()
        if len(chosen) != 1:
            return
        name, address = chosen[0]
        details = {"name": name, **self._details.get(address.lower(), {})}
        dialog = ContactEditDialog(self, address, details)
        if dialog.exec() != QDialog.Accepted:
            return
        self._save(address, dialog.values())
        self.refresh()

    def _set_trusted(self, trusted: bool):
        addresses = self._selected_addresses()
        if addresses:
            self._save_many([(a, {"trusted": 1 if trusted else 0}) for a in addresses])
            self.refresh()

    def _delete(self):
        self._delete_addresses(self._selected_addresses(), T("contacts_delete_msg", n=len(self._selected_addresses())))

    def _delete_addresses(self, addresses: list, message: str):
        if not addresses:
            return
        dialog = _DeleteDialog(self, T("contacts_delete"), message)
        if dialog.exec() != QDialog.Accepted:
            return
        for conn in self._each_db():
            db.contact_hide_many(conn, addresses)
        for address in addresses:
            sender_icons.set_contact_photo(address, b"")
        if dialog.with_messages():
            self.delete_messages.emit(list(addresses))
        self.refresh()

    def _show_messages(self):
        addresses = self._selected_addresses()
        if len(addresses) == 1:
            self.show_messages.emit(addresses[0])

    def _open_csv_menu(self):
        menu = HOTSContextMenu(self._csv_btn, [
            (FIF.FOLDER, DARK["accent"], T("contacts_import"), self._import_csv),
            (FIF.CLOUD_DOWNLOAD, DARK["accent"], T("contacts_google"), self._import_google),
            (FIF.SAVE, DARK["accent"], T("contacts_export"), self._export_csv),
        ])
        self._csv_menu = menu
        menu.popup(self._csv_btn.mapToGlobal(self._csv_btn.rect().bottomLeft()))

    def _import_csv(self):
        with quiet_faulthandler():
            path, _filter = QFileDialog.getOpenFileName(self, T("contacts_import"), "", T("contacts_file_filter"))
        if not path:
            return
        try:
            with open(path, "rb") as f:
                imported = parse_contacts(_decode(f.read()))
        except (OSError, csv.Error):
            HOTSDialog.error(self, T("contacts_import"), T("contacts_file_error"))
            return
        if not imported:
            HOTSDialog.info(self, T("contacts_import"), T("contacts_import_none"))
            return
        self._save_many([(e["address"], {**{k: e[k] or None for k in ("name", "phone", "company", "note")},
                                         "trusted": 1}) for e in imported])
        self.refresh()
        HOTSDialog.info(self, T("contacts_import"), T("contacts_import_done", n=len(imported)))

    def _import_google(self):
        if self._google_worker is not None:
            return
        emails = [a.email for a in accounts.load_accounts() if a.auth == "google"]
        if not emails:
            HOTSDialog.info(self, T("contacts_google"), T("contacts_google_no_account"))
            return
        self._info.setText(T("contacts_google_busy"))
        worker = google_contacts.DetailsWorker(emails)
        worker.done.connect(self._google_done)
        worker.finished.connect(self._google_finished)
        register_qthread(worker)
        self._google_worker = worker
        worker.start()

    def _google_finished(self):
        self._google_worker = None

    def _google_done(self, found: dict, failed: bool):
        names = {address.lower(): name for name, address in self._all}
        entries = []
        for address, google in found.items():
            if address not in names:
                continue
            have = self._details.get(address, {})
            values = {key: google[key] for key in ("phone", "company") if google[key] and not have.get(key)}
            if google["name"] and not names[address]:
                values["name"] = google["name"]
            if values:
                entries.append((address, values))
        if entries:
            self._save_many(entries)
        self.refresh()
        if failed:
            HOTSDialog.error(self, T("contacts_google"), T("contacts_google_error"))
        elif entries:
            HOTSDialog.info(self, T("contacts_google"), T("contacts_google_done", n=len(entries)))
        else:
            matching = sum(1 for address in found if address in names)
            HOTSDialog.info(self, T("contacts_google"), T("contacts_google_none", total=len(found), n=matching))

    def _export_csv(self):
        with quiet_faulthandler():
            path, _filter = QFileDialog.getSaveFileName(self, T("contacts_export"), "contacts.csv", T("contacts_file_filter"))
        if not path:
            return
        contacts = [(n, a) for n, a in self._all if a.lower() in self._trusted]
        if not contacts:
            HOTSDialog.info(self, T("contacts_export"), T("contacts_no_known"))
            return
        delimiter = "," if current_lang() == "en" else ";"
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f, delimiter=delimiter)
                writer.writerow([T("contacts_name"), T("contacts_address"), T("contacts_phone"),
                                 T("contacts_company"), T("contacts_note")])
                for name, address in contacts:
                    details = self._details.get(address.lower(), {})
                    writer.writerow([name, address, details.get("phone", ""), details.get("company", ""),
                                     details.get("note", "")])
        except OSError:
            HOTSDialog.error(self, T("contacts_export"), T("contacts_file_error"))
            return
        HOTSDialog.info(self, T("contacts_export"), T("contacts_export_done", n=len(contacts)))

    def _write(self):
        addresses = self._selected_addresses()
        if len(addresses) == 1:
            self.compose_to.emit(addresses[0])
