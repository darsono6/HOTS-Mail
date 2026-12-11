from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QHBoxLayout, QLabel, QListWidget

from ..constants import DARK, load_blocked_senders, save_blocked_senders
from ..i18n import T
from ..icons import FIF
from ..widgets_qt import HOTSButton, HOTSDialog


class BlockedSendersDialog(HOTSDialog):

    def __init__(self, parent):
        super().__init__(parent, T("blocked_dlg_title"), min_width=440, min_height=380)
        cl = self.body_layout
        cl.setContentsMargins(18, 14, 18, 14)
        cl.setSpacing(10)

        info = QLabel(T("blocked_dlg_info"))
        info.setWordWrap(True)
        info.setStyleSheet(f"color: {DARK['fg2']}; font-size: 9pt; background: transparent;")
        cl.addWidget(info)

        self._list = QListWidget()
        self._list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self._list.setStyleSheet(
            f"QListWidget {{ background: {DARK['indicator_bg']}; color: {DARK['fg']}; "
            f"border: 1px solid {DARK['border']}; border-radius: 6px; padding: 4px; outline: 0; }}"
            "QListWidget::item { padding: 6px 8px; border-radius: 5px; }"
            f"QListWidget::item:hover {{ background: {DARK['panel_bg_alt']}; }}"
            f"QListWidget::item:selected {{ background: {DARK['sel_bg']}; color: {DARK['sel_fg']}; }}"
        )
        self._list.addItems(sorted(load_blocked_senders()))
        self._list.itemSelectionChanged.connect(self._sync_button)
        cl.addWidget(self._list, 1)

        self._empty = QLabel(T("blocked_dlg_empty"))
        self._empty.setStyleSheet(f"color: {DARK['fg2']}; font-size: 9pt; background: transparent;")
        cl.addWidget(self._empty)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        self._unblock = HOTSButton(FIF.DELETE, "#ffffff", T("blocked_unblock"), accent=True)
        self._unblock.fit_to_content(min_width=130)
        self._unblock.clicked.connect(self._remove_selected)
        row.addWidget(self._unblock)
        done = HOTSButton(FIF.ACCEPT, DARK["accent"], T("btn_ok"))
        done.fit_to_content(min_width=110)
        done.clicked.connect(self.accept)
        row.addWidget(done)
        cl.addLayout(row)

        self.resize(480, 460)
        self.center_on_parent()
        self._sync_button()

    def _sync_button(self):
        self._unblock.setEnabled(bool(self._list.selectedItems()))
        self._empty.setVisible(self._list.count() == 0)

    def _remove_selected(self):
        gone = {item.text() for item in self._list.selectedItems()}
        if not gone:
            return
        save_blocked_senders([x for x in load_blocked_senders() if x not in gone])
        for item in self._list.selectedItems():
            self._list.takeItem(self._list.row(item))
        self._sync_button()
