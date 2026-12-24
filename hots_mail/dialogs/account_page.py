import html
import threading

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit

from .. import accounts, sender_icons
from .. import log as _log
from .. import oauth, profile_photo
from ..bg_tasks import register_qthread, is_shutting_down
from ..constants import DARK, SETTINGS_PATH
from ..contact_photo import (
    PhotoAvatar, account_photo, account_photo_auto_done, mark_account_photo_auto, photo_pixmap, set_account_photo,
)
from ..errors import friendly
from ..i18n import T
from ._about_shared import privacy_url
from ..icons import FIF
from ..widgets_qt import HOTSPage, HOTSDialog, HOTSButton, attach_line_edit_context_menu, attach_password_eye


log = _log.get("account_page")

GMAIL_APP_PASSWORD_URL = "https://myaccount.google.com/apppasswords"
_GMAIL_DOMAINS = ("gmail.com", "googlemail.com")


def _field(placeholder: str = "", password: bool = False) -> QLineEdit:
    e = QLineEdit()
    e.setPlaceholderText(placeholder)
    if password:
        e.setEchoMode(QLineEdit.Password)
    e.setStyleSheet(
        f"QLineEdit {{ background-color: {DARK['indicator_bg']}; color: {DARK['fg']}; "
        f"border: 1px solid {DARK['border']}; border-radius: 4px; padding: 5px 8px; }}"
        f"QLineEdit:focus {{ border: 1px solid {DARK['accent']}; background-color: {DARK['panel_bg_strong']}; }}"
    )
    attach_line_edit_context_menu(e)
    if password:
        attach_password_eye(e)
    return e


def _label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setStyleSheet(f"color: {DARK['fg']}; font-size: 9pt; background: transparent;")
    return lbl


class _TestWorker(QThread):
    done = Signal(str, object, bool)

    def __init__(self, acc: accounts.Account, password: str, parent=None):
        super().__init__(parent)
        self._acc = acc
        self._password = password

    def run(self):
        try:
            error, found, imap_ok = accounts.verify(self._acc, self._password)
        except Exception as e:
            log.exception("Unexpected error while testing the account")
            error, found, imap_ok = _log.explain(e), self._acc, False
        self.done.emit(error, found, imap_ok)


class _OAuthWorker(QThread):
    done = Signal(str, object)

    def __init__(self, provider: str, hint: str, cancel: threading.Event, parent=None):
        super().__init__(parent)
        self._provider = provider
        self._hint = hint
        self._cancel = cancel

    def run(self):
        try:
            result = oauth.authorize(self._provider, self._hint, cancel=self._cancel)
            if result.get("picture"):
                result["photo"] = profile_photo.photo_from_url(result["picture"])
            self.done.emit("", result)
        except oauth.OAuthError as e:
            log.warning("OAuth sign-in failed: %s", e)
            self.done.emit(str(e), None)
        except Exception as e:
            log.exception("Unexpected error during the OAuth sign-in")
            self.done.emit(_log.explain(e), None)


class _ProfilePhotoWorker(QThread):
    done = Signal(str, object, bool)

    def __init__(self, acc, parent=None):
        super().__init__(parent)
        self._acc = acc

    def run(self):
        try:
            data, needs_signin = profile_photo.fetch_for_account(self._acc)
        except Exception:
            log.exception("Fetching the account picture failed")
            data, needs_signin = None, False
        self.done.emit(self._acc.email, data, needs_signin)


class AccountPage(HOTSPage):
    saved = Signal(object)
    removed = Signal(str)
    closed = Signal()

    def __init__(self, parent=None):
        super().__init__("accountInterface", FIF.MAIL, T("acc_title"), parent)
        self._worker = None
        self._current = None
        self._oauth = None
        self._oauth_worker = None
        self._oauth_cancel = threading.Event()
        self._photo = None
        self._photo_pix = None
        self._photo_dirty = False
        self._photo_worker = None
        self._photo_tried = set()
        self._footer_host = self.content_layout
        self.use_scroll_body()
        self._build()

    def _build(self):
        cl = self.content_layout
        self._avatar = PhotoAvatar(80, presets=True)
        self._avatar.changed.connect(self._set_photo)
        cl.addWidget(self._avatar, 0, Qt.AlignHCenter)
        cl.addSpacing(8)
        oauth_row = QHBoxLayout()
        oauth_row.setSpacing(8)
        self._oauth_btns = []
        for provider, key in (("google", "acc_oauth_google"), ("microsoft", "acc_oauth_microsoft")):
            btn = HOTSButton(FIF.GLOBE, DARK["accent"], T(key))
            btn.fit_to_content(min_width=170)
            btn.clicked.connect(lambda _c=False, pr=provider: self._sign_in(pr))
            oauth_row.addWidget(btn)
            self._oauth_btns.append(btn)
        self._oauth_cancel_btn = HOTSButton(FIF.CLOSE, DARK["red"], T("oauth_cancel"))
        self._oauth_cancel_btn.fit_to_content(min_width=100)
        self._oauth_cancel_btn.clicked.connect(self._oauth_cancel.set)
        self._oauth_cancel_btn.setVisible(False)
        oauth_row.addWidget(self._oauth_cancel_btn)
        oauth_row.addStretch(1)
        cl.addLayout(oauth_row)
        privacy_note = QLabel(
            f'{html.escape(T("acc_google_privacy_note"))} '
            f'<a href="{html.escape(privacy_url(), quote=True)}" style="color: {DARK["accent"]};">{html.escape(T("about_privacy_btn"))}</a>')
        privacy_note.setWordWrap(True)
        privacy_note.setMinimumWidth(1)
        privacy_note.setTextFormat(Qt.RichText)
        privacy_note.setOpenExternalLinks(True)
        privacy_note.setStyleSheet(f"color: {DARK['fg2']}; font-size: 8pt; background: transparent;")
        cl.addSpacing(4)
        cl.addWidget(privacy_note)
        cl.addSpacing(4)
        cl.addWidget(_label(T("acc_or_manual")))
        cl.addSpacing(2)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 0)

        self._name = _field()
        self._email = _field("name@example.com")
        self._password = _field(password=True)
        self._username = _field()
        self._imap_host = _field("imap.example.com")
        self._imap_port = _field(T("acc_port"))
        self._imap_port.setFixedWidth(90)
        self._smtp_host = _field("smtp.example.com")
        self._smtp_port = _field(T("acc_port"))
        self._smtp_port.setFixedWidth(90)
        self._email.editingFinished.connect(self._apply_preset)
        self._email.textEdited.connect(self._on_email_edited)
        self._name.textChanged.connect(self._refresh_avatar)
        self._email.textChanged.connect(self._refresh_avatar)

        row = 0
        for key, edit in (("acc_name", self._name), ("acc_email", self._email), ("acc_password", self._password),
                          ("acc_username", self._username)):
            grid.addWidget(_label(T(key)), row, 0, 1, 2)
            grid.addWidget(edit, row + 1, 0, 1, 2)
            row += 2
        grid.addWidget(_label(T("acc_imap")), row, 0)
        grid.addWidget(self._imap_host, row + 1, 0)
        grid.addWidget(self._imap_port, row + 1, 1)
        grid.addWidget(_label(T("acc_smtp")), row + 2, 0)
        grid.addWidget(self._smtp_host, row + 3, 0)
        grid.addWidget(self._smtp_port, row + 3, 1)

        self._signature = QPlainTextEdit()
        self._signature.setFixedHeight(64)
        self._signature.setStyleSheet(
            f"QPlainTextEdit {{ background-color: {DARK['indicator_bg']}; color: {DARK['fg']}; "
            f"border: 1px solid {DARK['border']}; border-radius: 4px; padding: 4px 8px; }}"
            f"QPlainTextEdit:focus {{ border: 1px solid {DARK['accent']}; background-color: {DARK['panel_bg_strong']}; }}"
        )
        grid.addWidget(_label(T("acc_signature")), row + 4, 0, 1, 2)
        grid.addWidget(self._signature, row + 5, 0, 1, 2)
        cl.addLayout(grid)
        cl.addSpacing(12)

        row = QHBoxLayout()
        row.setSpacing(8)
        self._msg = QLabel("")
        self._msg.setWordWrap(True)
        self._msg.setMinimumWidth(1)       # one long word (a server name) must not push the buttons out
        self._msg.setTextFormat(Qt.RichText)
        self._msg.setOpenExternalLinks(True)
        self._msg.setStyleSheet("color: #ff6060; font-size: 8pt; background: transparent;")
        row.addWidget(self._msg, 1)

        self._remove_btn = HOTSButton(FIF.DELETE, DARK["red"], T("acc_btn_remove"))
        self._remove_btn.fit_to_content(min_width=120)
        self._remove_btn.clicked.connect(self._remove)
        row.addWidget(self._remove_btn)

        self._cancel_btn = HOTSButton(FIF.CLOSE, DARK["fg2"], T("btn_cancel"))
        self._cancel_btn.fit_to_content(min_width=120)
        self._cancel_btn.clicked.connect(self._cancel)
        row.addWidget(self._cancel_btn)

        self._save_btn = HOTSButton(FIF.SAVE, "#ffffff", T("acc_btn_save"), accent=True)
        self._save_btn.fit_to_content(min_width=120)
        self._save_btn.clicked.connect(self._save)
        row.addWidget(self._save_btn)
        cl.addStretch(1)
        # The buttons stay under the form, outside the scrolling part: in a short window Save must not be
        # something one has to scroll down to.
        self._footer_host.addSpacing(8)
        self._footer_host.addLayout(row)

        self._password.returnPressed.connect(self._save)

    def load(self, edit_email: str = ""):
        self._current = accounts.get_account(edit_email) if edit_email else None
        acc = self._current
        self._name.setText(acc.name if acc else "")
        self._signature.setPlainText(acc.signature if acc else "")
        self._email.setText(acc.email if acc else "")
        self._password.clear()
        self._password.hide_password()
        self._username.setText(acc.username if acc and acc.username != acc.email else "")
        self._imap_host.setText(acc.imap_host if acc else "")
        self._imap_port.setText(str(acc.imap_port) if acc else "")
        self._smtp_host.setText(acc.smtp_host if acc else "")
        self._smtp_port.setText(str(acc.smtp_port) if acc else "")
        self._msg.setText("")
        self._remove_btn.setVisible(acc is not None)
        self._oauth = None
        self._set_password_mode(acc.auth if acc else "password")
        self._photo = account_photo(acc.email) if acc else None
        self._photo_pix = photo_pixmap(self._photo)
        self._photo_dirty = False
        self._refresh_avatar()
        self._fetch_profile_photo(acc)

    def _fetch_profile_photo(self, acc):
        if (acc is None or acc.auth != "google" or self._photo or self._photo_worker is not None
                or acc.email.lower() in self._photo_tried or account_photo_auto_done(acc.email)):
            return
        self._photo_tried.add(acc.email.lower())
        self._photo_worker = _ProfilePhotoWorker(acc, self)
        self._photo_worker.done.connect(self._on_profile_photo)
        self._photo_worker.finished.connect(self._on_photo_worker_finished)
        register_qthread(self._photo_worker)
        self._photo_worker.start()

    def _on_photo_worker_finished(self):
        worker, self._photo_worker = self._photo_worker, None
        if worker is not None:
            worker.deleteLater()

    def _on_profile_photo(self, email: str, data, needs_signin: bool):
        if is_shutting_down() or self._current is None or self._current.email.lower() != email.lower():
            return
        if self._photo or self._photo_dirty:
            return                                     # the person chose a picture meanwhile
        if data:
            set_account_photo(email, data)
            mark_account_photo_auto(email)
            sender_icons.forget(email)
            self._photo = data
            self._photo_pix = photo_pixmap(data)
            self._refresh_avatar()
        elif needs_signin and not self._msg.text():
            self._set_message(T("acc_photo_relogin"), error=False)

    def _refresh_avatar(self):
        self._avatar.set_contact(self._name.text().strip(), self._email.text().strip(), self._photo_pix)

    def _set_photo(self, data: bytes):
        self._photo = data or None
        self._photo_pix = photo_pixmap(self._photo)
        self._photo_dirty = True
        self._refresh_avatar()

    def _set_password_mode(self, auth: str):
        managed = auth != "password"
        self._password.setEnabled(not managed)
        self._password.setPlaceholderText(
            T("oauth_signed_in", provider=oauth.PROVIDERS[auth]["label"]) if managed else "")
        if managed:
            self._password.clear()

    def _on_email_edited(self, _text: str):
        if self._oauth is not None:
            self._oauth = None
            self._set_password_mode("password")

    def _sign_in(self, provider: str):
        if self._oauth_worker is not None or self._worker is not None:
            return
        self._oauth_cancel.clear()
        self._set_message(T("oauth_waiting"), error=False)
        for btn in self._oauth_btns:
            btn.setEnabled(False)
        self._oauth_cancel_btn.setVisible(True)
        self.begin_busy()
        self._oauth_provider = provider
        self._oauth_worker = _OAuthWorker(provider, self._email.text().strip(), self._oauth_cancel, self)
        self._oauth_worker.done.connect(self._on_oauth_done)
        self._oauth_worker.finished.connect(self._on_oauth_finished)
        register_qthread(self._oauth_worker)
        self._oauth_worker.start()

    def _on_oauth_finished(self):
        worker, self._oauth_worker = self._oauth_worker, None
        if worker is not None:
            worker.deleteLater()

    def _on_oauth_done(self, error: str, result):
        if is_shutting_down():
            return
        self.end_busy()
        for btn in self._oauth_btns:
            btn.setEnabled(True)
        self._oauth_cancel_btn.setVisible(False)
        provider = self._oauth_provider
        label = oauth.PROVIDERS[provider]["label"]
        if error:
            if error == "no_client":
                text = T("oauth_err_no_client", provider=label, path=SETTINGS_PATH)
            elif error == "cancelled":
                text = T("oauth_cancelled")
            else:
                text = T("oauth_err_failed", error=error)
            self._set_message(text)
            return
        email = result["email"] or self._email.text().strip()
        if not email:
            self._set_message(T("oauth_err_failed", error="no e-mail address"))
            return
        imap_host, imap_port, smtp_host, smtp_port = oauth.servers_for(provider, email)
        self._email.setText(email)
        self._username.clear()
        self._imap_host.setText(imap_host)
        self._imap_port.setText(str(imap_port))
        self._smtp_host.setText(smtp_host)
        self._smtp_port.setText(str(smtp_port))
        self._oauth = (provider, result["refresh_token"])
        self._set_password_mode(provider)
        if result.get("photo") and not self._photo:
            self._set_photo(result["photo"])
            self._refresh_avatar()
            mark_account_photo_auto(email)
        self._save()

    def _apply_preset(self):
        domain = self._email.text().rpartition("@")[2].strip().lower()
        if domain in _GMAIL_DOMAINS and self._oauth is None and not self._msg.text():
            self._set_message(T("acc_hint_gmail"), error=False, link=(GMAIL_APP_PASSWORD_URL, T("oauth_link_gmail")))
        preset = accounts.preset_for(self._email.text())
        if preset is None or self._imap_host.text() or self._smtp_host.text():
            return
        imap_host, imap_port, smtp_host, smtp_port = preset
        self._imap_host.setText(imap_host)
        self._imap_port.setText(str(imap_port))
        self._smtp_host.setText(smtp_host)
        self._smtp_port.setText(str(smtp_port))

    def _set_message(self, text: str, error: bool = True, link=None):
        color = "#ff6060" if error else DARK["fg2"]
        self._msg.setStyleSheet(f"color: {color}; font-size: 8pt; background: transparent;")
        body = html.escape(text).replace("\n", "<br>")
        if link:
            url, label = link
            body += f'<br><a href="{html.escape(url, quote=True)}" style="color: {DARK["accent"]};">{html.escape(label)}</a>'
        self._msg.setText(body)

    def _collect(self):
        email = self._email.text().strip()
        try:
            acc = accounts.Account(
                name=self._name.text().strip(),
                signature=self._signature.toPlainText().rstrip(),
                email=email,
                username=self._username.text().strip() or email,
                imap_host=self._imap_host.text().strip(),
                imap_port=int(self._imap_port.text()),
                smtp_host=self._smtp_host.text().strip(),
                smtp_port=int(self._smtp_port.text()),
            )
        except ValueError:
            return None
        return acc if acc.email and acc.imap_host and acc.smtp_host else None

    def _save(self):
        try:
            self._save_impl()
        except Exception as e:
            log.exception("Saving the account failed")
            self._fail(_log.explain(e))

    def _fail(self, text: str):
        self._save_btn.setEnabled(True)
        self._cancel_btn.setEnabled(True)
        self.end_busy()
        self._set_message(f"{text}\n{T('acc_log_hint', path=_log.LOG_PATH)}")

    @staticmethod
    def _is_microsoft_host(acc) -> bool:
        return acc.imap_host.lower() == oauth.PROVIDERS["microsoft"]["imap"][0]

    def _save_impl(self):
        if self._worker is not None:
            return
        acc = self._collect()
        password = self._password.text()
        if acc is not None:
            same = self._current is not None and self._current.email == acc.email
            if self._oauth is not None:
                acc.auth, password = self._oauth
            elif same:
                acc.auth = self._current.auth
            if not password and same:
                password = accounts.get_password(acc.email)
        if acc is not None and acc.auth == "password" and self._oauth is None and self._is_microsoft_host(acc):
            self._sign_in("microsoft")
            return
        if acc is None or not password:
            self._set_message(T("acc_err_fields"))
            return

        self._set_message(T("acc_testing"), error=False)
        self._save_btn.setEnabled(False)
        self._cancel_btn.setEnabled(False)
        self.begin_busy()
        self._pending = (acc, password)
        self._worker = _TestWorker(acc, password, self)
        self._worker.done.connect(self._on_tested)
        self._worker.finished.connect(self._on_worker_finished)
        register_qthread(self._worker)
        self._worker.start()

    def _on_worker_finished(self):
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.deleteLater()

    def _on_tested(self, error: str, found, imap_ok: bool):
        if is_shutting_down():
            return
        try:
            self.end_busy()
            self._save_btn.setEnabled(True)
            self._cancel_btn.setEnabled(True)
            acc, password = self._pending
            acc = found
            receive_only = False
            if error:
                error = friendly(error, sep=" ", details=True)
                if imap_ok and error.startswith("SMTP") and HOTSDialog.ask(
                        self, T("acc_title"), T("acc_ask_receive_only", error=error[:300])):
                    receive_only = True
                else:
                    hint, link = "", None
                    if acc.auth == "password":
                        host = acc.imap_host.lower()
                        if "gmail" in host:
                            hint = T("oauth_hint_gmail") + "\n"
                            link = (GMAIL_APP_PASSWORD_URL, T("oauth_link_gmail"))
                        elif "outlook" in host or "office365" in host:
                            hint = T("oauth_hint_microsoft") + "\n"
                    self._set_message(
                        f"{T('acc_err_connect', error=error)}\n{hint}{T('acc_log_hint', path=_log.LOG_PATH)}", link=link)
                    return
            if not accounts.set_password(acc.email, password, oauth=acc.auth != "password"):
                self._set_message(f"{T('acc_err_store')}\n{T('acc_log_hint', path=_log.LOG_PATH)}")
                return
            accounts.save_account(acc)
            if self._photo_dirty or self._photo:
                set_account_photo(acc.email, self._photo or b"")
                sender_icons.forget(acc.email)
                self._photo_dirty = False
            self._current = acc
            self._smtp_port.setText(str(acc.smtp_port))
            self._password.clear()
            self._remove_btn.setVisible(True)
            self._set_message(T("acc_saved_receive_only") if receive_only else T("acc_saved"), error=False)
            self.saved.emit(acc)
            self.closed.emit()
        except Exception as e:
            log.exception("Finishing account setup failed")
            self._fail(_log.explain(e))

    def _cancel(self):
        if self._worker is not None:
            return
        self._oauth_cancel.set()
        self.closed.emit()

    def _remove(self):
        if self._current is None:
            return
        if not HOTSDialog.ask(self, T("acc_btn_remove"), T("acc_remove_msg")):
            return
        email = self._current.email
        accounts.remove_account(email)
        set_account_photo(email, b"")
        sender_icons.forget(email)
        self.load()
        self.removed.emit(email)
