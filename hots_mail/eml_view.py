import json
import os
from email.utils import parseaddr, parsedate_to_datetime

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QGuiApplication, QIcon, QPixmap
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from .constants import DARK
from .errors import friendly
from .frameless import FramelessWindow
from .home_page import Elided
from .i18n import T
from .icons import FIF
from .inbox_view import TOOLBAR_HINT_WIDTH, _HoverFilter, _HoverHint
from .reader_view import ReaderView
from .resource_utils import resource_path
from .safe_mail import parse_message
from .safe_files import clean_name, mark_as_downloaded
from .sync import (_attachment_bytes, _attachment_name, _attachment_parts, _inline_images, _part_text,
                   _unsubscribe_info)
from .widgets_qt import (
    HOTSButton, HOTSDialog, ask_save_path, downloads_path, enable_rounded_corners, fade_line_style, quiet_faulthandler,
)


def parse_eml(raw: bytes):
    msg = parse_message(raw)
    html = text = ""
    part = msg.get_body(preferencelist=("html", "plain"))
    if part is not None:
        content = _part_text(part)
        if part.get_content_subtype() == "html":
            html = _inline_images(msg, content)
        else:
            text = content
    parts = _attachment_parts(msg)
    attachments = [[_attachment_name(att), len(_attachment_bytes(att))] for att in parts]
    sender, address = parseaddr(str(msg["From"] or ""))
    try:
        date_ts = int(parsedate_to_datetime(str(msg["Date"])).timestamp())
    except (TypeError, ValueError):
        date_ts = 0
    unsub, one_click = _unsubscribe_info(msg)
    row = {"subject": str(msg["Subject"] or ""), "sender": sender, "address": address, "date_ts": date_ts}
    body = {
        "html": html, "text": text, "attachments": json.dumps(attachments),
        "message_id": str(msg["Message-ID"] or "").strip(),
        "refs": " ".join(str(msg["References"] or "").split()),
        "reply_to": parseaddr(str(msg["Reply-To"] or ""))[1],
        "to_addrs": " ".join(str(msg["To"] or "").split()),
        "cc_addrs": " ".join(str(msg["Cc"] or "").split()),
        "bcc_addrs": " ".join(str(msg["Bcc"] or "").split()),
        "unsub": "", "unsub_post": 0,
    }
    return msg, parts, row, body


def _move_to_recycle_bin(path: str, hwnd: int = 0) -> bool:
    """Moves a file to the Recycle Bin the way Explorer does (Windows asks for confirmation where its own settings
    say so, and for a file that cannot be recycled). True when the file is gone afterwards."""
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _pack_ = 1 if ctypes.sizeof(ctypes.c_void_p) == 4 else 8
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    op = SHFILEOPSTRUCTW()
    op.hwnd = hwnd
    op.wFunc = 3                        # FO_DELETE
    op.pFrom = os.path.abspath(path) + "\0"      # the list is double-null terminated
    op.pTo = None
    op.fFlags = 0x0040                  # FOF_ALLOWUNDO: Recycle Bin instead of a permanent delete
    ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return not os.path.exists(path)


class EmlWindow(FramelessWindow):
    MIN_WINDOW_SIZE = (640, 480)

    compose_requested = Signal(str, object, object)   # mode, row, body

    def __init__(self, raw: bytes, saveable: bool = False, cascade: int = 0, path: str = ""):
        super().__init__()
        self._path = path
        self.setAttribute(Qt.WA_DeleteOnClose)
        # closing the last mail window must not end the program while the main window sits in the tray
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self._raw = raw
        self._msg, self._parts, self._row, self._body = parse_eml(raw)
        self._children = []
        subject = self._row["subject"] or T("reader_no_subject")
        self.setWindowTitle(subject)
        icon_path = resource_path("graphic/logo.ico")
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))
        self.resize(980, 780)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.move(screen.availableGeometry().center() - self.rect().center() + QPoint(28, 28) * (cascade % 6))
        self._build(saveable)
        self._setup_title(subject)
        self.show_cloaked(min_ms=120, max_ms=600)
        try:
            enable_rounded_corners(int(self.winId()))
        except Exception as e:
            print(f"Windows visual effects warning: {e}")

    def _build(self, saveable: bool):
        page = QWidget()
        page.setObjectName("emlPage")
        page.setStyleSheet("#emlPage { background: transparent; }")
        root = QVBoxLayout(page)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(0)

        gold_line = QFrame()
        gold_line.setFixedHeight(2)
        gold_line.setStyleSheet(fade_line_style())
        root.addWidget(gold_line)

        bar = QFrame()
        bar.setObjectName("emlToolbar")
        bar.setFixedHeight(68)
        bar.setStyleSheet(
            f"#emlToolbar {{ background-color: {DARK['toolbar_bg']}; "
            f"border-left: 1px solid {DARK['border_faint']}; border-right: 1px solid {DARK['border_faint']}; "
            f"border-bottom: 1px solid {DARK['border_faint']}; "
            "border-bottom-left-radius: 6px; border-bottom-right-radius: 6px; }")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 10, 16, 10)
        lay.setSpacing(8)
        hint = _HoverHint()
        hint.setFixedWidth(TOOLBAR_HINT_WIDTH)

        def compose_button(name, icon, label):
            btn = self._tool(hint, icon, label)
            btn.clicked.connect(lambda _c=False, n=name: self.compose_requested.emit(n, self._row, self._body))
            return btn

        lay.addWidget(compose_button("reply", FIF.RETURN, "mail_reply"))
        lay.addWidget(compose_button("reply_all", FIF.REPLY_ALL, "mail_reply_all"))
        lay.addWidget(compose_button("forward", FIF.SHARE, "mail_forward"))
        if saveable:
            save = self._tool(hint, FIF.DOWNLOAD, "mail_save_eml")
            save.clicked.connect(self._save_raw)
            lay.addWidget(save)
        elif self._path:
            delete = self._tool(hint, FIF.DELETE, "mail_delete", color="#ff5a5f")
            delete.clicked.connect(self._delete_file)
            lay.addWidget(delete)
        lay.addStretch(1)
        lay.addWidget(hint)
        root.addWidget(bar)
        root.addSpacing(12)

        self._reader = ReaderView()
        self._reader.attachment_requested.connect(self._open_attachment)
        root.addWidget(self._reader, 1)
        self._reader.show_message(self._row, self._body)

        self.stackedWidget.addWidget(page)
        self.switchTo(page)

    def _tool(self, hint, icon, label_key: str, color: str = "") -> HOTSButton:
        btn = HOTSButton(icon, color or DARK["accent"], "", icon_size=22, radius=10, h_margins=(12, 12))
        btn.setFixedSize(46, 46)
        btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        _HoverFilter(btn, hint, icon, T(label_key))
        return btn

    def _setup_title(self, subject: str):
        bar = self.titleBar
        pix = QPixmap(resource_path("graphic/logoS.png"))
        if not pix.isNull():
            dpr = self.devicePixelRatioF() or 1.0
            height = max(int((bar.height() - 6) * 0.50), 12)
            scaled = pix.scaledToHeight(max(1, int(height * dpr + 0.999)), Qt.SmoothTransformation)
            scaled.setDevicePixelRatio(dpr)
            bar.set_logo(scaled, left_margin=10)
            offset = 2
        else:
            offset = 0
        title = Elided()
        title.set_full(subject)
        title.setStyleSheet(f"color: {DARK['fg2']}; font-size: 10pt; background: transparent;")
        title.setAttribute(Qt.WA_TransparentForMouseEvents)
        bar.hBoxLayout.insertSpacing(offset, 12)
        bar.hBoxLayout.insertWidget(offset + 1, title, 8)

    def _delete_file(self):
        try:
            gone = _move_to_recycle_bin(self._path, int(self.winId()))
        except Exception as e:
            print(f"Could not delete {self._path}: {e}")
            return
        if gone:
            self.close()

    def _save_raw(self):
        start = downloads_path(clean_name((self._row["subject"] or "")[:80], "mail") + ".eml")
        with quiet_faulthandler():
            path, _filter = QFileDialog.getSaveFileName(self, T("mail_save_eml"), start, "E-mail (*.eml)")
        if path:
            if not path.lower().endswith(".eml"):
                path += ".eml"
            self._write_file(path, self._raw)

    def _write_file(self, path: str, data: bytes):
        try:
            with open(path, "wb") as f:
                f.write(data)
        except OSError as e:
            HOTSDialog.error(self, T("reader_save_title"), T("att_failed", error=friendly(str(e), short=True)))
            return
        mark_as_downloaded(path)

    def _open_attachment(self, index: int):
        if not 0 <= index < len(self._parts):
            return
        part = self._parts[index]
        data = _attachment_bytes(part)
        name = _attachment_name(part)
        if part.get_content_type() == "message/rfc822" or name.lower().endswith(".eml"):
            child = EmlWindow(data, saveable=True, cascade=len(self._children) + 1)
            child.compose_requested.connect(self.compose_requested)
            self._children.append(child)
            return
        path = ask_save_path(self, T("reader_save_title"), name)
        if path:
            self._write_file(path, data)
