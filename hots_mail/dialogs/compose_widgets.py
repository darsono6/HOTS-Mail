import os
import re

from PySide6.QtGui import QDesktopServices, QImage, QPainter, QTextCharFormat, QTextCursor, QTextDocument

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QColor, QFont, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QTextEdit, QAbstractItemView, QApplication, QCompleter, QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)

from ..constants import DARK, accent_rgba
from ..home_page import Elided
from ..i18n import T
from ..icons import FIF
from ..linkify import find_urls
from ..widgets_qt import HOTSButton, HOTSDialog, SmoothWheel, attach_fluent_tip, colored_svg_icon, style_completer_popup
from .account_page import _field

_EMOJI = (
    "😀", "😁", "😂", "🤣", "😊", "😍", "😘", "😎", "🤔", "😅", "😉", "🙂", "🙃", "😢", "😭", "😡",
    "👍", "👎", "👏", "🙏", "💪", "👋", "🤝", "🎉", "🎂", "🎁", "❤️", "💔", "⭐", "🔥", "✅", "❌",
    "⚠️", "📎", "📅", "📞", "💡", "🚀", "☕", "🌞",
)


_COLORS = (
    "#000000", "#595959", "#a6a6a6", "#ffffff", "#c00000", "#ff0000", "#ff8c00", "#ffd800",
    "#00a000", "#00c8a0", "#0078d7", "#1e3caa", "#7030a0", "#e040a0", "#8b5a2b", "#00b0f0",
)


def _anchored_position(popup, anchor):
    screen = QApplication.primaryScreen().availableGeometry()
    pos = anchor.mapToGlobal(anchor.rect().bottomLeft())
    if pos.y() + popup.height() > screen.bottom():
        pos = anchor.mapToGlobal(anchor.rect().topLeft())
        pos.setY(pos.y() - popup.height())
    if pos.x() + popup.width() > screen.right():
        pos.setX(screen.right() - popup.width() - 4)
    return pos


class DropButton(QFrame):
    clicked = Signal()

    def __init__(self, text: str = "", icon_size: int = 12, height: int = 32):
        super().__init__()
        self.setObjectName("dropBtn")
        self.setFixedHeight(height)
        self._choosable = True
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 8, 0)
        lay.setSpacing(8)
        self._text = Elided(text)      # a long text (an e-mail address) ends with an ellipsis, it does not widen the button
        self._text.setStyleSheet(f"color: {DARK['fg']}; font-size: 9pt; background: transparent; border: none;")
        lay.addWidget(self._text, 1)
        self._arrow = QLabel()
        self._arrow.setFixedSize(icon_size + 4, icon_size + 4)
        self._arrow.setAlignment(Qt.AlignCenter)
        self._arrow.setStyleSheet("background: transparent; border: none;")
        self._arrow.setPixmap(colored_svg_icon(FIF.CHEVRON_DOWN_MED, QColor(DARK["accent"]), sizes=(icon_size,))
                              .pixmap(QSize(icon_size, icon_size)))
        lay.addWidget(self._arrow)
        for child in (self._text, self._arrow):
            child.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.set_choosable(True)

    def set_text(self, text: str):
        self._text.set_full(text)

    def text(self) -> str:
        return self._text._full        # the whole text, not what is shown

    def set_choosable(self, choosable: bool):
        self._choosable = choosable
        self._arrow.setVisible(choosable)
        self.setCursor(Qt.PointingHandCursor if choosable else Qt.ArrowCursor)
        if choosable:
            self.setStyleSheet(
                f"#dropBtn {{ background: {DARK['indicator_bg']}; border: 1px solid {DARK['border']}; border-radius: 6px; }}"
                f"#dropBtn:hover {{ border: 1px solid {accent_rgba(0.55)}; }}")
            self._text.setStyleSheet(f"color: {DARK['accent']}; font-size: 9pt; background: transparent; border: none;")
        else:
            self.setStyleSheet("#dropBtn { background: transparent; border: none; }")
            self._text.setStyleSheet(f"color: {DARK['fg2']}; font-size: 9pt; background: transparent; border: none;")

    def mousePressEvent(self, event):
        if self._choosable and event.button() == Qt.LeftButton:
            self.clicked.emit()


class AvatarBadge(QWidget):
    """Round picture of a fixed size (blank while it has none); optional "+N" marker and click."""
    clicked = Signal()

    def __init__(self, size: int):
        super().__init__()
        self._size = size
        self.setFixedSize(size + 2, size + 2)
        self._pix = None
        self._more = 0
        self._clickable = False

    def set_pixmap(self, pix, more: int = 0):
        self._pix, self._more = pix, more
        self.update()

    def set_clickable(self, clickable: bool):
        self._clickable = clickable
        self.setCursor(Qt.PointingHandCursor if clickable else Qt.ArrowCursor)

    def paintEvent(self, _event):
        if self._pix is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawPixmap(QRect(1, 1, self._size, self._size), self._pix)
        if self._more > 0:
            d = max(20, self.width() // 3)
            badge = QRectF(self.width() - d - 1, self.height() - d - 1, d, d)
            p.setPen(QColor(DARK["indicator_bg"]))
            p.setBrush(QColor(DARK["accent"]))
            p.drawEllipse(badge)
            font = p.font()
            font.setBold(True)
            font.setPixelSize(int(d * 0.45))
            p.setFont(font)
            p.setPen(QColor("white"))
            p.drawText(badge, Qt.AlignCenter, f"+{self._more}")

    def mousePressEvent(self, event):
        if self._clickable and event.button() == Qt.LeftButton:
            self.clicked.emit()


class ListPopup(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.Popup)
        self._on_pick = None
        self.setObjectName("listPopup")
        self.setStyleSheet(
            f"#listPopup {{ background: {DARK['popup_bg']}; border: 1px solid {accent_rgba(0.40)}; border-radius: 8px; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        self._list = QListWidget()
        self._list.setFrameShape(QFrame.NoFrame)
        self._list.setStyleSheet(
            f"QListWidget {{ background: transparent; color: {DARK['fg']}; outline: 0; border: none; }}"
            "QListWidget::item { padding: 0 8px; border-radius: 5px; }"
            f"QListWidget::item:hover {{ background: {DARK['panel_bg_alt']}; }}"
            f"QListWidget::item:selected {{ background: {DARK['sel_bg']}; color: {DARK['sel_fg']}; }}")
        self._list.itemClicked.connect(lambda item: self._pick(item.text()))
        lay.addWidget(self._list)

    def _pick(self, text: str):
        self.close()
        if self._on_pick is not None:
            self._on_pick(text)

    def open(self, anchor, items, on_pick, current: str = "", preview_font: bool = False, width: int = 0):
        self._on_pick = on_pick
        self._list.clear()
        active = None
        for text in items:
            item = QListWidgetItem(text)
            item.setSizeHint(QSize(0, 30))
            if preview_font:
                item.setFont(QFont(text, 11))
            self._list.addItem(item)
            if text == current:
                active = item
        if active is not None:
            self._list.setCurrentItem(active)
            self._list.scrollToItem(active, QAbstractItemView.PositionAtCenter)
        self.resize(width or max(anchor.width(), 200), min(len(items), 12) * 30 + 16)
        self.move(_anchored_position(self, anchor))
        self.show()


class AddressCompleter(QCompleter):
    _SEPARATORS = re.compile(r"[,;]")

    def __init__(self, field):
        super().__init__(field)
        self._field = field
        self._typed = ""
        self._model = QStandardItemModel(self)
        self.setModel(self._model)
        self.setCaseSensitivity(Qt.CaseInsensitive)
        self.setFilterMode(Qt.MatchContains)
        self.setCompletionMode(QCompleter.PopupCompletion)
        self.setMaxVisibleItems(8)
        style_completer_popup(self)
        field.setCompleter(self)
        field.textEdited.connect(self._hide_when_empty)

    def set_contacts(self, contacts: list):
        self._model.clear()
        for name, address in contacts:
            item = QStandardItem(f"{name}  <{address}>" if name else address)
            item.setData(address, Qt.UserRole)
            self._model.appendRow(item)

    def _token(self, text: str) -> str:
        return self._SEPARATORS.split(text)[-1].strip()

    def _hide_when_empty(self, text: str):
        self._typed = text
        if not self._token(text):
            self.popup().hide()

    def splitPath(self, path: str):
        return [self._token(path)]

    def pathFromIndex(self, index) -> str:
        text = self._typed
        cut = max(text.rfind(","), text.rfind(";"))
        head = text[:cut + 1].rstrip() + " " if cut >= 0 else ""
        return f"{head}{index.data(Qt.UserRole)}, "


class FmtButton(QPushButton):
    def __init__(self, text: str, tip: str, checkable: bool = False, font_style: str = ""):
        super().__init__(text)
        self.setFixedSize(34, 32)
        self.setCheckable(checkable)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        attach_fluent_tip(self, tip)
        self._font_style = font_style
        self.set_underline_color("")

    def set_icon(self, icon):
        self.setIcon(colored_svg_icon(icon, QColor(DARK["accent"]), sizes=(18,)))
        self.setIconSize(QSize(18, 18))

    def set_underline_color(self, color: str):
        bar = f"border-bottom: 3px solid {color};" if color else ""
        self.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {DARK['fg']}; border: 1px solid {DARK['border_faint']}; "
            f"border-radius: 6px; font-size: 11pt; {self._font_style} {bar} }}"
            f"QPushButton:hover {{ background: {accent_rgba(0.14)}; border-color: {accent_rgba(0.50)}; }}"
            f"QPushButton:checked {{ background: {accent_rgba(0.28)}; border-color: {accent_rgba(0.55)}; "
            f"color: {DARK['accent']}; }}"
        )


_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp")


_LINK_COLOR = "#2b7de9"
_OPEN_SCHEMES = ("http", "https", "mailto")


def normalize_link(raw: str) -> str:
    """What the person typed in the address field -> a link that can be sent, or "" when it is not one."""
    raw = raw.strip()
    if not raw or re.search(r"\s", raw):
        return ""
    low = raw.lower()
    if low.startswith(("http://", "https://", "mailto:")):
        link = raw
    elif "://" in raw:
        return ""
    elif "@" in raw and "/" not in raw:
        link = "mailto:" + raw
    else:
        link = "https://" + raw
    url = QUrl(link)
    if not url.isValid():
        return ""
    if url.scheme().lower() == "mailto":
        return link if "@" in url.path() else ""
    return link if url.host() else ""


class LinkInsertDialog(HOTSDialog):
    """Asks for the address of a link (and for the text shown, when no text is selected)."""

    def __init__(self, parent, ask_text: bool):
        super().__init__(parent, T("compose_insert_link"), min_width=420, min_height=200)
        self.result_url = ""
        self.result_text = ""
        cl = self.body_layout
        cl.setContentsMargins(22, 16, 22, 14)
        cl.setSpacing(8)

        def caption(key):
            label = QLabel(T(key))
            label.setStyleSheet(f"color: {DARK['fg']}; font-size: 9pt; background: transparent;")
            return label

        self._text = None
        if ask_text:
            cl.addWidget(caption("compose_link_text"))
            self._text = _field()
            self._text.returnPressed.connect(self._confirm)
            cl.addWidget(self._text)
        cl.addWidget(caption("compose_link_address"))
        self._url = _field("https://")
        self._url.returnPressed.connect(self._confirm)
        cl.addWidget(self._url)
        self._err = QLabel("")
        self._err.setWordWrap(True)
        self._err.setStyleSheet("color: #ff6060; font-size: 8pt; background: transparent;")
        cl.addWidget(self._err)

        row = QHBoxLayout()
        row.addStretch()
        ok = HOTSButton(FIF.ACCEPT, "#ffffff", T("btn_ok"), accent=True)
        ok.fit_to_content(min_width=100)
        ok.clicked.connect(self._confirm)
        cancel = HOTSButton(FIF.CLOSE, DARK["red"], T("btn_cancel"))
        cancel.fit_to_content(min_width=100)
        cancel.clicked.connect(self.reject)
        row.addWidget(ok)
        row.addWidget(cancel)
        row.addStretch()
        cl.addLayout(row)
        self.adjustSize()
        self.center_on_parent()
        (self._text or self._url).setFocus()

    def _confirm(self):
        url = normalize_link(self._url.text())
        if not url:
            self._err.setText(T("compose_link_invalid"))
            self._url.setFocus()
            return
        self.result_url = url
        self.result_text = (self._text.text().strip() if self._text else "") or self._url.text().strip()
        self.accept()


class BodyEdit(QTextEdit):
    images_dropped = Signal(list)
    files_dropped = Signal(list)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.viewport().setMouseTracking(True)
        self._mark_timer = QTimer(self)
        self._mark_timer.setSingleShot(True)
        self._mark_timer.setInterval(150)
        self._mark_timer.timeout.connect(self._mark_links)
        self.textChanged.connect(self._mark_timer.start)

    def _mark_links(self):
        """Draws web addresses typed as text like links. It only paints over the text; the message is not changed."""
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(_LINK_COLOR))
        fmt.setFontUnderline(True)
        found = []
        block = self.document().begin()
        while block.isValid():
            text = block.text()
            low = text.lower()
            if "http" in low or "www." in low:
                for start, end, _url in find_urls(text):
                    cursor = QTextCursor(block)
                    cursor.setPosition(block.position() + start)
                    cursor.setPosition(block.position() + end, QTextCursor.KeepAnchor)
                    item = QTextEdit.ExtraSelection()
                    item.cursor = cursor
                    item.format = fmt
                    found.append(item)
            block = block.next()
        self.setExtraSelections(found)

    def url_at(self, pos) -> str:
        """The address under a point of the viewport: a link made with "Insert link" or an address typed as text."""
        anchor = self.anchorAt(pos)
        if not anchor:
            point = QPointF(pos.x() + self.horizontalScrollBar().value(), pos.y() + self.verticalScrollBar().value())
            index = self.document().documentLayout().hitTest(point, Qt.ExactHit)
            if index < 0:
                return ""
            block = self.document().findBlock(index)
            offset = index - block.position()
            for start, end, url in find_urls(block.text()):
                if start <= offset <= end:
                    anchor = url
                    break
        if anchor.lower().startswith("www."):
            anchor = "https://" + anchor
        return anchor if QUrl(anchor).scheme().lower() in _OPEN_SCHEMES else ""

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        over = bool(event.modifiers() & Qt.ControlModifier) and bool(self.url_at(event.position().toPoint()))
        self.viewport().setCursor(Qt.PointingHandCursor if over else Qt.IBeamCursor)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton and event.modifiers() & Qt.ControlModifier \
                and not self.textCursor().hasSelection():
            url = self.url_at(event.position().toPoint())
            if url:
                QDesktopServices.openUrl(QUrl(url))

    @staticmethod
    def _unlinked(fmt: QTextCharFormat) -> QTextCharFormat:
        fmt = QTextCharFormat(fmt)
        if fmt.isAnchor():
            fmt.setAnchor(False)
            fmt.setAnchorHref("")
            fmt.setFontUnderline(False)
            fmt.clearForeground()
        return fmt

    def put_link(self, url: str, text: str = ""):
        """Makes the selection a link, or inserts `text` as a link when nothing is selected."""
        link = QTextCharFormat()
        link.setAnchor(True)
        link.setAnchorHref(url)
        link.setForeground(QColor(_LINK_COLOR))
        link.setFontUnderline(True)
        cursor = self.textCursor()
        if cursor.hasSelection():
            cursor.mergeCharFormat(link)
            cursor.clearSelection()
            base = self._unlinked(cursor.charFormat())
        else:
            base = self._unlinked(cursor.charFormat())
            shown = QTextCharFormat(base)
            shown.merge(link)
            cursor.insertText(text or url, shown)
        self.setTextCursor(cursor)
        self.setCurrentCharFormat(base)

    def keyPressEvent(self, event):
        # Text typed right after a link must not become part of it.
        typed = event.text()
        if typed and (typed.isprintable() or typed in "\r\n"):
            cursor = self.textCursor()
            if not cursor.hasSelection() and self.currentCharFormat().isAnchor():
                following = QTextCursor(cursor)
                following.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor)
                if cursor.atBlockEnd() or not following.charFormat().isAnchor():
                    self.setCurrentCharFormat(self._unlinked(self.currentCharFormat()))
        super().keyPressEvent(event)

    def _mime_files(self, source) -> list:
        if not source.hasUrls():
            return []
        paths = [u.toLocalFile() for u in source.urls()]
        return [p for p in paths if p and os.path.isfile(p) and not p.lower().endswith(_IMAGE_SUFFIXES)]

    def _mime_images(self, source) -> list:
        if source.hasUrls():
            paths = [u.toLocalFile() for u in source.urls() if u.toLocalFile().lower().endswith(_IMAGE_SUFFIXES)]
            return [QImage(p) for p in paths]
        if source.hasImage():
            return [QImage(source.imageData())]
        return []

    def canInsertFromMimeData(self, source) -> bool:
        return bool(self._mime_images(source) or self._mime_files(source)) or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        images = self._mime_images(source)
        files = self._mime_files(source)
        if images:
            self.images_dropped.emit(images)
        if files:
            self.files_dropped.emit(files)
        if not images and not files:
            super().insertFromMimeData(source)

    def image_at(self, pos):
        point = self.viewport().mapFrom(self, pos)
        point = QPointF(point.x() + self.horizontalScrollBar().value(), point.y() + self.verticalScrollBar().value())
        index = self.document().documentLayout().hitTest(point, Qt.ExactHit)
        if index < 0:
            return None
        block = self.document().findBlock(index)
        fragments = block.begin()
        while not fragments.atEnd():
            fragment = fragments.fragment()
            if fragment.position() <= index < fragment.position() + fragment.length() \
                    and fragment.charFormat().isImageFormat():
                return index, fragment.charFormat().toImageFormat()
            fragments += 1
        return None

    def natural_size(self, name: str):
        image = self.document().resource(QTextDocument.ImageResource, QUrl(name))
        return image.size() if isinstance(image, QImage) and not image.isNull() else None

    def mouseDoubleClickEvent(self, event):
        if self.image_at(event.position().toPoint()) is not None:
            self.customContextMenuRequested.emit(event.position().toPoint())
        else:
            super().mouseDoubleClickEvent(event)


class ContactsDialog(HOTSDialog):
    def __init__(self, parent, contacts: list):
        super().__init__(parent, T("compose_contacts_title"), min_width=440, min_height=460)
        cl = self.body_layout
        cl.setContentsMargins(18, 14, 18, 14)
        cl.setSpacing(10)

        self._search = _field(T("compose_contacts_search"))
        self._search.textChanged.connect(self._filter)
        cl.addWidget(self._search)

        self._list = QListWidget()
        self._list.setSelectionMode(QAbstractItemView.MultiSelection)
        self._list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self._list.verticalScrollBar().setSingleStep(11)
        SmoothWheel(self._list, step_px=11)
        self._list.setStyleSheet(
            f"QListWidget {{ background: {DARK['indicator_bg']}; color: {DARK['fg']}; "
            f"border: 1px solid {DARK['border']}; border-radius: 6px; padding: 4px; outline: 0; }}"
            "QListWidget::item { padding: 6px 8px; border-radius: 5px; }"
            f"QListWidget::item:hover {{ background: {DARK['panel_bg_alt']}; }}"
            f"QListWidget::item:selected {{ background: {DARK['sel_bg']}; color: {DARK['sel_fg']}; }}"
        )
        for name, address in contacts:
            item = QListWidgetItem(f"{name}  <{address}>" if name else address)
            item.setData(Qt.UserRole, address)
            item.setData(Qt.UserRole + 1, f"{name} {address}".lower())
            self._list.addItem(item)
        self._list.itemDoubleClicked.connect(self._pick_item)
        cl.addWidget(self._list, 1)

        if not contacts:
            empty = QLabel(T("compose_contacts_empty"))
            empty.setWordWrap(True)
            empty.setStyleSheet(f"color: {DARK['fg2']}; font-size: 9pt; background: transparent;")
            cl.addWidget(empty)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        ok = HOTSButton(FIF.ACCEPT, "#ffffff", T("btn_ok"), accent=True)
        ok.fit_to_content(min_width=110)
        ok.clicked.connect(self.accept)
        row.addWidget(ok)
        cancel = HOTSButton(FIF.CLOSE, DARK["red"], T("btn_cancel"))
        cancel.fit_to_content(min_width=110)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        row.addStretch(1)
        cl.addLayout(row)

        self.resize(460, 520)
        self.center_on_parent()
        self._search.setFocus()

    def _pick_item(self, item):
        # in MultiSelection mode the first click of a double-click toggles the row, so an already
        # selected row would end up deselected and nothing would be added
        item.setSelected(True)
        self.accept()

    def _filter(self, text: str):
        needle = text.strip().lower()
        for i in range(self._list.count()):
            item = self._list.item(i)
            item.setHidden(bool(needle) and needle not in item.data(Qt.UserRole + 1))

    def selected(self) -> list:
        return [item.data(Qt.UserRole) for item in self._list.selectedItems() if not item.isHidden()]


class ColorPopup(QFrame):
    picked = Signal(QColor)

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Popup)
        self.setObjectName("colorPopup")
        self.setStyleSheet(
            f"#colorPopup {{ background: {DARK['popup_bg']}; border: 1px solid {accent_rgba(0.40)}; border-radius: 8px; }}")
        grid = QGridLayout(self)
        grid.setContentsMargins(8, 8, 8, 8)
        grid.setSpacing(4)
        for i, color in enumerate(_COLORS):
            btn = QPushButton()
            btn.setFixedSize(26, 26)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(
                f"QPushButton {{ background: {color}; border: 1px solid {DARK['border']}; border-radius: 5px; }}"
                f"QPushButton:hover {{ border: 2px solid {DARK['accent']}; }}")
            btn.clicked.connect(lambda _c=False, c=color: self._pick(c))
            grid.addWidget(btn, i // 8, i % 8)

    def _pick(self, color: str):
        self.close()
        self.picked.emit(QColor(color))

    def show_below(self, anchor):
        self.adjustSize()
        self.move(_anchored_position(self, anchor))
        self.show()


class EmojiPopup(QFrame):
    picked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Popup)
        self.setStyleSheet(
            f"EmojiPopup {{ background: {DARK['popup_bg']}; border: 1px solid {accent_rgba(0.40)}; border-radius: 8px; }}"
            "QPushButton { background: transparent; border: none; border-radius: 6px; }"
            f"QPushButton:hover {{ background: {DARK['panel_bg_alt']}; }}"
        )
        grid = QGridLayout(self)
        grid.setContentsMargins(8, 8, 8, 8)
        grid.setSpacing(2)
        font = QFont("Segoe UI Emoji", 14)
        for i, emoji in enumerate(_EMOJI):
            btn = QPushButton(emoji)
            btn.setFont(font)
            btn.setFixedSize(38, 36)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, e=emoji: self._pick(e))
            grid.addWidget(btn, i // 8, i % 8)

    def _pick(self, emoji: str):
        self.close()
        self.picked.emit(emoji)

    def show_below(self, anchor):
        self.adjustSize()
        self.move(_anchored_position(self, anchor))
        self.show()
