from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QHBoxLayout, QLabel, QListWidget, QListWidgetItem

from ..bg_tasks import register_qthread
from ..constants import DARK
from ..i18n import T
from ..icons import FIF
from ..spellcheck import (
    CATALOG, DictionaryDownloader, chosen_languages, get_checker, installed_languages, language_name,
    set_chosen_languages,
)
from ..widgets_qt import HOTSButton, HOTSDialog
from .account_page import _field

_running: set = set()          # keeps a download alive even if the window is closed meanwhile


class DictionaryDialog(HOTSDialog):
    """Lists every language that can be downloaded and installs the one that is picked."""

    def __init__(self, parent):
        super().__init__(parent, T("spell_dlg_title"), min_width=440, min_height=460)
        cl = self.body_layout
        cl.setContentsMargins(18, 14, 18, 14)
        cl.setSpacing(10)
        self._busy = ""

        info = QLabel(T("spell_dlg_info"))
        info.setWordWrap(True)
        info.setStyleSheet(f"color: {DARK['fg2']}; font-size: 9pt; background: transparent;")
        cl.addWidget(info)

        self._search = _field(T("spell_dlg_search"))
        self._search.textChanged.connect(self._filter)
        cl.addWidget(self._search)

        self._list = QListWidget()
        self._list.setSelectionMode(QAbstractItemView.SingleSelection)
        self._list.setStyleSheet(
            f"QListWidget {{ background: {DARK['indicator_bg']}; color: {DARK['fg']}; "
            f"border: 1px solid {DARK['border']}; border-radius: 6px; padding: 4px; outline: 0; }}"
            "QListWidget::item { padding: 6px 8px; border-radius: 5px; }"
            f"QListWidget::item:hover {{ background: {DARK['panel_bg_alt']}; }}"
            f"QListWidget::item:selected {{ background: {DARK['sel_bg']}; color: {DARK['sel_fg']}; }}"
        )
        names = {code: language_name(code) for code in CATALOG}
        for code in sorted(CATALOG, key=lambda c: names[c].lower()):
            item = QListWidgetItem()
            item.setData(Qt.UserRole, code)
            item.setData(Qt.UserRole + 1, f"{names[code]} {code}".lower())
            item.setData(Qt.UserRole + 2, names[code])
            self._list.addItem(item)
        self._refresh_items()
        self._list.itemDoubleClicked.connect(lambda _i: self._download())
        self._list.currentItemChanged.connect(lambda *_: self._sync_button())
        cl.addWidget(self._list, 1)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setStyleSheet(f"color: {DARK['fg2']}; font-size: 9pt; background: transparent;")
        cl.addWidget(self._status)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        self._get = HOTSButton(FIF.DOWNLOAD, "#ffffff", T("spell_download"), accent=True)
        self._get.fit_to_content(min_width=130)
        self._get.clicked.connect(self._download)
        row.addWidget(self._get)
        done = HOTSButton(FIF.ACCEPT, DARK["accent"], T("btn_ok"))
        done.fit_to_content(min_width=110)
        done.clicked.connect(self.accept)
        row.addWidget(done)
        cl.addLayout(row)

        self.resize(480, 560)
        self.center_on_parent()
        self._search.setFocus()
        self._sync_button()

    def _refresh_items(self):
        have = installed_languages()
        for i in range(self._list.count()):
            item = self._list.item(i)
            code = item.data(Qt.UserRole)
            state = T("spell_installed") if code in have else T("spell_ram", mb=CATALOG[code])
            item.setText(f"{item.data(Qt.UserRole + 2)}   ·   {state}")
            item.setData(Qt.UserRole + 3, code in have)

    def _filter(self, text: str):
        needle = text.strip().lower()
        for i in range(self._list.count()):
            item = self._list.item(i)
            item.setHidden(bool(needle) and needle not in item.data(Qt.UserRole + 1))

    def _sync_button(self):
        item = self._list.currentItem()
        self._get.setEnabled(bool(item) and not self._busy and not item.data(Qt.UserRole + 3))

    def _download(self):
        item = self._list.currentItem()
        if item is None or self._busy or item.data(Qt.UserRole + 3):
            return
        code = item.data(Qt.UserRole)
        self._busy = code
        self._status.setText(T("spell_downloading", name=item.data(Qt.UserRole + 2)))
        self._sync_button()
        worker = DictionaryDownloader(code)
        _running.add(worker)
        register_qthread(worker)
        worker.finished.connect(lambda w=worker: _running.discard(w))
        worker.finished_ok.connect(self._on_done)
        worker.failed.connect(self._on_failed)
        worker.start()

    def _on_done(self, code: str):
        self._busy = ""
        chosen = chosen_languages()
        if code not in chosen:
            set_chosen_languages(chosen + [code])
        get_checker().refresh()
        self._refresh_items()
        self._status.setText(T("spell_done", name=language_name(code)))
        self._sync_button()

    def _on_failed(self, code: str, reason: str):
        self._busy = ""
        self._status.setText(T("spell_failed", name=language_name(code), reason=reason))
        self._sync_button()
