import os
import webbrowser

from PySide6.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QWidget, QFrame, QScrollArea, QPushButton, QSlider,
    QGraphicsOpacityEffect, QLineEdit, QSizePolicy,
)
from PySide6.QtCore import Qt, QRectF, QRegularExpression, QSize, QTimer, Signal
from PySide6.QtGui import QColor, QConicalGradient, QPainter, QPen, QRegularExpressionValidator

from .. import accounts, autostart, db, mailto, sender_icons, sounds, weather
from ..contact_photo import refresh_account_avatars
from ..home_page import Elided
from ..icons import FIF
from ..ui_parts import IconWidget
from ..constants import (
    DARK, ACCENT_PRESETS_DARK, ACCENT_PRESETS_LIGHT, ACRYLIC_SUPPORTED, DEFAULT_EFFECTS, DEFAULT_MATERIAL,
    DEFAULT_TRANSPARENCY, EFFECTS, MATERIAL, accent_rgba, clamp_transparency, saved_glow, valid_accent,
    valid_material, valid_theme, clamp_hue, set_custom_accent, load_settings, save_settings, updates_on_startup, setting_flag,
    undo_send_seconds, UNDO_SEND_CHOICES, PREFETCH_DAYS_CHOICES, prefetch_days, USER_WALLPAPER_DIR, WALLPAPER_MINUTES_CHOICES, wallpaper_minutes, AFTER_REMOVE_CHOICES,
)
from ..widgets_qt import (
    attach_label_context_menu,
    HOTSPage, HOTSDialog, HOTSButton, HOTSSwitch, colored_svg_icon, attach_fluent_tip, SmoothWheel,
    attach_line_edit_context_menu, HOTSContextMenu,
)
from ..errors import friendly
from ..i18n import T, LANGUAGES, current_lang
from ..bg_tasks import register_qthread, is_shutting_down
from ..password_utils import hash_password, verify_password
from ..spellcheck import chosen_languages, get_checker, installed_languages, language_name, set_chosen_languages, status as spell_status

from ._about_shared import APP_VERSION, _UpdateCheckWorker, _DownloadWorker, _parse_version
from .password_dialog import _pass_field
from .blocked_dialog import BlockedSendersDialog
from .spell_dialog import DictionaryDialog

_ACCENT_LABEL_KEYS = {
    "gold": "acc_gold",
    "red": "acc_red",
    "green": "acc_green",
    "blue": "acc_blue",
    "teal": "acc_teal",
    "graphite": "acc_graphite",
    "custom": "acc_custom",
}


def _title_label(text: str) -> Elided:
    lbl = Elided(text)
    lbl.setStyleSheet(f"color: {DARK['fg']}; font-size: 12pt; background: transparent; border: none;")
    return lbl


def _desc_label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    lbl.setStyleSheet(f"color: {DARK['fg2']}; font-size: 8pt; background: transparent; border: none;")
    return lbl


def _human_size(n: int) -> str:
    if n >= 1 << 30:
        return f"{n / (1 << 30):.1f} GB"
    if n >= 1 << 20:
        return f"{n / (1 << 20):.0f} MB"
    return f"{max(1, n >> 10)} KB"


def _one_line_desc(text: str) -> Elided:
    lbl = Elided()
    lbl.set_full(text)
    lbl.setStyleSheet(f"color: {DARK['fg2']}; font-size: 8pt; background: transparent; border: none;")
    return lbl


def _row_label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setMinimumWidth(110)
    lbl.setStyleSheet(f"color: {DARK['fg']}; font-size: 9.5pt; background: transparent; border: none;")
    return lbl


def _field_label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setStyleSheet(f"color: {DARK['fg']}; font-size: 9pt; background: transparent; border: none;")
    return lbl


def _rgb(hex_color: str):
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


class _Choice(QPushButton):
    def __init__(self, text: str, icon=None, min_width: int = 0):
        super().__init__(text)
        self._icon = icon
        self._selected = False
        self.setFixedHeight(34)
        if min_width:
            self.setMinimumWidth(min_width)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setIconSize(QSize(15, 15))
        self._apply()

    def set_selected(self, selected: bool):
        if selected != self._selected:
            self._selected = selected
            self._apply()

    def _apply(self):
        if self._selected:
            qss = (
                f"QPushButton {{ background-color: {accent_rgba(0.28)}; border: 1px solid {accent_rgba(0.55)}; "
                f"border-radius: 6px; color: #ffffff; font-size: 9pt; font-weight: 600; padding: 0px 14px; }}"
                f"QPushButton:hover {{ background-color: {accent_rgba(0.42)}; border-color: {accent_rgba(0.85)}; }}"
            )
            icon_color = QColor("#ffffff")
        else:
            r, g, b = _rgb(DARK["fg2"])
            qss = (
                f"QPushButton {{ background-color: rgba({r},{g},{b},18); border: 1px solid rgba({r},{g},{b},55); "
                f"border-radius: 6px; color: {DARK['fg']}; font-size: 9pt; padding: 0px 14px; }}"
                f"QPushButton:hover {{ background-color: rgba({r},{g},{b},50); border-color: rgba({r},{g},{b},115); }}"
            )
            icon_color = QColor(DARK["fg2"])
        self.setStyleSheet(qss)
        if self._icon is not None:
            self.setIcon(colored_svg_icon(self._icon, icon_color, sizes=(15,)))


def _parse_time(text: str):
    """'9', '930', '9:30' or '09:30' -> 'HH:MM'; None when it is not a valid time of day."""
    text = text.strip()
    if ":" in text:
        h, _, m = text.partition(":")
    elif len(text) > 2:
        h, m = text[:-2], text[-2:]
    else:
        h, m = text, "0"
    m = m or "0"
    if not (h.isdigit() and m.isdigit()):
        return None
    h, m = int(h), int(m)
    return f"{h:02d}:{m:02d}" if h < 24 and m < 60 else None


class _TimeField(QLineEdit):
    committed = Signal(str)

    def __init__(self, value: str):
        super().__init__(value)
        self._value = value
        self._edited = False
        self.textEdited.connect(lambda _text: setattr(self, "_edited", True))
        self.setFixedSize(76, 34)
        self.setMaxLength(5)
        self.setAlignment(Qt.AlignCenter)
        self.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,2}:?\d{0,2}"), self))
        self.setStyleSheet(
            f"QLineEdit {{ background-color: {DARK['indicator_bg']}; color: {DARK['fg']}; "
            f"border: 1px solid {DARK['border']}; border-radius: 6px; padding: 0px 6px; font-size: 9.5pt; }}"
            f"QLineEdit:focus {{ border: 1px solid {DARK['accent']}; background-color: {DARK['panel_bg_strong']}; }}"
        )
        self.editingFinished.connect(self._commit)
        attach_line_edit_context_menu(self)

    def _commit(self):
        parsed = _parse_time(self.text())
        if parsed is not None and (parsed != self._value or self._edited):
            self._value = parsed
            self.committed.emit(parsed)
        self._edited = False
        self.setText(self._value)


class _Swatch(QPushButton):
    def __init__(self, rainbow: bool = False):
        super().__init__()
        self._rainbow = rainbow
        self._color = QColor("#888888")
        self._selected = False
        self._hover = False
        self.setFixedSize(34, 34)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

    def set_state(self, color_hex: str, selected: bool):
        self._color = QColor(color_hex)
        self._selected = selected
        self.update()

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bg = QColor(self._color)
        bg.setAlpha(54 if self._hover else (46 if self._selected else 18))
        border = QColor(self._color)
        border.setAlpha(230 if self._selected else (130 if self._hover else 55))
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(border, 1.5 if self._selected else 1.0))
        p.setBrush(bg)
        p.drawRoundedRect(rect, 6, 6)
        p.setPen(Qt.NoPen)
        brush = self._color
        if self._rainbow:
            brush = QConicalGradient(rect.center(), 90)
            for i in range(7):
                brush.setColorAt(i / 6, QColor.fromHsv(i * 60 % 360, 200, 230))
        p.setBrush(brush)
        radius = 7.0 if self._selected else 5.5
        p.drawEllipse(rect.center(), radius, radius)
        p.end()


def _transparent_panel() -> QWidget:
    panel = QWidget()
    panel.setStyleSheet("background: transparent; border: none;")
    return panel


class _Header(QWidget):
    clicked = Signal()

    def __init__(self, clickable: bool):
        super().__init__()
        self._clickable = clickable
        self.setStyleSheet("background: transparent; border: none;")
        if clickable:
            self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, event):
        if self._clickable and event.button() == Qt.LeftButton:
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if (self._clickable and event.button() == Qt.LeftButton
                and self.rect().contains(event.position().toPoint())):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class _Card(QFrame):
    expanded = Signal(object)

    HEADER_HEIGHT = 72

    def __init__(self, icon, title: str, sub: QWidget, clickable: bool):
        super().__init__()
        self.setObjectName("optCard")
        self.setStyleSheet(
            f"QFrame#optCard {{ background: {DARK['panel_bg']}; border: 1px solid {DARK['border_faint']}; "
            f"border-radius: 6px; }}"
        )
        self._expanded = False
        self._panel = None
        self._sep = None
        self._chevron = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._outer = outer

        self.header = _Header(clickable)
        self.header.setFixedHeight(self.HEADER_HEIGHT)
        h = QHBoxLayout(self.header)
        h.setContentsMargins(16, 0, 16, 0)
        h.setSpacing(10)
        self._header_lay = h

        ico = IconWidget(icon)
        ico.setFixedSize(20, 20)
        ico.setIcon(colored_svg_icon(icon, QColor(DARK["accent"]), sizes=(20,)))
        h.addWidget(ico, 0, Qt.AlignVCenter)

        col = QVBoxLayout()
        col.setSpacing(2)
        col.addStretch()
        self._title_lbl = _title_label(title)
        col.addWidget(self._title_lbl)
        col.addWidget(sub)
        col.addStretch()
        h.addLayout(col, 1)

        outer.addWidget(self.header)

    def set_title(self, text: str):
        self._title_lbl.set_full(text)

    def add_side(self, widget: QWidget):
        self._header_lay.addWidget(widget, 0, Qt.AlignVCenter)

    def _add_chevron(self):
        btn = HOTSButton(FIF.CHEVRON_RIGHT_MED, DARK["fg2"], "", accent=False, glyph_color=DARK["accent"])
        btn.setFixedWidth(44)
        self.add_side(btn)
        self._chevron = btn
        return btn

    def make_navigable(self, callback):
        btn = self._add_chevron()
        btn.clicked.connect(callback)
        self.header.clicked.connect(callback)

    def make_expandable(self, panel: QWidget):
        btn = self._add_chevron()
        btn.clicked.connect(self.toggle)
        self.header.clicked.connect(self.toggle)

        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background: {DARK['border_faint']}; border: none;")
        sep.setVisible(False)
        self._outer.addWidget(sep)
        self._sep = sep

        panel.setVisible(False)
        self._outer.addWidget(panel)
        self._panel = panel

    def is_expanded(self) -> bool:
        return self._expanded

    def toggle(self):
        self.set_expanded(not self._expanded)

    def set_expanded(self, expanded: bool):
        if expanded == self._expanded:
            return
        self._expanded = expanded
        self._panel.setVisible(expanded)
        self._sep.setVisible(expanded)
        self._chevron.set_icon(
            FIF.CHEVRON_DOWN_MED if expanded else FIF.CHEVRON_RIGHT_MED,
            color=DARK["fg2"], glyph_color=DARK["accent"],
        )
        if expanded:
            self.expanded.emit(self)


class OptionsPage(HOTSPage):
    def __init__(self, parent=None, on_account_add=None, on_account_edit=None, on_account_clear=None,
                 on_account_free=None, on_account_remove=None, on_about=None, on_support=None, on_language=None, on_appearance=None,
                 on_live_glow=None, on_live_transparency=None, on_restart=None, get_password_hash=None,
                 set_password_hash=None, on_weather=None):
        super().__init__("optionsInterface", FIF.SETTING, T("btn_options"), parent)
        self._update_worker = None
        self._download_worker = None
        self._known_update_url = None
        self._known_update_asset = None
        self._on_language = on_language
        self._on_appearance = on_appearance
        self._on_live_glow = on_live_glow
        self._on_live_transparency = on_live_transparency
        self._on_restart = on_restart
        self._on_weather = on_weather
        self._get_password_hash = get_password_hash
        self._set_password_hash = set_password_hash
        self._pw_hash = ""
        self._on_account_add = on_account_add
        self._on_account_edit = on_account_edit
        self._on_account_clear = on_account_clear
        self._on_account_free = on_account_free
        self._on_account_remove = on_account_remove
        self._accounts_state = None
        self._build(on_about, on_support)

    def refresh_content(self):
        self._refresh_password_state()
        self.refresh_accounts()

    def _build_accounts_panel(self) -> QWidget:
        panel = _transparent_panel()
        v = QVBoxLayout(panel)
        v.setContentsMargins(16, 12, 16, 14)
        v.setSpacing(10)
        self._accounts_lay = QVBoxLayout()
        self._accounts_lay.setSpacing(8)
        v.addLayout(self._accounts_lay)
        add = HOTSButton(FIF.ADD, "#ffffff", T("mail_add_account"), accent=True)
        add.fit_to_content(min_width=150)
        add.clicked.connect(lambda: self._on_account_add())
        v.addWidget(add, 0, Qt.AlignLeft)
        return panel

    def refresh_accounts(self):
        shown = [(acc, f"{acc.email if acc.name else acc.imap_host} · {_human_size(db.disk_usage(acc.email))}")
                 for acc in accounts.load_accounts()]
        logos_size = _human_size(sender_icons.logos_size())
        state = ([(acc.email, acc.name, text) for acc, text in shown], logos_size)
        if state == self._accounts_state:
            return          # the page is shown again (e.g. after minimising): nothing changed, nothing to redraw
        self._accounts_state = state
        lay = self._accounts_lay
        while lay.count():
            widget = lay.takeAt(0).widget()
            if widget is not None:
                widget.hide()           # a visible widget detached from its parent would flash as a window
                widget.setParent(None)
                widget.deleteLater()
        for acc, text in shown:
            card = _Card(FIF.MAIL, acc.name or acc.email, _one_line_desc(text), clickable=False)
            for icon, color, tip, action in (
                (FIF.CUT, DARK["fg2"], T("opt_acc_free"),
                 lambda e=acc.email: self._confirm_account(e, "opt_acc_free_msg", self._on_account_free)),
                (FIF.BROOM, DARK["fg2"], T("opt_acc_clear"),
                 lambda e=acc.email: self._confirm_account(e, "opt_acc_clear_msg", self._on_account_clear)),
                (FIF.EDIT, DARK["fg2"], T("mail_edit_account"), lambda e=acc.email: self._on_account_edit(e)),
                (FIF.DELETE, DARK["red"], T("acc_btn_remove"),
                 lambda e=acc.email: self._confirm_account(e, "acc_remove_msg", self._on_account_remove)),
            ):
                btn = HOTSButton(icon, color, "", accent=False, glyph_color=DARK["accent"] if color == DARK["fg2"] else color)
                btn.setFixedWidth(44)
                attach_fluent_tip(btn, tip)
                btn.clicked.connect(lambda _c=False, a=action: a())
                card.add_side(btn)
            lay.addWidget(card)
        logos = _Card(FIF.PHOTO, T("opt_logos_title"),
                      _one_line_desc(T("opt_logos_desc", size=logos_size)), clickable=False)
        btn = HOTSButton(FIF.BROOM, DARK["fg2"], "", accent=False, glyph_color=DARK["accent"])
        btn.setFixedWidth(44)
        attach_fluent_tip(btn, T("opt_logos_clear"))
        btn.clicked.connect(lambda _c=False: (sender_icons.clear_logos(), self.refresh_accounts()))
        logos.add_side(btn)
        lay.addWidget(logos)

    def _confirm_account(self, email: str, message_key: str, callback):
        if HOTSDialog.ask(self, email, T(message_key)):
            callback(email)
            self.refresh_accounts()

    def _build(self, on_about, on_support):
        cl = self.content_layout

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        SmoothWheel(scroll)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(12)

        account = _Card(FIF.MAIL, T("opt_account"), _desc_label(T("opt_account_desc")), clickable=True)
        account.make_expandable(self._build_accounts_panel())
        lay.addWidget(account)

        about = _Card(FIF.INFO, T("opt_about"), _desc_label(T("opt_about_desc")), clickable=True)
        about.make_navigable(on_about)
        lay.addWidget(about)

        support = _Card(FIF.HEART, T("opt_support"), _desc_label(T("opt_support_desc")), clickable=True)
        support.make_navigable(on_support)
        lay.addWidget(support)

        self._pw_card = _Card(FIF.FINGERPRINT, T("opt_pass_off"), _desc_label(T("opt_password_desc")), clickable=True)
        self._pw_card.make_expandable(self._build_password_panel())
        lay.addWidget(self._pw_card)

        language = _Card(FIF.LANGUAGE, T("opt_language"), _desc_label(T("opt_language_desc")), clickable=True)
        language.make_expandable(self._build_language_panel())
        lay.addWidget(language)

        spell = _Card(FIF.EDIT, T("opt_spell"), _desc_label(T("opt_spell_desc")), clickable=True)
        spell.make_expandable(self._build_spell_panel())
        lay.addWidget(spell)

        appearance = _Card(FIF.PALETTE, T("opt_appearance"), _desc_label(T("opt_appearance_desc")), clickable=True)
        appearance.make_expandable(self._build_appearance_panel())
        lay.addWidget(appearance)

        notifications = _Card(FIF.QUIET_HOURS, T("opt_notifications"), _desc_label(T("opt_notifications_desc")),
                              clickable=True)
        notifications.make_expandable(self._build_notify_panel())
        lay.addWidget(notifications)

        home = _Card(FIF.HOME, T("opt_home"), _desc_label(T("opt_home_desc")), clickable=True)
        home.make_expandable(self._build_home_panel())
        lay.addWidget(home)

        focus = _Card(FIF.BRIGHTNESS, T("opt_focus"), _desc_label(T("opt_focus_desc")), clickable=True)
        focus.make_expandable(self._build_focus_panel())
        lay.addWidget(focus)

        advanced = _Card(FIF.SETTING, T("opt_advanced"), _desc_label(T("opt_advanced_desc")), clickable=True)
        advanced.make_expandable(self._build_advanced_panel())
        lay.addWidget(advanced)

        expandable = self._expandable = (account, self._pw_card, language, spell, appearance, notifications, home,
                                         focus, advanced)
        for card in expandable:
            card.expanded.connect(
                lambda opened, cards=expandable: [c.set_expanded(False) for c in cards if c is not opened])

        lay.addWidget(self._build_updates_card())
        lay.addStretch()

        scroll.setWidget(inner)
        cl.addWidget(scroll, 1)

        self._refresh_password_state()
        self.refresh_accounts()

    def _build_password_panel(self) -> QWidget:
        panel = _transparent_panel()
        v = QVBoxLayout(panel)
        v.setContentsMargins(16, 12, 16, 14)
        v.setSpacing(8)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        self._pw_grid = grid

        self._pw_old = _pass_field()
        self._pw_new = _pass_field()
        self._pw_rep = _pass_field()
        self._pw_old_lbl = _field_label(T("pwd_lbl_current"))
        fields = (
            (self._pw_old_lbl, self._pw_old),
            (_field_label(T("pwd_lbl_new")), self._pw_new),
            (_field_label(T("pwd_lbl_repeat")), self._pw_rep),
        )
        for col, (lbl, edit) in enumerate(fields):
            grid.addWidget(lbl, 0, col)
            grid.addWidget(edit, 1, col)
            grid.setColumnStretch(col, 1)
        v.addLayout(grid)

        row = QHBoxLayout()
        row.setSpacing(8)
        self._pw_err = QLabel("")
        self._pw_err.setWordWrap(True)
        self._pw_err.setStyleSheet("color: #ff6060; font-size: 8pt; background: transparent; border: none;")
        row.addWidget(self._pw_err, 1)

        self._pw_save = HOTSButton(FIF.SAVE, "#ffffff", T("pwd_btn_set"), accent=True)
        self._pw_save.fit_to_content(min_width=100)
        self._pw_save.clicked.connect(self._save_password)
        row.addWidget(self._pw_save)

        self._pw_remove = HOTSButton(FIF.DELETE, DARK["red"], T("pwd_btn_remove"))
        self._pw_remove.fit_to_content(min_width=100)
        self._pw_remove.clicked.connect(self._remove_password)
        row.addWidget(self._pw_remove)
        v.addLayout(row)

        self._pw_rep.returnPressed.connect(self._save_password)
        return panel

    def _refresh_password_state(self):
        if not hasattr(self, "_pw_card"):
            return
        self._pw_hash = self._get_password_hash() if self._get_password_hash is not None else ""
        has = bool(self._pw_hash)
        self._pw_card.set_title(T("opt_pass_on") if has else T("opt_pass_off"))
        self._pw_old_lbl.setVisible(has)
        self._pw_old.setVisible(has)
        self._pw_remove.setVisible(has)
        self._pw_grid.setColumnStretch(0, 1 if has else 0)
        for edit in (self._pw_old, self._pw_new, self._pw_rep):
            edit.clear()
        self._pw_err.setText("")

    def _password_error(self, key: str, focus=None, clear=None):
        self._pw_err.setText(T(key))
        if clear is not None:
            clear.clear()
        if focus is not None:
            focus.setFocus()

    def _check_current_password(self, missing_key: str) -> bool:
        if not self._pw_hash:
            return True
        current = self._pw_old.text()
        if not current:
            self._password_error(missing_key, focus=self._pw_old)
            return False
        if not verify_password(current, self._pw_hash):
            self._password_error("pwd_err_wrong", focus=self._pw_old, clear=self._pw_old)
            return False
        return True

    def _save_password(self):
        if not self._check_current_password("pwd_err_no_current"):
            return
        new_val = self._pw_new.text()
        if not new_val:
            self._password_error("pwd_err_empty", focus=self._pw_new)
            return
        if len(new_val) < 4:
            self._password_error("pwd_err_too_short", focus=self._pw_new)
            return
        if new_val != self._pw_rep.text():
            self._password_error("pwd_err_mismatch", focus=self._pw_rep, clear=self._pw_rep)
            return
        if self._set_password_hash is None or not self._set_password_hash(hash_password(new_val)):
            self._password_error("pwd_err_save_failed")
            return
        self._refresh_password_state()
        HOTSDialog.info(self, T("pwd_set_ok_title"), T("pwd_set_ok_msg"))

    def _remove_password(self):
        if not self._check_current_password("pwd_err_no_for_remove"):
            return
        if self._set_password_hash is None or not self._set_password_hash(""):
            self._password_error("pwd_err_save_failed")
            return
        self._refresh_password_state()
        HOTSDialog.info(self, T("pwd_remove_ok_title"), T("pwd_remove_ok_msg"))

    def _build_language_panel(self) -> QWidget:
        panel = _transparent_panel()
        row = QHBoxLayout(panel)
        row.setContentsMargins(16, 12, 16, 14)
        row.setSpacing(6)

        self._lang_btns = {}
        for code, name in LANGUAGES.items():
            btn = _Choice(code.upper(), min_width=56)
            attach_fluent_tip(btn, name)
            btn.clicked.connect(lambda _c=False, c=code: self._select_language(c))
            row.addWidget(btn)
            self._lang_btns[code] = btn
        row.addStretch()
        self._restyle_languages()
        return panel

    def _restyle_languages(self):
        active = current_lang()
        for code, btn in self._lang_btns.items():
            btn.set_selected(code == active)

    def _select_language(self, code: str):
        if code != current_lang() and self._on_language is not None:
            self._on_language(code)
        self._restyle_languages()

    def _build_spell_panel(self) -> QWidget:
        panel = QWidget()
        v = QVBoxLayout(panel)
        v.setContentsMargins(18, 10, 18, 14)
        v.setSpacing(10)

        self._spell_cb = HOTSSwitch(T("opt_spell_on"), font_pt=9, spacing=10)
        self._spell_cb.setChecked(setting_flag(load_settings(), "spellcheck", True))
        self._spell_cb.toggled.connect(self._set_spell_enabled)
        v.addWidget(self._spell_cb)

        self._spell_status = _desc_label("")
        self._spell_status.setWordWrap(True)
        attach_label_context_menu(self._spell_status)
        v.addWidget(self._spell_status)
        self._refresh_spell_status()

        langs = QHBoxLayout()
        langs.setSpacing(12)
        langs_lbl = _row_label(T("opt_spell_langs"))
        langs_lbl.setMinimumWidth(190)
        langs.addWidget(langs_lbl)
        self._spell_btn = _Choice("", min_width=150)
        self._spell_btn.clicked.connect(self._open_spell_menu)
        langs.addWidget(self._spell_btn)
        langs.addStretch()
        v.addLayout(langs)
        self._fill_spell_languages()

        row = QHBoxLayout()
        more = HOTSButton(FIF.ADD, DARK["accent"], T("opt_spell_more"))
        more.fit_to_content(min_width=150)
        more.clicked.connect(self._open_dictionaries)
        row.addWidget(more)
        row.addStretch()
        v.addLayout(row)

        v.addWidget(_desc_label(T("opt_spell_ram")))
        return panel

    def _refresh_spell_status(self):
        key, args = spell_status()
        problem = key != "spell_status_ok"
        self._spell_status.setText(T(key, **args))
        self._spell_status.setStyleSheet(
            f"color: {DARK['red'] if problem else DARK['fg2']}; font-size: 9pt; background: transparent;")

    def _fill_spell_languages(self):
        names = [language_name(c) for c in chosen_languages()]
        if not names:
            text = T("opt_spell_none")
        elif len(names) > 2:
            text = f"{names[0]}, {names[1]} +{len(names) - 2}"
        else:
            text = ", ".join(names)
        self._spell_btn.setText(f"{text}  \u25be")

    def _open_spell_menu(self):
        installed = installed_languages()
        if not installed:
            self._open_dictionaries()
            return
        chosen = chosen_languages()
        self._spell_menu = HOTSContextMenu(self._spell_btn, [
            (FIF.ACCEPT if code in chosen else FIF.LANGUAGE, DARK["accent"], language_name(code),
             lambda c=code: self._toggle_spell_language(c))
            for code in installed])
        self._spell_menu.popup(self._spell_btn.mapToGlobal(self._spell_btn.rect().bottomLeft()))

    def _toggle_spell_language(self, code: str):
        chosen = chosen_languages()
        if code in chosen:
            chosen.remove(code)
        else:
            chosen.append(code)
        set_chosen_languages(chosen)
        self._fill_spell_languages()
        get_checker().refresh()

    def _set_spell_enabled(self, enabled: bool):
        self._save_flag("spellcheck", enabled)
        get_checker().refresh()

    def _open_dictionaries(self):
        DictionaryDialog(self).exec()
        self._fill_spell_languages()
        get_checker().refresh()
        self._refresh_spell_status()

    def _build_hue_row(self) -> QWidget:
        self._hue_row = _transparent_panel()
        row = QHBoxLayout(self._hue_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        row.addWidget(_row_label(T("app_hue_label")))
        self._hue_slider = QSlider(Qt.Horizontal)
        self._hue_slider.setRange(0, 359)
        self._hue_slider.setValue(self._ap["accent_hue"])
        self._hue_slider.setCursor(Qt.PointingHandCursor)
        self._hue_slider.setFixedHeight(24)
        self._hue_slider.valueChanged.connect(self._on_hue_changed)
        self._hue_slider.sliderReleased.connect(self._flush_appearance)
        row.addWidget(self._hue_slider, 1)
        row.addSpacing(40)
        return self._hue_row

    def _restyle_hue(self, color: str):
        stops = ", ".join(f"stop:{i / 6:.3f} {QColor.fromHsv(i * 60 % 360, 200, 230).name()}" for i in range(7))
        self._hue_slider.setStyleSheet(
            f"QSlider::groove:horizontal {{ height: 8px; border-radius: 4px; "
            f"background: qlineargradient(x1:0, y1:0, x2:1, y2:0, {stops}); }}"
            f"QSlider::handle:horizontal {{ background: {color}; border: 2px solid {DARK['fg']}; "
            f"width: 14px; height: 14px; margin: -5px 0; border-radius: 9px; }}"
        )

    def _on_hue_changed(self, value: int):
        self._ap["accent_hue"] = value
        set_custom_accent(value)
        self._restyle_appearance()
        self._ap_timer.start()

    def _build_appearance_panel(self) -> QWidget:
        s = load_settings()
        self._ap = {
            "accent_color": valid_accent(s.get("accent_color")),
            "accent_hue": clamp_hue(s.get("accent_hue")),
            "theme": valid_theme(s.get("theme")),
            "glow": saved_glow(s),
            "transparency": clamp_transparency(s.get("transparency", DEFAULT_TRANSPARENCY)),
            "material": valid_material(s.get("material", DEFAULT_MATERIAL)),
            "effects": s.get("effects", DEFAULT_EFFECTS) is not False,
        }
        self._ap_initial = dict(self._ap)

        panel = _transparent_panel()
        v = QVBoxLayout(panel)
        v.setContentsMargins(16, 12, 16, 14)
        v.setSpacing(10)

        theme_row = QHBoxLayout()
        theme_row.setSpacing(6)
        theme_lbl = _row_label(T("app_theme_label"))
        theme_row.addWidget(theme_lbl)
        self._theme_btns = {}
        for key, label_key, icon in (
            ("dark", "app_theme_dark", FIF.QUIET_HOURS),
            ("light", "app_theme_light", FIF.BRIGHTNESS),
        ):
            btn = _Choice(T(label_key), icon, min_width=96)
            btn.clicked.connect(lambda _c=False, k=key: self._set_theme(k))
            theme_row.addWidget(btn)
            self._theme_btns[key] = btn
        theme_row.addStretch()

        self._swatch_btns = {}
        for key in ACCENT_PRESETS_DARK:
            btn = _Swatch(rainbow=key == "custom")
            attach_fluent_tip(btn, T(_ACCENT_LABEL_KEYS.get(key, key)))
            btn.clicked.connect(lambda _c=False, k=key: self._set_accent(k))
            theme_row.addWidget(btn)
            self._swatch_btns[key] = btn
        v.addLayout(theme_row)
        v.addWidget(self._build_hue_row())

        dependents = []

        material_row = QHBoxLayout()
        material_row.setSpacing(6)
        self._material_btns = {}
        if ACRYLIC_SUPPORTED:
            mat_lbl = _row_label(T("app_material_label"))
            material_row.addWidget(mat_lbl)
            dependents.append((mat_lbl, "effects"))
            for key, label_key in (("mica", "app_material_mica"), ("acrylic", "app_material_acrylic")):
                btn = _Choice(T(label_key), min_width=96)
                btn.clicked.connect(lambda _c=False, k=key: self._set_material(k))
                material_row.addWidget(btn)
                dependents.append((btn, "effects"))
                self._material_btns[key] = btn
        material_row.addStretch()

        self._effects_cb = HOTSSwitch(T("app_effects_label"), font_pt=9, spacing=10)
        self._effects_cb.setChecked(self._ap["effects"])
        self._effects_cb.toggled.connect(self._set_effects)
        material_row.addWidget(self._effects_cb)
        v.addLayout(material_row)

        self._glow_lbl, self._glow_slider, self._glow_value = self._add_slider_row(
            v, T("app_glow_label"), self._ap["glow"], self._on_glow_changed)
        dependents += [(self._glow_lbl, "live"), (self._glow_slider, "live"), (self._glow_value, "live")]

        if ACRYLIC_SUPPORTED:
            self._trans_lbl, self._trans_slider, self._trans_value = self._add_slider_row(
                v, T("app_transparency_label"), self._ap["transparency"], self._on_transparency_changed)
            dependents += [(self._trans_lbl, "acrylic"), (self._trans_slider, "acrylic"), (self._trans_value, "acrylic")]

        self._ap_timer = QTimer(self)
        self._ap_timer.setSingleShot(True)
        self._ap_timer.setInterval(350)
        self._ap_timer.timeout.connect(self._commit_appearance)

        self._restart_row = _transparent_panel()
        restart_lay = QHBoxLayout(self._restart_row)
        restart_lay.setContentsMargins(0, 4, 0, 0)
        restart_lay.setSpacing(12)
        restart_lbl = _desc_label(T("app_restart_msg"))
        restart_lay.addWidget(restart_lbl, 1)
        restart_btn = HOTSButton(FIF.SYNC, "#ffffff", T("btn_restart_now"), accent=True)
        restart_btn.fit_to_content()
        restart_btn.clicked.connect(self._restart)
        restart_lay.addWidget(restart_btn)
        self._restart_row.setVisible(False)
        restart_policy = self._restart_row.sizePolicy()
        restart_policy.setRetainSizeWhenHidden(True)
        self._restart_row.setSizePolicy(restart_policy)
        v.addWidget(self._restart_row)

        self._effects_dependents = dependents
        self._effects_opacity = []
        for w, _kind in dependents:
            eff = QGraphicsOpacityEffect(w)
            w.setGraphicsEffect(eff)
            self._effects_opacity.append(eff)

        self._restyle_appearance()
        return panel

    def _build_wallpaper_rows(self, v):
        s = load_settings()
        interval_row = QHBoxLayout()
        interval_row.setSpacing(6)
        interval_row.addWidget(_row_label(T("opt_wallpaper_every")))
        self._wp_btn = _Choice("", min_width=190)
        self._wp_btn.clicked.connect(self._open_wallpaper_menu)
        interval_row.addWidget(self._wp_btn)
        interval_row.addStretch()
        v.addLayout(interval_row)
        self._restyle_wallpaper()

        random_row = QHBoxLayout()
        random_row.setSpacing(10)
        random_cb = HOTSSwitch(T("opt_wallpaper_random"), font_pt=9, spacing=10)
        random_cb.setChecked(setting_flag(s, "wallpaper_random", True))
        random_cb.toggled.connect(lambda checked: self._save_flag("wallpaper_random", checked))
        random_row.addWidget(random_cb)
        random_row.addStretch()
        folder_btn = _Choice(T("opt_wallpaper_folder"), FIF.FOLDER, min_width=150)
        folder_btn.clicked.connect(self._open_wallpaper_folder)
        random_row.addWidget(folder_btn)
        v.addLayout(random_row)
        v.addWidget(_desc_label(T("opt_wallpaper_hint")))

    @staticmethod
    def _wallpaper_label(minutes: int) -> str:
        if minutes == 0:
            return T("opt_wallpaper_launch")
        if minutes == 1440:
            return T("opt_wallpaper_daily")
        return T("opt_wallpaper_minutes", n=minutes)

    def _restyle_wallpaper(self):
        self._wp_btn.setText(f"{self._wallpaper_label(wallpaper_minutes(load_settings()))}  \u25be")

    def _open_wallpaper_menu(self):
        active = wallpaper_minutes(load_settings())
        self._wp_menu = HOTSContextMenu(self._wp_btn, [
            (FIF.ACCEPT if minutes == active else FIF.HISTORY, DARK["accent"], self._wallpaper_label(minutes),
             lambda m=minutes: self._set_wallpaper_minutes(m))
            for minutes in WALLPAPER_MINUTES_CHOICES])
        self._wp_menu.popup(self._wp_btn.mapToGlobal(self._wp_btn.rect().bottomLeft()))

    def _set_wallpaper_minutes(self, minutes: int):
        self._save_flag("wallpaper_minutes", minutes)
        self._restyle_wallpaper()

    def _open_wallpaper_folder(self):
        try:
            USER_WALLPAPER_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(str(USER_WALLPAPER_DIR))
        except OSError:
            pass

    def _restyle_appearance(self):
        ap = self._ap
        for key, btn in self._theme_btns.items():
            btn.set_selected(key == ap["theme"])

        presets = ACCENT_PRESETS_LIGHT if ap["theme"] == "light" else ACCENT_PRESETS_DARK
        for key, btn in self._swatch_btns.items():
            btn.set_state(presets[key]["accent"], key == ap["accent_color"])
        self._hue_row.setVisible(ap["accent_color"] == "custom")
        self._restyle_hue(presets["custom"]["accent"])

        for key, btn in self._material_btns.items():
            btn.set_selected(key == ap["material"])

        self._glow_value.setText(f"{ap['glow']}%")
        if ACRYLIC_SUPPORTED:
            self._trans_value.setText(f"{ap['transparency']}%")

        live = ap["effects"] and EFFECTS
        states = {
            "effects": ap["effects"],
            "live": live,
            "acrylic": live and ap["material"] == "acrylic" and MATERIAL == "acrylic",
        }
        for (w, kind), eff in zip(self._effects_dependents, self._effects_opacity):
            active = states[kind]
            w.setEnabled(active)
            eff.setOpacity(1.0 if active else 0.4)
            attach_fluent_tip(w, "" if active else T(self._inactive_tip_key(kind, ap)), width=260, delay_ms=400)

    @staticmethod
    def _inactive_tip_key(kind: str, ap: dict) -> str:
        if not ap["effects"]:
            return "app_tip_need_effects"
        if kind == "acrylic" and ap["material"] != "acrylic":
            return "app_tip_acrylic_only"
        return "app_tip_restart"

    def _set_theme(self, key: str):
        self._change_appearance(theme=key)

    def _set_accent(self, key: str):
        self._change_appearance(accent_color=key)

    def _set_material(self, key: str):
        self._change_appearance(material=key)

    def _set_effects(self, enabled: bool):
        self._change_appearance(effects=bool(enabled))

    def _change_appearance(self, **changes):
        if all(self._ap[k] == v for k, v in changes.items()):
            return
        self._ap.update(changes)
        self._restyle_appearance()
        self._commit_appearance()

    def _add_slider_row(self, layout, label_text: str, value: int, on_changed, on_released=None):
        row = QHBoxLayout()
        row.setSpacing(12)
        lbl = _row_label(label_text)
        value_lbl = QLabel()
        value_lbl.setMinimumWidth(40)
        value_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        value_lbl.setStyleSheet(
            f"color: {DARK['fg2']}; font-size: 9.5pt; background: transparent; border: none;")
        slider = QSlider(Qt.Horizontal)
        slider.setRange(0, 100)
        slider.setValue(value)
        slider.setCursor(Qt.PointingHandCursor)
        slider.setFixedHeight(24)
        slider.setStyleSheet(
            f"QSlider::groove:horizontal {{ height: 4px; background: {DARK['border']}; border-radius: 2px; }}"
            f"QSlider::sub-page:horizontal {{ background: {DARK['accent']}; border-radius: 2px; }}"
            f"QSlider::handle:horizontal {{ background: {DARK['accent']}; width: 14px; height: 14px; "
            f"margin: -5px 0; border-radius: 7px; }}"
        )
        slider.valueChanged.connect(on_changed)
        slider.sliderReleased.connect(on_released or self._flush_appearance)
        row.addWidget(lbl)
        row.addWidget(slider, 1)
        row.addWidget(value_lbl)
        layout.addLayout(row)
        return lbl, slider, value_lbl

    def _on_glow_changed(self, value: int):
        self._ap["glow"] = value
        self._glow_value.setText(f"{value}%")
        if self._on_live_glow is not None:
            self._on_live_glow(value)
        self._ap_timer.start()

    def _on_transparency_changed(self, value: int):
        self._ap["transparency"] = value
        self._trans_value.setText(f"{value}%")
        if self._on_live_transparency is not None:
            self._on_live_transparency(value)
        self._ap_timer.start()

    def _flush_appearance(self):
        self._ap_timer.stop()
        self._commit_appearance()

    def _commit_appearance(self):
        if self._on_appearance is not None:
            self._on_appearance(dict(self._ap))
        self._restart_row.setVisible(self._restart_needed())

    def _restart_needed(self) -> bool:
        keys = [k for k in self._ap if k != "glow"]
        if not (ACRYLIC_SUPPORTED and "acrylic" in (self._ap["material"], self._ap_initial["material"])):
            keys.remove("transparency")
        if self._ap["accent_color"] != "custom":
            keys.remove("accent_hue")
        return any(self._ap[k] != self._ap_initial[k] for k in keys)

    def _restart(self):
        self._ap_timer.stop()
        self._commit_appearance()
        if self._on_restart is not None:
            self._on_restart()

    def _build_notify_panel(self) -> QWidget:
        panel = QWidget()
        v = QVBoxLayout(panel)
        v.setContentsMargins(18, 10, 18, 14)
        v.setSpacing(10)
        settings = load_settings()
        self._notify_switches = {}
        for key, label, default in (("quiet_mode", "opt_quiet", False), ("quiet_hours", "opt_quiet_hours", False),
                                    ("notify", "opt_notify", True), ("notify_preview", "opt_notify_preview", True),
                                    ("auto_copy_code", "opt_auto_copy_code", False),
                                    ("sound_new", "opt_sound_new", True), ("sound_sent", "opt_sound_sent", True)):
            cb = HOTSSwitch(T(label), font_pt=9, spacing=10)
            cb.setChecked(setting_flag(settings, key, default))
            cb.toggled.connect(lambda checked, k=key: self._save_flag(k, checked))
            v.addWidget(cb)
            self._notify_switches[key] = (cb, default)
            if key == "quiet_hours":
                v.addWidget(self._build_quiet_box(cb.isChecked()))

        self._tone_btns = {}
        for setting, label in (("sound_choice", "opt_sound_tone"), ("sound_sent_choice", "opt_sound_tone_sent")):
            row = QHBoxLayout()
            row.setSpacing(12)
            lbl = _row_label(T(label))
            lbl.setMinimumWidth(190)
            row.addWidget(lbl)
            btn = _Choice("", min_width=150)
            btn.clicked.connect(lambda _c=False, s=setting: self._open_tone_menu(s))
            row.addWidget(btn)
            row.addStretch()
            v.addLayout(row)
            self._tone_btns[setting] = btn
        self._restyle_tones()

        try:
            volume = max(0, min(100, int(settings.get("sound_volume", 70))))
        except (TypeError, ValueError):
            volume = 70
        self._volume_timer = QTimer(self)
        self._volume_timer.setSingleShot(True)
        self._volume_timer.setInterval(350)
        self._volume_timer.timeout.connect(self._commit_volume)
        volume_lbl, self._volume_slider, self._volume_value = self._add_slider_row(
            v, T("opt_sound_volume"), volume, self._on_volume_changed, self._commit_volume)
        volume_lbl.setMinimumWidth(190)
        self._volume_value.setText(f"{volume}%")

        return panel

    def _build_quiet_box(self, enabled: bool) -> QWidget:
        box = QWidget()
        box.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(28, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(_desc_label(T("opt_quiet_hours_hint")))
        settings = load_settings()
        for setting, label_key, default in (("quiet_from", "opt_quiet_from", "22:00"),
                                            ("quiet_to", "opt_quiet_to", "07:00")):
            qrow = QHBoxLayout()
            qrow.setSpacing(6)
            qrow.addWidget(_row_label(T(label_key)))
            field = _TimeField(_parse_time(str(settings.get(setting) or "")) or default)
            field.committed.connect(lambda value, k=setting: self._set_quiet_time(k, value))
            qrow.addWidget(field)
            qrow.addStretch()
            lay.addLayout(qrow)
        self._quiet_box = box
        self._quiet_effect = QGraphicsOpacityEffect(box)
        box.setGraphicsEffect(self._quiet_effect)
        self._set_quiet_enabled(enabled)
        return box

    def _set_quiet_enabled(self, enabled: bool):
        self._quiet_box.setEnabled(enabled)
        self._quiet_effect.setOpacity(1.0 if enabled else 0.4)

    def _build_home_panel(self) -> QWidget:
        panel = QWidget()
        v = QVBoxLayout(panel)
        v.setContentsMargins(18, 10, 18, 14)
        v.setSpacing(10)
        settings = load_settings()
        for key, label_key, hint_key, width in (("home_greeting", "opt_home_greeting", "opt_home_greeting_hint", 320),
                                                ("home_name", "opt_home_name", "opt_home_name_hint", 320)):
            text_row = QHBoxLayout()
            text_row.setSpacing(6)
            text_row.addWidget(_row_label(T(label_key)))
            field = QLineEdit(str(settings.get(key) or ""))
            field.setMaxLength(40)
            field.setFixedWidth(width)
            field.setPlaceholderText(T(hint_key))
            field.editingFinished.connect(lambda k=key, f=field: self._set_home_text(k, f.text()))
            text_row.addWidget(field)
            text_row.addStretch()
            v.addLayout(text_row)
        quotes_cb = HOTSSwitch(T("opt_home_quotes"), font_pt=9, spacing=10)
        quotes_cb.setChecked(setting_flag(settings, "home_quotes", True))
        quotes_cb.toggled.connect(lambda checked: self._save_flag("home_quotes", checked))
        v.addWidget(quotes_cb)
        weather_cb = HOTSSwitch(T("opt_home_weather"), font_pt=9, spacing=10)
        weather_cb.setChecked(setting_flag(settings, "weather_on", False))
        weather_cb.toggled.connect(self._toggle_weather)
        v.addWidget(weather_cb)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(_row_label(T("opt_weather_city")))
        cities = weather.load_cities(settings)
        city = QLineEdit(cities[0]["city"] if cities else "")
        city.setMaxLength(60)
        city.setFixedWidth(220)
        attach_fluent_tip(city, T("opt_weather_city_tip"), width=300)
        city.editingFinished.connect(lambda: weather.set_home_city(city.text()))
        row.addWidget(city)
        row.addStretch()
        v.addLayout(row)
        for key, label in (("weather_forecast", "opt_weather_forecast"), ("weather_fahrenheit", "opt_weather_fahrenheit")):
            cb = HOTSSwitch(T(label), font_pt=9, spacing=10)
            cb.setChecked(setting_flag(settings, key, False))
            cb.toggled.connect(lambda checked, k=key: self._save_flag(k, checked))
            v.addWidget(cb)
        self._build_wallpaper_rows(v)
        return panel

    def _set_home_text(self, key: str, text: str):
        fresh = load_settings()
        fresh[key] = text.strip()
        save_settings(fresh)

    def _build_focus_panel(self) -> QWidget:
        panel = QWidget()
        v = QVBoxLayout(panel)
        v.setContentsMargins(18, 10, 18, 14)
        v.setSpacing(10)
        settings = load_settings()
        cb = HOTSSwitch(T("opt_focus_hours"), font_pt=9, spacing=10)
        cb.setChecked(setting_flag(settings, "focus_hours", False))
        cb.toggled.connect(lambda checked: self._save_flag("focus_hours", checked))
        v.addWidget(cb)
        for setting, label_key, default in (("focus_from", "opt_quiet_from", "09:00"),
                                            ("focus_to", "opt_quiet_to", "16:00")):
            row = QHBoxLayout()
            row.setSpacing(6)
            row.addWidget(_row_label(T(label_key)))
            field = _TimeField(_parse_time(str(settings.get(setting) or "")) or default)
            field.committed.connect(lambda value, k=setting: self._set_focus_time(k, value))
            row.addWidget(field)
            row.addStretch()
            v.addLayout(row)
        return panel

    def _set_focus_time(self, key: str, value: str):
        fresh = load_settings()
        fresh[key] = value
        fresh.pop("focus_skip_until", None)
        save_settings(fresh)

    def _set_quiet_time(self, key: str, value: str):
        fresh = load_settings()
        fresh[key] = value
        save_settings(fresh)

    @staticmethod
    def _current_tone(setting: str) -> str:
        current = load_settings().get(setting)
        if current not in sounds.available_tones():
            current = "sent" if setting == "sound_sent_choice" else sounds.TONES[0]
        return current

    def _restyle_tones(self):
        for setting, btn in self._tone_btns.items():
            btn.setText(f"{T('sound_' + self._current_tone(setting))}  \u25be")

    def _open_tone_menu(self, setting: str):
        current = self._current_tone(setting)
        btn = self._tone_btns[setting]
        self._tone_menu = HOTSContextMenu(btn, [
            (FIF.ACCEPT if tone == current else FIF.PLAY, DARK["accent"], T(f"sound_{tone}"),
             lambda s=setting, t=tone: self._set_tone(s, t))
            for tone in sounds.available_tones()])
        self._tone_menu.popup(btn.mapToGlobal(btn.rect().bottomLeft()))

    def _set_tone(self, setting: str, tone: str):
        fresh = load_settings()
        fresh[setting] = tone
        save_settings(fresh)
        self._restyle_tones()
        sounds.play("new", tone)

    def _on_volume_changed(self, value: int):
        self._volume_value.setText(f"{value}%")
        self._volume_timer.start()

    def _commit_volume(self):
        self._volume_timer.stop()
        fresh = load_settings()
        fresh["sound_volume"] = self._volume_slider.value()
        save_settings(fresh)
        sounds.play("new", fresh.get("sound_choice", ""))

    def _build_advanced_panel(self) -> QWidget:
        panel = QWidget()
        v = QVBoxLayout(panel)
        v.setContentsMargins(18, 10, 18, 14)
        v.setSpacing(10)

        self._startup_cb = HOTSSwitch(T("opt_startup"), font_pt=9, spacing=10)
        self._startup_cb.setChecked(autostart.is_enabled())
        self._startup_cb.toggled.connect(self._set_startup)
        v.addWidget(self._startup_cb)

        tray_cb = HOTSSwitch(T("opt_close_to_tray"), font_pt=9, spacing=10)
        tray_cb.setChecked(setting_flag(load_settings(), "close_to_tray", False))
        tray_cb.toggled.connect(lambda checked: self._save_flag("close_to_tray", checked))
        v.addWidget(tray_cb)
        self._notify_switches["close_to_tray"] = (tray_cb, False)

        self._default_btn = HOTSButton(FIF.MAIL, DARK["accent"], T("opt_default_mail"))
        self._default_btn.fit_to_content()
        self._default_btn.clicked.connect(self._set_default_mail)
        default_row = QHBoxLayout()
        default_row.addWidget(self._default_btn)
        default_row.addStretch()
        v.addLayout(default_row)
        self._default_lbl = _desc_label("")
        v.addWidget(self._default_lbl)
        self._refresh_default_mail()

        self._prefetch_cb = HOTSSwitch(T("opt_prefetch"), font_pt=9, spacing=10)
        self._prefetch_cb.setChecked(setting_flag(load_settings(), "prefetch_bodies", True))
        self._prefetch_cb.toggled.connect(self._on_prefetch_toggled)
        v.addWidget(self._prefetch_cb)

        days_row = QHBoxLayout()
        days_row.setSpacing(6)
        days_row.addWidget(_row_label(T("opt_prefetch_days")))
        self._prefetch_btn = _Choice("", min_width=150)
        self._prefetch_btn.clicked.connect(self._open_prefetch_menu)
        days_row.addWidget(self._prefetch_btn)
        days_row.addStretch()
        v.addLayout(days_row)
        self._restyle_prefetch()

        for key, label, default in (("sender_icons", "opt_sender_icons", True), ("account_avatars", "opt_account_avatars", True),
                                    ("show_images", "opt_show_images", False), ("block_trackers", "opt_block_trackers", True),
                                    ("confirm_links", "opt_confirm_links", False),
                                    ("index_bodies", "opt_index_bodies", True), ("inbox_cat", "opt_inbox_cat", True)):
            cb = HOTSSwitch(T(label), font_pt=9, spacing=10)
            cb.setChecked(setting_flag(load_settings(), key, default))
            cb.toggled.connect(lambda checked, k=key: self._on_privacy_flag(k, checked))
            v.addWidget(cb)
            if key == "inbox_cat":
                self._cat_cb = cb
                cb.setVisible(setting_flag(load_settings(), "cat_found", False))

        blocked_row = QHBoxLayout()
        blocked_row.setSpacing(6)
        blocked_row.addWidget(_row_label(T("opt_blocked_senders")))
        blocked_btn = _Choice(T("opt_blocked_manage"), min_width=110)
        blocked_btn.clicked.connect(lambda _c=False: BlockedSendersDialog(self).exec())
        blocked_row.addWidget(blocked_btn)
        blocked_row.addStretch()
        v.addLayout(blocked_row)

        src_row = QHBoxLayout()
        src_row.setSpacing(6)
        src_row.addWidget(_row_label(T("opt_icon_source")))
        self._icon_src_btns = {}
        for key, label, tip in (("ddg", "DuckDuckGo", "opt_icon_src_ddg"), ("google", "Google", "opt_icon_src_google")):
            btn = _Choice(label, min_width=96)
            attach_fluent_tip(btn, T(tip), width=300)
            btn.clicked.connect(lambda _c=False, k=key: self._set_icon_source(k))
            src_row.addWidget(btn)
            self._icon_src_btns[key] = btn
        src_row.addStretch()
        v.addLayout(src_row)
        self._restyle_icon_source()

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(_row_label(T("opt_undo_send")))
        self._undo_btn = _Choice("", min_width=150)
        self._undo_btn.clicked.connect(self._open_undo_menu)
        row.addWidget(self._undo_btn)
        row.addStretch()
        v.addLayout(row)

        after_row = QHBoxLayout()
        after_row.setSpacing(6)
        after_row.addWidget(_row_label(T("opt_after_remove")))
        self._after_btns = {}
        for key, label_key in (("none", "opt_after_none"), ("next", "opt_after_next")):
            btn = _Choice(T(label_key), min_width=96)
            btn.clicked.connect(lambda _c=False, k=key: self._set_after_remove(k))
            after_row.addWidget(btn)
            self._after_btns[key] = btn
        after_row.addStretch()
        v.addLayout(after_row)
        self._restyle_undo()
        return panel

    def reveal_cat(self):
        cb = getattr(self, "_cat_cb", None)
        if cb is not None:
            cb.setChecked(True)
            cb.setVisible(True)

    def _on_privacy_flag(self, key: str, checked: bool):
        self._save_flag(key, checked)
        if key == "account_avatars":
            refresh_account_avatars()
        if key in ("sender_icons", "account_avatars"):
            sender_icons.refresh_settings()

    def _restyle_icon_source(self):
        active = sender_icons.icon_source()
        for key, btn in self._icon_src_btns.items():
            btn.set_selected(key == active)

    def _set_icon_source(self, key: str):
        sender_icons.set_icon_source(key)
        self._restyle_icon_source()

    def _refresh_default_mail(self):
        is_default = mailto.is_default()
        self._default_btn.setVisible(not is_default)
        self._default_lbl.setText(T("opt_default_mail_yes" if is_default else "opt_default_mail_no"))

    def _set_default_mail(self):
        if not mailto.register():
            HOTSDialog.error(self, T("opt_default_mail"), T("opt_default_mail_failed"))
            return
        mailto.open_default_apps_settings()
        self._refresh_default_mail()

    def _set_startup(self, enabled: bool):
        if not autostart.set_enabled(enabled):
            self._startup_cb.blockSignals(True)
            self._startup_cb.setChecked(autostart.is_enabled())
            self._startup_cb.blockSignals(False)

    @staticmethod
    def _prefetch_label(days: int) -> str:
        return T("opt_prefetch_all") if days == 0 else T("opt_year") if days == 365 else T("opt_days", n=days)

    def _restyle_prefetch(self):
        self._prefetch_btn.setText(f"{self._prefetch_label(prefetch_days(load_settings()))}  \u25be")
        self._prefetch_btn.setEnabled(self._prefetch_cb.isChecked())

    def _open_prefetch_menu(self):
        active = prefetch_days(load_settings())
        self._prefetch_menu = HOTSContextMenu(self._prefetch_btn, [
            (FIF.ACCEPT if days == active else FIF.HISTORY, DARK["accent"], self._prefetch_label(days),
             lambda d=days: self._set_prefetch_days(d))
            for days in PREFETCH_DAYS_CHOICES])
        self._prefetch_menu.popup(self._prefetch_btn.mapToGlobal(self._prefetch_btn.rect().bottomLeft()))

    def _on_prefetch_toggled(self, checked: bool):
        self._save_flag("prefetch_bodies", checked)
        self._restyle_prefetch()

    def _set_prefetch_days(self, days: int):
        self._save_flag("prefetch_days", days)
        self._restyle_prefetch()

    @staticmethod
    def _undo_label(seconds: int) -> str:
        return T("opt_undo_off") if seconds == 0 else f"{seconds} s"

    def _open_undo_menu(self):
        active = undo_send_seconds(load_settings())
        self._undo_menu = HOTSContextMenu(self._undo_btn, [
            (FIF.ACCEPT if seconds == active else FIF.HISTORY, DARK["accent"], self._undo_label(seconds),
             lambda s=seconds: self._set_undo_send(s))
            for seconds in UNDO_SEND_CHOICES])
        self._undo_menu.popup(self._undo_btn.mapToGlobal(self._undo_btn.rect().bottomLeft()))

    def _restyle_undo(self):
        self._undo_btn.setText(f"{self._undo_label(undo_send_seconds(load_settings()))}  \u25be")
        after = load_settings().get("after_remove")
        for key, btn in self._after_btns.items():
            btn.set_selected(key == (after if after in AFTER_REMOVE_CHOICES else "none"))

    def _set_after_remove(self, key: str):
        fresh = load_settings()
        fresh["after_remove"] = key
        save_settings(fresh)
        self._restyle_undo()

    def _set_undo_send(self, seconds: int):
        self._save_flag("undo_send_seconds", seconds)
        self._restyle_undo()

    def sync_notify_switches(self):
        """These settings can also change outside this page (tray menu, the notification's quiet action)."""
        settings = load_settings()
        for key, (cb, default) in self._notify_switches.items():
            on = setting_flag(settings, key, default)
            if cb.isChecked() != on:
                cb.blockSignals(True)
                cb.setChecked(on)
                cb.blockSignals(False)

    def hideEvent(self, event):
        super().hideEvent(event)
        if not event.spontaneous():
            for card in self._expandable:
                card.set_expanded(False)

    def showEvent(self, event):
        super().showEvent(event)
        self.sync_notify_switches()
        self._refresh_default_mail()

    def _toggle_weather(self, checked: bool):
        self._save_flag("weather_on", checked)
        if self._on_weather:
            self._on_weather()

    def _save_flag(self, key: str, value: bool):
        fresh = load_settings()
        fresh[key] = value if isinstance(value, int) and not isinstance(value, bool) else bool(value)
        if key == "focus_hours":
            fresh.pop("focus_skip_until", None)
        save_settings(fresh)
        if key == "quiet_hours" and hasattr(self, "_quiet_box"):
            self._set_quiet_enabled(bool(value))

    def _build_updates_card(self) -> QWidget:
        self._update_startup_cb = HOTSSwitch(T("about_check_update_startup"), font_pt=8.5, color=DARK["fg2"], spacing=8)
        self._update_startup_cb.setChecked(updates_on_startup(load_settings()))
        self._update_startup_cb.toggled.connect(self._on_check_update_startup_toggled)

        card = _Card(FIF.SYNC, T("opt_updates"), self._update_startup_cb, clickable=False)

        self._update_btn = HOTSButton(FIF.SYNC, "#60c8ff", T("about_check_update"))
        self._update_btn.fit_to_content()
        self._update_btn.clicked.connect(self._check_for_updates)
        card.add_side(self._update_btn)
        return card

    def _on_check_update_startup_toggled(self, checked: bool):
        fresh = load_settings()
        fresh["check_updates_on_startup"] = bool(checked)
        save_settings(fresh)

    def _refresh_update_button(self):
        if self._known_update_url:
            self._update_btn.set_icon(FIF.DOWNLOAD, "#60c8ff")
            self._update_btn.set_label(T("about_download_update"))
        else:
            self._update_btn.set_icon(FIF.SYNC, "#60c8ff")
            self._update_btn.set_label(T("about_check_update"))
        self._update_btn.fit_to_content()

    def _check_for_updates(self):
        if self._download_worker is not None:
            return
        if self._known_update_url:
            self._open_known_update()
            return
        if self._update_worker is not None and self._update_worker.isRunning():
            return

        self._update_btn.setEnabled(False)
        self._update_btn.set_label(T("about_checking_update"))
        self._update_btn.fit_to_content()

        self._update_worker = _UpdateCheckWorker(self)
        self._update_worker.finished_ok.connect(self._on_update_check_ok)
        self._update_worker.failed.connect(self._on_update_check_failed)
        self._update_worker.finished.connect(self._reset_update_button)
        self._update_worker.finished.connect(self._update_worker.deleteLater)
        register_qthread(self._update_worker)
        self._update_worker.start()

    def _reset_update_button(self):
        if is_shutting_down():
            return
        self._update_worker = None
        self._update_btn.setEnabled(True)
        self._refresh_update_button()

    def apply_known_update(self, tag: str, url: str, asset=None):
        self._known_update_url = url
        self._known_update_asset = asset
        self._refresh_update_button()

    def _open_known_update(self):
        if self._known_update_asset:
            self._start_download(self._known_update_asset)
            return
        webbrowser.open(self._known_update_url)
        self._known_update_url = None
        self._refresh_update_button()

    def _start_download(self, asset: dict):
        self._update_btn.setEnabled(False)
        self._update_btn.set_label(T("about_dl_progress", pct=0))
        self._update_btn.fit_to_content()

        worker = _DownloadWorker(asset, self)
        self._download_worker = worker
        worker.progress.connect(self._on_download_progress)
        worker.finished_ok.connect(self._on_download_ok)
        worker.failed.connect(self._on_download_failed)
        worker.finished.connect(self._reset_after_download)
        worker.finished.connect(worker.deleteLater)
        register_qthread(worker)
        worker.start()

    def _on_download_progress(self, pct: int):
        self._update_btn.set_label(T("about_dl_progress", pct=pct))
        self._update_btn.fit_to_content()

    def _reset_after_download(self):
        if is_shutting_down():
            return
        self._download_worker = None
        self._update_btn.setEnabled(True)
        self._refresh_update_button()

    def _on_download_ok(self, path: str):
        self._known_update_url = None
        self._known_update_asset = None
        if HOTSDialog.ask(self, T("about_dl_done_title"), T("about_dl_done_msg", path=path)):
            try:
                os.startfile(os.path.dirname(path))
            except OSError:
                pass

    def _on_download_failed(self, error: str):
        HOTSDialog.error(self, T("about_dl_error_title"), friendly(error, details=True))

    def _on_update_check_ok(self, latest_tag: str, release_url: str, asset):
        if _parse_version(latest_tag) > _parse_version(APP_VERSION):
            self.apply_known_update(latest_tag, release_url, asset)
            msg_key = "about_update_available_dl_msg" if asset else "about_update_available_msg"
            open_it = HOTSDialog.ask(
                self,
                T("about_update_available_title"),
                T(msg_key).format(version=latest_tag, current=APP_VERSION),
            )
            if open_it:
                self._open_known_update()
        else:
            HOTSDialog.info(
                self,
                T("about_update_uptodate_title"),
                T("about_update_uptodate_msg").format(current=APP_VERSION),
            )

    def _on_update_check_failed(self, error: str):
        HOTSDialog.error(
            self,
            T("about_update_error_title"),
            T("about_update_error_msg").format(error=friendly(error, details=True)),
        )
