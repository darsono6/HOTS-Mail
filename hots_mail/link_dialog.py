from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QGuiApplication, QTextOption
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from .constants import DARK
from .i18n import T
from .icons import FIF
from .ui_parts import IconWidget
from .widgets_qt import HOTSButton, HOTSDialog, attach_label_context_menu, colored_svg_icon


class _Elided(QLabel):
    def __init__(self, text: str, mode=Qt.ElideMiddle):
        super().__init__()
        self._full = text
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        self._apply()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply()

    def _apply(self):
        self.setText(self.fontMetrics().elidedText(self._full, self._mode, max(0, self.width())))


class LinkDialog(HOTSDialog):
    """Asks before a link from a mail is opened: the real site stands out, the long rest of the address is shortened."""

    def __init__(self, parent, url: QUrl, host: str, warnings: list, notes: list = ()):
        super().__init__(parent, T("reader_link_title"), min_width=480, min_height=180)
        self._text = url.toString()
        mail = url.scheme().lower() == "mailto"
        main = url.path() if mail else host + (f":{url.port()}" if url.port() != -1 else "")
        detail = "" if mail else (url.path() + (f"?{url.query()}" if url.hasQuery() else "")
                                  + (f"#{url.fragment()}" if url.hasFragment() else ""))
        if detail == "/":
            detail = ""
        main = main or self._text
        danger = bool(warnings)

        content = QWidget()
        content.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(26, 18, 26, 18)
        lay.setSpacing(12)

        question = QLabel(T("reader_link_question"))
        question.setStyleSheet(f"color: {DARK['fg2']}; font-size: 9pt; background: transparent;")
        lay.addWidget(question)

        card = QFrame()
        card.setStyleSheet(
            f"QFrame {{ background: {DARK['indicator_bg']}; border: 1px solid {DARK['border']}; border-radius: 8px; }}"
            "QLabel { border: none; background: transparent; }")
        card_lay = QHBoxLayout(card)
        card_lay.setContentsMargins(14, 12, 14, 12)
        card_lay.setSpacing(12)
        icon = FIF.ALERT if danger else FIF.GLOBE
        color = DARK["red"] if danger else DARK["accent"]
        ico = IconWidget(icon)
        ico.setFixedSize(24, 24)
        ico.setIcon(colored_svg_icon(icon, QColor(color), sizes=(24,)))
        card_lay.addWidget(ico, 0, Qt.AlignTop)
        text_lay = QVBoxLayout()
        text_lay.setSpacing(2)
        host_label = QLabel(main.replace(".", ".\u200b").replace("-", "-\u200b"))
        host_label.setWordWrap(True)
        attach_label_context_menu(host_label)
        host_label.setStyleSheet(
            f"color: {DARK['fg']}; font-size: {14 if len(main) <= 32 else 11}pt; font-weight: 700;")
        text_lay.addWidget(host_label)
        if detail:
            detail_label = _Elided(detail)
            detail_label.setStyleSheet(f"color: {DARK['fg2']}; font-size: 9pt;")
            text_lay.addWidget(detail_label)
        card_lay.addLayout(text_lay, 1)
        lay.addWidget(card)

        self._full_button = QPushButton(T("reader_link_full"))
        self._full_button.setCursor(Qt.PointingHandCursor)
        self._full_button.setFocusPolicy(Qt.NoFocus)
        self._full_button.setFlat(True)
        self._full_button.setStyleSheet(
            f"QPushButton {{ color: {DARK['accent']}; font-size: 9pt; border: none; background: transparent; "
            "text-align: left; padding: 0; }"
            "QPushButton:hover { text-decoration: underline; }")
        self._full_button.clicked.connect(self._show_full)
        self._full_box = QPlainTextEdit(self._text)
        self._full_box.setReadOnly(True)
        self._full_box.setWordWrapMode(QTextOption.WrapAnywhere)
        self._full_box.setFixedHeight(96)
        self._full_box.setStyleSheet(
            f"QPlainTextEdit {{ background: {DARK['indicator_bg']}; color: {DARK['fg2']}; border: 1px solid "
            f"{DARK['border']}; border-radius: 6px; padding: 4px 6px; font-family: Consolas, monospace; "
            "font-size: 9pt; }")
        self._full_box.hide()
        if len(self._text) > len(main) + len(detail) + 12 or len(detail) > 60:
            lay.addWidget(self._full_button, 0, Qt.AlignLeft)
        lay.addWidget(self._full_box)

        if danger:
            box = QFrame()
            box.setStyleSheet(
                f"QFrame {{ background: {DARK['red_bg']}; border: none; border-left: 3px solid {DARK['red']}; "
                "border-radius: 4px; }"
                f"QLabel {{ color: {DARK['fg']}; font-size: 9pt; background: transparent; border: none; }}")
            box_lay = QVBoxLayout(box)
            box_lay.setContentsMargins(12, 8, 12, 8)
            box_lay.setSpacing(6)
            for warning in warnings:
                label = QLabel(warning)
                label.setWordWrap(True)
                box_lay.addWidget(label)
            lay.addWidget(box)

        if notes:
            note_box = QFrame()
            note_box.setStyleSheet(
                f"QFrame {{ background: {DARK['indicator_bg']}; border: none; border-left: 3px solid {DARK['accent']}; "
                "border-radius: 4px; }"
                f"QLabel {{ color: {DARK['fg2']}; font-size: 9pt; background: transparent; border: none; }}")
            note_lay = QVBoxLayout(note_box)
            note_lay.setContentsMargins(12, 8, 12, 8)
            note_lay.setSpacing(6)
            for note in notes:
                label = QLabel(note)
                label.setWordWrap(True)
                note_lay.addWidget(label)
            lay.addWidget(note_box)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch()
        copy = HOTSButton(FIF.COPY, DARK["fg2"], T("ctx_copy"))
        copy.fit_to_content(min_width=90)
        copy.clicked.connect(self._copy)
        open_button = HOTSButton(FIF.GLOBE, DARK["accent"], T("reader_link_title"), accent=not danger)
        open_button.fit_to_content(min_width=110)
        open_button.clicked.connect(self.accept)
        cancel = HOTSButton(FIF.CLOSE, DARK["red"], T("btn_cancel"), accent=danger)
        cancel.fit_to_content(min_width=90)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(copy)
        buttons.addWidget(open_button)
        buttons.addWidget(cancel)
        lay.addSpacing(4)
        lay.addLayout(buttons)

        self.body_layout.addWidget(content)
        self.adjustSize()
        self.center_on_parent()

    def _show_full(self):
        self._full_button.hide()
        self._full_box.show()
        self.adjustSize()
        self.center_on_parent()

    def _copy(self):
        QGuiApplication.clipboard().setText(self._text)
        self.reject()

    @staticmethod
    def ask(parent, url: QUrl, host: str, warnings: list, notes: list = ()) -> bool:
        return LinkDialog(parent, url, host, warnings, notes).exec() == LinkDialog.Accepted
