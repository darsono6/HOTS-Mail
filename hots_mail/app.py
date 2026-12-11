import json
import os
import re
import tempfile
import time
from pathlib import Path
import sys
import math
import ctypes
import ctypes.wintypes
import shiboken6

from PySide6.QtWidgets import QApplication, QFileDialog, QFrame, QLabel, QSystemTrayIcon, QVBoxLayout
from PySide6.QtCore import Qt, QTimer, QRect, QPoint, QObject, QProcess, Signal, QLocale, QTime, QDateTime, QEvent
from PySide6.QtGui import QIcon, QPixmap, QCursor, QGuiApplication, QImageReader, QShortcut, QKeySequence

from .icons import FIF
from .ui_parts import IndeterminateProgressRing, InfoBanner
from .nav_rail import NavRail
from .frameless import FramelessWindow, TITLE_BAR_HEIGHT
from .home_page import HomePage, avatar_for, row_auth
from .notification_popup import NotificationPopup
from .inbox_view import InboxView
from . import accounts, codes, db, google_contacts, imap_session, mailto, sender_icons, sounds
from .eml_view import EmlWindow
from .notice_toast import NoticeToast
from .undo_toast import UndoToast
from .contact_photo import set_account_photo
from .fullscreen import fullscreen_app_active
from . import log
from .sync import (WINDOW, SyncWorker, WarmWorker, BodyWorker, ActionWorker, AttachmentWorker, FreeSpaceWorker,
                   schedule_repair)
from .idle import IdleWatcher
from .folders import INBOX, display_name
from .taskbar_badge import TaskbarBadge
from .tray_menu import TrayMenu, icon_with_dot
from .watchdog import StallWatchdog
from .constants import (
    DARK, load_blocked_senders, load_sender_categories, load_settings, save_blocked_senders, save_sender_categories,
    save_settings, set_live_glow, set_live_transparency,
    setting_flag, updates_on_startup,
    quiet_now, focus_now, focus_hours_end, all_accounts_tint, UNIFIED_ACCOUNT,
)
from .errors import friendly
from .i18n import T, set_lang, current_lang, pick_lang

_NO_ARCHIVE = ("archive", "trash", "drafts", "sent")
_UNDO_MS = 6000
_KEY_SPAN = 10 ** 10  # list key of a mail in the shared inbox = account index * span + uid
_WARM_ROLES = ("junk", "trash", "sent", "drafts", "archive")   # folders downloaded in the background, smallest first
_WARM_EVERY = 10 * 60       # seconds between two background passes over an account's folders once they are complete
_WARM_RECHECK_MS = 2000     # while the foreground is busy the background pass just looks again in a moment
from .bg_tasks import start_bg_thread, is_shutting_down, register_qthread, register_wakeup
from .widgets_qt import HOTSDialog, ask_save_path, downloads_path, enable_rounded_corners, quiet_faulthandler

_EXTERNAL_ACTIVATE_EVENT_NAME = "Local\\HOTSMail_ActivateEvent"

_k32 = ctypes.windll.kernel32
_k32.CreateEventW.restype = ctypes.wintypes.HANDLE
_k32.CreateEventW.argtypes = [
    ctypes.c_void_p, ctypes.wintypes.BOOL, ctypes.wintypes.BOOL, ctypes.wintypes.LPCWSTR,
]
_k32.WaitForMultipleObjects.restype = ctypes.wintypes.DWORD
_k32.WaitForMultipleObjects.argtypes = [
    ctypes.wintypes.DWORD, ctypes.POINTER(ctypes.wintypes.HANDLE),
    ctypes.wintypes.BOOL, ctypes.wintypes.DWORD,
]
_k32.CloseHandle.restype = ctypes.wintypes.BOOL
_k32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
_k32.SetEvent.restype = ctypes.wintypes.BOOL
_k32.SetEvent.argtypes = [ctypes.wintypes.HANDLE]

def _parse_saved_geometry(geo_str: str):
    m = re.match(r"^(\d+)x(\d+)(?:\+(-?\d+)\+(-?\d+))?$", geo_str if isinstance(geo_str, str) else "")
    if not m:
        return 1100, 700, None, None
    w, h = int(m.group(1)), int(m.group(2))
    if m.group(3) is None:
        return w, h, None, None
    return w, h, int(m.group(3)), int(m.group(4))


def _geometry_fits_on_screen(x: int, y: int, w: int, h: int) -> bool:
    win_rect = QRect(x, y, w, h)
    return any(win_rect.intersects(screen.availableGeometry())
               for screen in QApplication.screens())


def _centered_position(w: int, h: int):
    screen = QGuiApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
    if screen is None:
        return None, None
    geo = screen.availableGeometry()
    return geo.x() + (geo.width() - w) // 2, geo.y() + (geo.height() - h) // 2


_POPUP_AVATAR = 64
_THUMB_EXT = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp")
_THUMB_MAX_BYTES = 6 * 1024 * 1024
_THUMB_BOX = (280, 210)
_THUMB_CACHE = 24
_tmp_files = set()


def _tmp_dir() -> str:
    path = os.path.join(tempfile.gettempdir(), "HOTS Mail")
    os.makedirs(path, exist_ok=True)
    return path


def _new_tmp(suffix: str) -> str:
    fd, path = tempfile.mkstemp(suffix=suffix, dir=_tmp_dir())
    os.close(fd)
    _tmp_files.add(path)
    return path


def _remove_tmp(path: str):
    _tmp_files.discard(path)
    try:
        os.remove(path)
    except OSError:
        pass


def _clean_tmp(stale_only: bool):
    try:
        entries = list(os.scandir(_tmp_dir()))
    except OSError:
        return
    for entry in entries:
        if entry.is_file() and (not stale_only or entry.stat().st_mtime < time.time() - 3600):
            _remove_tmp(entry.path)


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", os.path.basename(name.replace("\\", "/"))).strip(". ")
    return cleaned or "attachment"


class _ExternalActivateSignals(QObject):
    activate = Signal()


class MailWindow(FramelessWindow):
    MIN_WINDOW_SIZE = (900, 650)

    _home_ready = Signal(int, object)
    _others_ready = Signal(str, object)

    _RAIL_KEYS = {"mainWidget": "home", "inboxWidget": "inbox", "accountInterface": "options", "composeInterface": "inbox", "contactsInterface": "contacts", "about": "options", "support": "options", "options": "options"}

    def __init__(self, on_before_show=None, start_hidden=False, locked=False):
        super().__init__()
        self._locked = locked
        self._unlock_dlg = None
        log.log_environment()

        self._settings = load_settings()
        set_lang(pick_lang(self._settings))
        self._page_route_map: dict = {}

        self.setWindowTitle("HOTS Mail")
        self._apply_saved_geometry()
        self.setMinimumSize(*self.MIN_WINDOW_SIZE)

        _ico = self._find_asset("graphic/logo.ico")
        if _ico:
            self.setWindowIcon(QIcon(_ico))

        _logo_top = self._find_asset("graphic/logoS.png")

        self._badge = TaskbarBadge()
        self._badge_count = 0
        self._home_gen = 0
        self._home_ready.connect(self._apply_home)
        self._others_ready.connect(self._apply_others)
        self._focus_on = False
        self._focus_auto = False

        self._build_views()
        self._build_pages()
        self._build_navigation()
        self._on_stack_changed(0)
        self._setup_tray()
        self._setup_shortcuts()
        self._setup_ticker()

        if _logo_top:
            self._setup_top_logo(_logo_top)

        self.closeEvent = self._on_close_event

        # The window is shown cloaked and revealed complete (no grey flash, no parts popping in one by one);
        # `on_before_show` fades the splash screen out first and only then is the window revealed.
        self._hidden_start = bool(start_hidden) and self._tray is not None
        if not self._hidden_start:
            self._locked = False
            QApplication.setQuitOnLastWindowClosed(True)
            self.show_cloaked(ready=self._main_widget.settled, before_reveal=on_before_show)
        QTimer.singleShot(1500, lambda: self._update_badge(force=True))
        self._start_external_activation_listener()
        if updates_on_startup(self._settings):
            QTimer.singleShot(2500, self._check_updates_silently)

        try:
            enable_rounded_corners(int(self.winId()))
        except Exception as e:
            print(f"Windows visual effects warning: {e}")

    def _start_external_activation_listener(self):
        self._ext_activate_signals = _ExternalActivateSignals(self)
        self._ext_activate_signals.activate.connect(self._restore_and_activate)

        shutdown_handle = _k32.CreateEventW(None, True, False, None)

        def _listen():
            handle = None
            try:
                handle = _k32.CreateEventW(None, False, False, _EXTERNAL_ACTIVATE_EVENT_NAME)
                if not handle:
                    return
                # Bounded wait + periodic is_shutting_down() check: an INFINITE wait inside a raw
                # ctypes call can leave this daemon thread stuck in native code at process teardown.
                POLL_MS = 500
                WAIT_OBJECT_0 = 0x0
                WAIT_TIMEOUT = 0x102
                handles = (ctypes.wintypes.HANDLE * 2)(handle, shutdown_handle)
                while True:
                    result = _k32.WaitForMultipleObjects(2, handles, False, POLL_MS)
                    if is_shutting_down():
                        break
                    if result == WAIT_TIMEOUT:
                        continue
                    if result != WAIT_OBJECT_0:
                        break
                    self._ext_activate_signals.activate.emit()
            except Exception as e:
                print(f"External activation listener warning: {e}")
            finally:
                if handle:
                    try:
                        _k32.CloseHandle(handle)
                    except Exception:
                        pass
                if shutdown_handle:
                    try:
                        _k32.CloseHandle(shutdown_handle)
                    except Exception:
                        pass

        self._ext_activate_thread = start_bg_thread(_listen)
        register_wakeup(lambda: _k32.SetEvent(shutdown_handle))

    def _open_startup_mailto(self):
        self._open_mailto(mailto.find_in_args(sys.argv[1:]))
        self._open_eml_file(mailto.find_eml_in_args(sys.argv[1:]))

    def _open_eml_file(self, path: str):
        if not path:
            return
        try:
            with open(path, "rb") as f:
                raw = f.read()
        except OSError as e:
            self._notify(T("att_failed", error=friendly(str(e), short=True)))
            return
        self._show_eml(raw, path=path)

    def _open_mailto(self, url: str):
        data = mailto.parse(url)
        if not data or not self._accounts:
            return
        self._from_contacts = False
        self._reader_before_compose = self._inbox.reader_mode
        self._compose_page.start("new", None, None, "", self._account.email if self._account else "", **data)
        self.switchTo(self._compose_page)
        self._sync_rail()

    def _apply_saved_geometry(self):
        w, h, x, y = _parse_saved_geometry(load_settings().get("geometry", ""))
        if w < self.MIN_WINDOW_SIZE[0] or h < self.MIN_WINDOW_SIZE[1]:
            w, h, x, y = 1100, 700, None, None
        self.resize(w, h)
        if x is not None and y is not None and _geometry_fits_on_screen(x, y, w, h):
            self.move(x, y)
        else:
            cx, cy = _centered_position(w, h)
            if cx is not None and cy is not None:
                self.move(cx, cy)

    def _ask_unlock(self):
        if self._unlock_dlg is not None:
            self._unlock_dlg.activateWindow()
            return
        password_hash = self._get_password_hash()
        if not password_hash:
            self._locked = False
            self._restore_and_activate()
            return
        from .dialogs import PasswordPromptDialog
        dlg = PasswordPromptDialog(None, password_hash, on_success=self._unlocked, on_cancel=lambda: None,
                                   save_hash=self._set_password_hash)
        self._unlock_dlg = dlg
        dlg.finished.connect(lambda *_: setattr(self, "_unlock_dlg", None))
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _unlocked(self):
        self._locked = False
        self._restore_and_activate()

    def _restore_and_activate(self):
        if self._locked:
            self._ask_unlock()
            return
        if self._hidden_start:
            self._hidden_start = False
            QApplication.setQuitOnLastWindowClosed(True)
            self._apply_saved_geometry()
            self.show_cloaked(ready=self._main_widget.settled)
        try:
            state = self.windowState()
            if state & Qt.WindowMinimized:
                self.setWindowState((state & ~Qt.WindowMinimized) | Qt.WindowActive)
            if self.isFullscreenMode() or (state & (Qt.WindowMaximized | Qt.WindowFullScreen)):
                self.show()
            else:
                self.showNormal()
            self.raise_()
            self.activateWindow()
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        except Exception as e:
            print(f"Restore/activate warning: {e}")
        self._update_badge(force=True)
        pending = mailto.take_pending()
        if pending:
            self._open_mailto(pending)
        self._open_eml_file(mailto.take_pending_eml())

    def _check_updates_silently(self):
        from .dialogs._about_shared import _UpdateCheckWorker
        worker = _UpdateCheckWorker(self)
        self._startup_update_worker = worker
        worker.finished_ok.connect(self._on_startup_update_check_ok)
        worker.failed.connect(lambda err: None)
        register_qthread(worker)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    def _on_startup_update_check_ok(self, tag: str, url: str, asset):
        if is_shutting_down() or not shiboken6.isValid(self):
            return
        from .dialogs._about_shared import _parse_version, APP_VERSION
        if _parse_version(tag) > _parse_version(APP_VERSION):
            self._show_update_available_hud(tag)
            options_page = getattr(self, "_options_page", None)
            if options_page is not None and shiboken6.isValid(options_page):
                options_page.apply_known_update(tag, url, asset)

    def _show_update_available_hud(self, tag: str):
        self._dismiss_update_hud()
        banner = InfoBanner.info(
            title=T("update_hud_title"),
            content=T("update_hud_msg", version=tag),
            orient=Qt.Horizontal,
            closable=True,
            duration=-1,
            parent=self,
        )
        banner.set_clickable()
        banner.clicked.connect(self._open_options_from_update_hud)
        self._update_infobar = banner

    def _open_options_from_update_hud(self):
        self._dismiss_update_hud()
        self._nav(self._open_options, "options")()

    def _dismiss_update_hud(self):
        ib = getattr(self, "_update_infobar", None)
        if ib is not None and shiboken6.isValid(ib):
            ib.close()
        self._update_infobar = None

    def _setup_top_logo(self, path: str):
        try:
            pix = QPixmap(path)
            if pix.isNull():
                return

            tb = self.titleBar
            margin = 6
            scale_factor = 0.50
            target_h = max(int((tb.height() - margin) * scale_factor), 12)

            dpr = self.devicePixelRatioF() or 1.0
            target_h_px = max(1, math.ceil(target_h * dpr))
            scaled = pix.scaledToHeight(target_h_px, Qt.SmoothTransformation)
            scaled.setDevicePixelRatio(dpr)

            tb.set_logo(scaled, left_margin=10)
        except Exception as e:
            print(f"Top logo setup warning: {e}")

    def _find_asset(self, name: str) -> str:
        from .resource_utils import resource_path
        p = resource_path(name)
        return p if os.path.exists(p) else ""

    def _sync_rail(self):
        widget = self.stackedWidget.currentWidget()
        if widget is None:
            return
        if widget is self._main_widget:
            key = "home"
        else:
            key = self._page_route_map.get(widget.objectName(), widget.objectName())
            key = self._RAIL_KEYS.get(key, key)
        self._rail.set_current(key if self._rail.tile(key) is not None else None)

    def _nav(self, fn, route_key=None):
        def _wrapper():
            def _deferred():
                fn()
                if route_key:
                    current = self.stackedWidget.currentWidget()
                    if current is not None and current is not self._main_widget:
                        self._page_route_map[current.objectName()] = route_key
                    self._sync_rail()

            QTimer.singleShot(0, _deferred)

        return _wrapper

    def _build_navigation(self):
        self._rail = NavRail(self)
        self._rail.set_logo(self._find_asset("graphic/logo1.png"))
        self.hBoxLayout.insertWidget(0, self._rail)
        self.setTitleBarOffset(NavRail.WIDTH)

        self._rail.add_tile("home", FIF.HOME, "HOTS Mail", on_click=self._go_home)
        self._rail.add_tile("inbox", FIF.MAIL, T("nav_inbox"), on_click=self._go_inbox)
        self._rail.add_tile("contacts", FIF.CONTACTS, T("nav_contacts"), on_click=self._go_contacts)
        self._rail.add_tile("accounts", FIF.PERSON, T("mail_accounts"), bottom=True, focus=False,
                            on_click=lambda: self._inbox.open_account_menu(self._rail.tile("accounts")))
        self._rail.add_tile("options", FIF.SETTING, T("btn_options"),
                            on_click=self._nav(self._open_options, "options"), bottom=True)
        self._rail.set_current("home")
        self._sync_accounts_tint()

    def _build_views(self):
        self._main_widget = HomePage(filter_key=self._settings.get("home_filter", "people"))
        self._main_widget.open_message.connect(self._open_from_home)
        self._main_widget.delete_message.connect(self._delete_from_home)
        self._main_widget.unread_toggled.connect(lambda _on: self._refresh_home())
        self._main_widget.mark_all_read.connect(self._mark_home_read)
        self._main_widget.focus_toggled.connect(self._toggle_focus)
        self._main_widget.compose.connect(lambda: self._compose("new"))
        self._main_widget.filter_changed.connect(self._on_home_filter)
        self.stackedWidget.addWidget(self._main_widget)

        self._inbox = InboxView()
        self._inbox.action.connect(self._on_inbox_action)
        self._inbox.message_selected.connect(self._open_message)
        self._inbox.folder_chosen.connect(self._switch_folder)
        self._inbox.attachment_requested.connect(self._save_attachment)
        self._inbox.attachment_hovered.connect(self._on_attachment_hover)
        self._inbox.attachment_left.connect(self._on_attachment_left)
        self._inbox.unsubscribe_mail.connect(self._compose_unsubscribe)
        self._inbox.mailto_requested.connect(self._open_mailto)
        self._inbox.move_chosen.connect(self._move_selected)
        self._inbox.set_move_source(self._move_entries)
        self._inbox.account_chosen.connect(self._switch_account)
        self._inbox.account_edit_chosen.connect(self._edit_account)
        self._inbox.snooze_chosen.connect(self._snooze_selected)
        self._inbox.category_chosen.connect(self._set_sender_category)
        self._inbox.reader_closed.connect(self._end_triage)
        self._inbox.inbox_zero.connect(self._on_inbox_zero)
        self._inbox.page_step.connect(self._page_step)
        self._inbox.page_edge.connect(self._page_edge)
        self._inbox.search_changed.connect(self._on_search_changed)
        self._inbox.view_filter_changed.connect(lambda: self._reload_mail())
        self.stackedWidget.addWidget(self._inbox)

        self._accounts = accounts.load_accounts()
        saved = str(self._settings.get("active_account", "")).lower()
        self._account = next((a for a in self._accounts if a.email.lower() == saved),
                             self._accounts[0] if self._accounts else None)
        self._sync_worker = None       # the account on screen
        self._bg_worker = None         # the other accounts, one after another - a slow one never holds up the one on screen
        self._resync = False
        self._space_worker = None      # freeing disk space of an account
        self._download_ticker = QTimer(self)      # keeps the progress of a download moving between two pieces
        self._download_ticker.setInterval(150)
        self._download_ticker.timeout.connect(self._tick_downloads)
        self._extra_folders = []       # folders to bring up to date at the next synchronisation (move/delete targets)
        self._bg_queue = []
        self._warm_worker = None
        self._warm = {}         # account -> {"phase": 0 headers / 1 message text, "due": time of the next pass}
        self._warm_timer = QTimer(self)
        self._warm_timer.setSingleShot(True)
        self._warm_timer.timeout.connect(self._warm_step)
        self._body_worker = None
        self._pending_body = None
        self._folder = INBOX
        self._action_queue = []
        self._removal = None
        self._removal_what = ""
        self._triage = False
        self._removal_timer = QTimer(self)
        self._removal_timer.setSingleShot(True)
        self._removal_timer.setInterval(_UNDO_MS)
        self._removal_timer.timeout.connect(self._commit_removal)
        self._undo_toast = UndoToast(self, self._undo_anchor)
        self._undo_toast.undo_clicked.connect(self._undo_removal)
        self._inbox.reader_mode_changed.connect(self._undo_toast.reposition)
        self._notice_toast = NoticeToast(self)
        self._eml_windows = set()
        self._eml_tmp = ""
        self._inbox.reader.pdf_saved.connect(self._notify)
        self.stackedWidget.currentChanged.connect(lambda _i: self._undo_toast.reposition())
        for acc in self._accounts:
            conn = db.connect(acc.email)
            try:
                db.clear_hidden(conn)
            finally:
                conn.close()
        self._action_worker = None
        self._action_error = ""
        self._notice_once = ""
        self._reader_before_compose = False
        self._from_contacts = False
        self._unified = False
        self._role = "inbox"        # folder shown in the combined inbox, chosen by role because names differ per account
        self._page = 0              # page of WINDOW messages shown in the current folder
        self._search = ""           # text in the search box: looks through every stored message, not only one page
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
        self._search_timer.timeout.connect(self._reload_mail)
        self._want_page = None      # page waiting for its older messages to be downloaded
        self._backfill_text = ""    # progress shown while the rest of a folder's history is being downloaded
        self._page_key = None
        self._unified_total = 0
        self._att_jobs = {}
        self._att_note = ""
        _clean_tmp(stale_only=True)
        QApplication.instance().aboutToQuit.connect(lambda: _clean_tmp(stale_only=False))
        self._thumbs = {}
        self._thumb_jobs = {}
        self._thumb_hover = None
        self._thumb_popup = None
        self._thumb_loading = None          # small spinner shown while the picture is being downloaded
        self._thumb_loading_card = None
        self._thumb_loading_timer = QTimer(self)
        self._thumb_loading_timer.setInterval(250)
        self._thumb_loading_timer.timeout.connect(self._check_thumb_loading)
        self._inbox.reader_mode_changed.connect(self._show_downloads)
        self.stackedWidget.currentChanged.connect(lambda _i: self._show_downloads())
        self._sync_timer = QTimer(self)
        self._sync_timer.setInterval(2 * 60 * 1000)
        self._sync_timer.timeout.connect(self._on_sync_timer)
        self._last_sync = 0.0
        self._sync_retried = False
        self._sync_errors = {}
        self._sync_shown = {}
        self._sync_told = set()
        QGuiApplication.instance().applicationStateChanged.connect(self._on_app_state)
        self._idle = {}
        register_wakeup(self._stop_idle)
        self._inbox.set_accounts([a.email for a in self._accounts], self._account.email if self._account else "")
        self._inbox.set_account(self._account.email if self._account else "")
        self._reload_mail()
        if self._account is not None and len(self._accounts) > 1 and self._settings.get("unified_inbox"):
            self._enter_unified(save=False)
        if self._account is not None:
            self._sync_timer.start()
            QTimer.singleShot(1000, self._start_sync)
            QTimer.singleShot(1800, self._open_startup_mailto)
            QTimer.singleShot(3000, self._restart_idle)
            QTimer.singleShot(2000, sender_icons.import_manual_photos)
            QTimer.singleShot(8000, google_contacts.start)
            QTimer.singleShot(4000, lambda: self._contacts_page.reload_async())     # the Contacts page is ready before it is opened

    def _db(self):
        return db.connect(self._account.email)

    def _activate(self, email: str):
        acc = accounts.get_account(email) if email else None
        self._account = acc
        self._unified = False
        self._folder = INBOX
        self._action_error = ""
        self._notice_once = ""
        self._save_settings_merged(active_account=acc.email if acc else "", unified_inbox=False)
        self._inbox.set_accounts([a.email for a in self._accounts], acc.email if acc else "")
        self._inbox.set_account(acc.email if acc else "")
        self._sync_accounts_tint()
        self._inbox.set_reader_mode(False)
        self._inbox.clear_selection()
        self._reload_mail()
        if acc is None:
            self._sync_timer.stop()
        else:
            self._sync_timer.start()
            self._request_sync()

    def _switch_account(self, email: str):
        if email == UNIFIED_ACCOUNT:
            if not self._unified:
                self._enter_unified()
        elif self._unified or self._account is None or email.lower() != self._account.email.lower():
            self._activate(email)
        raw = self._sync_shown.get(email.lower())
        if raw and email.lower() not in self._sync_told:
            self._sync_told.add(email.lower())
            QTimer.singleShot(0, lambda: HOTSDialog.error(
                self, T("sync_err_title"), T("sync_err_msg", email=email, reason=friendly(raw, details=True))))

    # ---- shared inbox: one list with the mail of all accounts.
    # The list key of a mail is account index * _KEY_SPAN + uid; the account that owns the
    # selected mail becomes the active one, so all single-message code keeps working unchanged.
    def _account_index(self, email: str) -> int:
        for i, a in enumerate(self._accounts):
            if a.email.lower() == email.lower():
                return i
        return 0

    def _key_for(self, email: str, uid: int) -> int:
        return self._account_index(email) * _KEY_SPAN + uid if self._unified else uid

    def _vk(self, uid: int) -> int:
        """uid of a mail of the active account -> key used by the list."""
        return self._key_for(self._account.email, uid) if self._account else uid

    def _split_key(self, key: int):
        if not self._unified:
            return (self._account.email if self._account else ""), key
        idx, uid = divmod(key, _KEY_SPAN)
        return (self._accounts[idx].email if idx < len(self._accounts) else ""), uid

    def _focus(self, key: int) -> int:
        """Makes the owner of a list key the active account; returns the real uid."""
        email, uid = self._split_key(key)
        if self._unified and email:
            if self._account is None or self._account.email.lower() != email.lower():
                acc = accounts.get_account(email)
                if acc is not None:
                    self._account = acc
            self._folder = self._fol(email) or INBOX
        return uid

    def _fol(self, email: str):
        """Folder holding the current view for this account (in the combined inbox: the one with the chosen role)."""
        if not self._unified:
            return self._folder
        return INBOX if self._role == "inbox" else self._folder_by_role(self._role, email)

    def _group_rows(self, rows: list) -> dict:
        groups = {}
        for r in rows:
            groups.setdefault(r["email"], []).append(r)
        return groups

    def _sync_accounts_tint(self):
        """The 'Accounts' button is coloured while the combined inbox ("All accounts") is shown."""
        rail = getattr(self, "_rail", None)
        if rail is not None:   # the combined inbox can be restored while the views are built, before the rail exists
            rail.set_tile_tint("accounts", all_accounts_tint() if self._unified else None)

    def _enter_unified(self, save: bool = True):
        self._unified = True
        self._role = "inbox"
        self._folder = INBOX
        self._action_error = ""
        self._notice_once = ""
        if save:
            self._save_settings_merged(unified_inbox=True)
        self._inbox.set_accounts([a.email for a in self._accounts], UNIFIED_ACCOUNT)
        self._inbox.set_account(T("mail_all_accounts"), unified=True)
        self._sync_accounts_tint()
        self._inbox.set_reader_mode(False)
        self._inbox.clear_selection()
        self._reload_mail()
        self._sync_timer.start()
        if save:
            self._on_sync_timer()
        else:
            QTimer.singleShot(1500, self._on_sync_timer)

    def _on_search_changed(self, text: str):
        text = text.strip()
        if text != self._search:
            self._search = text
            self._search_timer.start()

    def _unified_rows(self):
        rows = []
        roles = {"inbox": 0}   # unread count per folder role, summed over the accounts
        totals = {}            # number of messages per folder role, summed over the accounts
        view = self._inbox.view_filter()
        narrowed = bool(self._search or any(view.values()))
        offset = 0 if narrowed else self._page * WINDOW
        limit = 1000 if narrowed else offset + WINDOW
        stored = 0
        for idx, acc in enumerate(self._accounts):
            conn = db.connect(acc.email)
            try:
                unread = db.unread_by_folder(conn)
                by_role = {}
                size = {}
                for f in db.list_folders(conn):
                    size[f["name"]] = f["total"]
                    if f["role"]:
                        by_role.setdefault(f["role"], f["name"])
                by_role["inbox"] = INBOX
                for role, name in by_role.items():
                    roles[role] = roles.get(role, 0) + unread.get(name, 0)
                    totals[role] = totals.get(role, 0) + size.get(name, 0)
                name = by_role.get(self._role)
                part = db.messages(conn, name, limit, search=self._search, **view) if name else []
                stored += db.stored_count(conn, name) if name else 0
            finally:
                conn.close()
            for r in part:
                d = dict(r)
                d["uid"] = idx * _KEY_SPAN + r["uid"]
                d["email"] = acc.email
                rows.append(d)
        rows.sort(key=lambda d: (d["date_ts"], d["uid"]), reverse=True)
        self._unified_total = 0 if narrowed else stored
        return (rows[:limit] if narrowed else rows[offset:offset + WINDOW]), roles, totals

    def _open_account_active(self):
        self._open_account(self._account.email if self._account else "")

    def _on_inbox_action(self, name: str):
        if name == "add_account":
            self._nav(self._open_account, "options")()
        elif name == "edit_account":
            self._nav(self._open_account_active, "options")()
        elif name == "back":
            self._go_home()
        elif name == "refresh":
            self._request_sync()
        elif name in ("new", "reply", "reply_all", "forward", "edit_draft"):
            self._compose(name)
        elif name == "delete":
            self._delete_selected()
        elif name == "archive":
            self._archive_selected()
        elif name == "block_sender":
            self._block_selected()
        elif name == "triage":
            self._start_triage()
        elif name == "save_eml":
            self._save_eml()
        elif name == "mark_read":
            self._toggle_read()
        elif name == "flag":
            self._toggle_flag()
        elif name == "mark_folder_read":
            self._mark_folder_read()
        elif name in ("empty_trash", "empty_junk"):
            self._empty_folder(name.partition("_")[2])

    def _view_targets(self) -> list:
        """(account, folder) pairs behind the list: every account in the combined inbox, otherwise the open one."""
        emails = [a.email for a in self._accounts] if self._unified else ([self._account.email] if self._account else [])
        return [(email, folder) for email in emails if (folder := self._fol(email))]

    def _mark_folder_read(self):
        found = []
        for email, folder in self._view_targets():
            conn = db.connect(email)
            try:
                uids = db.unread_uids(conn, folder)
            finally:
                conn.close()
            if uids:
                found.append((email, folder, uids))
        total = sum(len(uids) for _e, _f, uids in found)
        if total > 10 and not HOTSDialog.ask(self, T("home_mark_all"), T("home_mark_all_confirm", n=total)):
            return
        self._action_error = ""
        for email, folder, uids in found:
            conn = db.connect(email)
            try:
                db.set_unread_many(conn, folder, uids, False)
            finally:
                conn.close()
            self._action_queue.append((email, folder, uids, "read", ""))
        self._reload_mail()
        self._run_next_action()

    def _empty_folder(self, role: str):
        """Trash or Spam: deletes everything in it for good (in the combined inbox: for every account)."""
        targets = self._view_targets()
        count = 0
        for email, folder in targets:
            conn = db.connect(email)
            try:
                count += max(db.folder_total(conn, folder), db.stored_count(conn, folder))
            finally:
                conn.close()
        if not count or not HOTSDialog.ask(self, T(f"mail_empty_{role}"), T(f"mail_empty_{role}_confirm", n=count)):
            return
        self._action_error = ""
        for email, folder in targets:
            self._action_queue.append((email, folder, [], "empty", ""))
            conn = db.connect(email)
            try:
                db.delete_messages(conn, folder, db.uids(conn, folder))
                db.set_folder_total(conn, folder, 0)
            finally:
                conn.close()
        self._inbox.set_reader_mode(False)
        self._inbox.clear_selection()
        self._reload_mail()
        self._run_next_action()

    def _go_contacts(self):
        self._contacts_page.reload_async()
        self.switchTo(self._contacts_page)
        self._sync_rail()

    def _show_contact_messages(self, address: str):
        if len(self._accounts) > 1 and not self._unified:
            self._enter_unified()
        self._switch_folder(INBOX)
        self._inbox.set_reader_mode(False)
        self._inbox.clear_selection()
        self._inbox.set_view("all", False)
        self._inbox.set_search(f"from:{address}")
        self.switchTo(self._inbox)
        self._sync_rail()

    def _delete_contact_messages(self, addresses: list):
        """Contacts -> Delete 'together with all their messages': everything received from these addresses goes
        to the Trash (messages already in the Trash, or accounts without one, are deleted for good)."""
        keys = sorted({a.strip().lower() for a in addresses if a.strip()})
        if not keys:
            return
        batch = []
        marks = ",".join("?" * len(keys))
        for acc in accounts.load_accounts():
            conn = db.connect(acc.email)
            try:
                trash = db.folder_by_role(conn, "trash")
                by_folder = {}
                for folder, uid in conn.execute(
                        f"SELECT folder, uid FROM messages WHERE lower(address) IN ({marks})", keys).fetchall():
                    by_folder.setdefault(folder, []).append(uid)
                for folder, uids in by_folder.items():
                    permanent = trash is None or folder == trash
                    batch.append((acc.email, folder, uids, "delete" if permanent else "move",
                                  "" if permanent else trash))
            finally:
                conn.close()
        if batch:
            self._stage_removal(batch, "deleted")
        self._reload_mail()

    def _compose_to(self, address: str):
        self._reader_before_compose = False
        self._from_contacts = True
        self._compose_page.start("new", None, None, "", self._account.email if self._account else "", to=address)
        self.switchTo(self._compose_page)
        self._sync_rail()

    def _compose_unsubscribe(self, to: str, subject: str, text: str):
        self._from_contacts = False
        self._reader_before_compose = self._inbox.reader_mode
        self._compose_page.start("new", None, None, "", self._account.email if self._account else "",
                                 to=to, subject=subject or "Unsubscribe", text=text or "Unsubscribe")
        self.switchTo(self._compose_page)
        self._sync_rail()

    def _on_send_failed(self):
        """The message did not go and its page is not on screen: it is shown again, with the text and the reason."""
        if is_shutting_down() or not shiboken6.isValid(self):
            return
        self._restore_and_activate()
        self.switchTo(self._compose_page)
        self._sync_rail()

    def _on_compose_closed(self):
        if self._from_contacts:
            self._from_contacts = False
            self._go_contacts()
        elif self._reader_before_compose and self._inbox.selected_uid is not None:
            self.switchTo(self._inbox)
            self._sync_rail()
        else:
            self._go_inbox()

    def _compose(self, mode: str):
        self._from_contacts = False
        self._reader_before_compose = self._inbox.reader_mode
        row = body = None
        if mode != "new":
            uid = self._inbox.selected_uid
            if uid is None:
                return
            uid = self._focus(uid)
            conn = self._db()
            try:
                row = db.message(conn, self._folder, uid)
                body = db.body(conn, self._folder, uid)
            finally:
                conn.close()
            if row is None:
                return
        if mode == "edit_draft" and body is None:
            return
        self._compose_page.start("draft" if mode == "edit_draft" else mode, row, body, self._folder,
                                 self._account.email if self._account else "")
        self.switchTo(self._compose_page)
        self._sync_rail()

    def _on_message_sent(self):
        self._from_contacts = False
        settings = load_settings()
        if setting_flag(settings, "sound_sent", True) and not quiet_now(settings):
            sounds.play("sent", settings.get("sound_sent_choice", ""))
        self._go_inbox()
        self._reload_mail()
        notice = self._compose_page.take_sent_notice()
        self._inbox.set_status(notice or T("compose_sent"))
        if notice:
            self._notify(notice)

    def _on_draft_saved(self):
        self._from_contacts = False
        self._go_inbox()
        self._reload_mail()
        self._inbox.set_status(T("compose_draft_saved"))
        self._notice_once = T("compose_draft_saved")
        self._request_sync()

    def _on_home_filter(self, key: str):
        self._save_settings_merged(home_filter=key)
        self._reload_mail()

    def _go_home(self):
        self.switchTo(self._main_widget)
        self._sync_rail()

    def _go_inbox(self):
        self._inbox.set_reader_mode(False)
        if self.stackedWidget.currentWidget() is not self._inbox:
            self._inbox.set_view("all", False)
        self.switchTo(self._inbox)
        self._sync_rail()

    def _open_from_home(self, email: str, uid: int):
        if not self._unified:
            self._switch_account(email)
        self._switch_folder(INBOX)
        key = self._key_for(email, uid)
        self._go_inbox()
        self._inbox.set_view("all", False)
        self._inbox.clear_search()
        self._inbox.clear_selection()
        self._inbox.select_uid(key)
        self._inbox.set_reader_mode(self._inbox.selected_uid == key)

    def _search_from_home(self):
        self._go_inbox()
        self._inbox.focus_search()

    def _reload_mail(self, refresh_list: bool = True):
        if self._account is None:
            self._unread_total = 0
            self._inbox.set_folders([], INBOX)
            self._inbox.set_messages([])
            self._main_widget.set_data((0, 0, 0), [])
            self._badge_count = 0
            self._update_badge()
            return
        if self._unified:
            if self._page_key != ("unified", self._role):
                self._page_key, self._page, self._want_page = ("unified", self._role), 0, None
            rows, roles, totals = self._unified_rows()
            while not rows and self._page and self._unified_total:
                self._page -= 1
                rows, roles, totals = self._unified_rows()
            roles.setdefault(self._role, 0)
            self._unread_total = roles[self._role]
            self._inbox.set_folders([(role, role, n, totals.get(role, 0)) for role, n in roles.items()], self._role)
            self._inbox.set_page(self._page * WINDOW, WINDOW, self._unified_total)
            if refresh_list:
                self._inbox.set_messages(rows, self._search)
            self._refresh_home()
            self._find_elsewhere()
            return
        conn = self._db()
        try:
            folders = db.list_folders(conn)
            if folders and self._folder not in {r["name"] for r in folders}:
                self._folder = INBOX
            if self._page_key != (self._account.email, self._folder):
                self._page_key, self._page, self._want_page = (self._account.email, self._folder), 0, None
            view = self._inbox.view_filter()
            narrowed = bool(self._search or any(view.values()))     # a search or a filter: all matches, not one page
            if narrowed:
                rows = db.messages(conn, self._folder, 1000, search=self._search, **view)
            else:
                rows = db.messages(conn, self._folder, WINDOW, self._page * WINDOW)
                while not rows and self._page:
                    self._page -= 1
                    rows = db.messages(conn, self._folder, WINDOW, self._page * WINDOW)
            current_counts = db.unread_counts(conn, self._folder)
            unread = db.unread_by_folder(conn)
            total = db.folder_total(conn, self._folder)
        finally:
            conn.close()
        self._unread_total = sum(current_counts.values())
        entries = [(r["name"], r["role"], unread.get(r["name"], 0), r["total"]) for r in folders]
        self._inbox.set_folders(entries or [(INBOX, "inbox", unread.get(INBOX, 0), 0)], self._folder)
        self._inbox.set_page(self._page * WINDOW, WINDOW, 0 if narrowed else total)
        if refresh_list:
            self._inbox.set_messages(rows, self._search)
        self._refresh_home()
        self._find_elsewhere()

    def _find_elsewhere(self):
        if not self._search or (not self._unified and not self._account):
            return
        emails = [a.email for a in self._accounts] if self._unified else [self._account.email]
        start_bg_thread(self._read_elsewhere, self._search, emails, self._unified,
                        self._role if self._unified else self._folder)

    def _read_elsewhere(self, text: str, emails: list, unified: bool, current: str):
        found = {}
        for email in emails:
            try:
                conn = db.connect(email)
            except Exception:
                continue
            try:
                targets = {}
                for f in db.list_folders(conn):
                    if f["role"] in ("trash", "junk"):
                        continue
                    if unified:
                        if f["role"]:
                            targets.setdefault(f["role"], f["name"])
                    else:
                        targets[f["name"]] = f["name"]
                if unified:
                    targets["inbox"] = INBOX
                roles = {f["name"]: f["role"] for f in db.list_folders(conn)}
                for key, name in targets.items():
                    if key == current:
                        continue
                    n = len(db.messages(conn, name, 1000, search=text))
                    if n:
                        label = display_name(key, key) if unified else display_name(name, roles.get(name, ""))
                        entry = found.setdefault(key, [key, label, 0, False])
                        entry[2] += n
                        entry[3] = entry[3] or n >= 1000
            except Exception:
                pass
            finally:
                conn.close()
        if not is_shutting_down():
            self._others_ready.emit(text, [tuple(v) for v in found.values()])

    def _apply_others(self, text: str, hits: list):
        if shiboken6.isValid(self) and text == self._search:
            self._inbox.set_other_hits(text, hits)

    def _page_missing(self, page: int) -> int:
        """How many messages of `page` (and the pages before it) are not on disk yet (still being downloaded)."""
        conn = self._db()
        try:
            need = min((page + 1) * WINDOW, db.folder_total(conn, self._folder))
            return max(0, need - db.stored_count(conn, self._folder))
        finally:
            conn.close()

    def _stored_last_page(self) -> int:
        conn = self._db()
        try:
            return max(0, (db.stored_count(conn, self._folder) - 1) // WINDOW)
        finally:
            conn.close()

    def _queue_bg(self, email: str):
        if is_shutting_down() or not shiboken6.isValid(self):
            return
        if email.lower() not in (e.lower() for e in self._bg_queue):
            self._bg_queue.append(email)
        if self._bg_worker is None:
            self._start_next_bg()

    def _page_step(self, step: int):
        self._go_page(max(0, self._page + step))

    def _page_edge(self, edge: int):
        """First (newest) or last (oldest) page of the folder."""
        if self._account is None:
            return
        page = 0
        if edge > 0 and self._unified:
            page = max(0, (self._unified_total - 1) // WINDOW)
        elif edge > 0:
            conn = self._db()
            try:
                page = max(0, (db.folder_total(conn, self._folder) - 1) // WINDOW)
            finally:
                conn.close()
        self._go_page(page)

    def _go_page(self, page: int):
        if self._account is None:
            return
        if self._unified:
            page = min(page, max(0, (self._unified_total - 1) // WINDOW))
            if page != self._page:
                self._page = page
                self._reload_mail()
            return
        if page == self._page:
            return
        if self._page_missing(page):
            self._want_page = page
            self._request_sync()
            return
        self._page = page
        self._reload_mail()

    def _refresh_home(self):
        """The home page is a shared inbox: the newest mail from all accounts."""
        key = self._main_widget.filter_key
        category = "" if key == "all" else key
        self._home_gen += 1
        start_bg_thread(self._read_home, self._home_gen, [acc.email for acc in self._accounts], category,
                        self._main_widget.unread_only)

    def _read_home(self, gen: int, emails: list, category: str, unread_only: bool):
        totals = {"people": 0, "newsletters": 0, "notifications": 0}
        pool = []
        try:
            for email in emails:
                conn = db.connect(email)
                try:
                    counts = db.unread_counts(conn, INBOX)
                    rows = db.messages(conn, INBOX, 50, unread_only=unread_only, category=category)
                finally:
                    conn.close()
                for name, n in counts.items():
                    totals[name] += n
                pool += [(r["date_ts"], r["uid"], r["sender"], r["subject"], bool(r["unread"]), email, r["address"],
                          row_auth(r)) for r in rows]
        except Exception:
            log.get("app").exception("Could not read the home page mail")
            return
        pool.sort(key=lambda t: (t[0], t[1]), reverse=True)
        if not is_shutting_down():
            self._home_ready.emit(gen, (totals, pool))

    def _apply_home(self, gen: int, data):
        if gen != self._home_gen or is_shutting_down() or not shiboken6.isValid(self):
            return
        totals, pool = data
        self._badge_count = totals["people"] if self._focus_on else sum(totals.values())
        self._update_badge()
        self._main_widget.set_data(
            (totals["people"], totals["newsletters"], totals["notifications"]),
            [t[1:7] + (t[0], t[7]) for t in pool[:50]],
            len(self._accounts) > 1,
        )

    def _delete_from_home(self, email: str, uid: int):
        """Bin icon on a home-page row: to the Trash, or for good when the account has no Trash."""
        trash = self._folder_by_role("trash", email)
        if trash is None and not HOTSDialog.ask(self, T("mail_delete"), T("mail_delete_confirm")):
            return
        self._stage_removal([(email, INBOX, [uid], "move" if trash else "delete", trash or "")], "deleted")
        self._reload_mail()

    def _mark_home_read(self):
        """Marks every unread inbox message of the home page's current category as read."""
        key = self._main_widget.filter_key
        category = "" if key == "all" else key
        found = []
        for acc in self._accounts:
            conn = db.connect(acc.email)
            try:
                uids = db.unread_uids(conn, INBOX, category)
            finally:
                conn.close()
            if uids:
                found.append((acc.email, uids))
        total = sum(len(uids) for _email, uids in found)
        if total > 10 and not HOTSDialog.ask(self, T("home_mark_all"), T("home_mark_all_confirm", n=total)):
            return
        self._action_error = ""
        for email, uids in found:
            conn = db.connect(email)
            try:
                db.set_unread_many(conn, INBOX, uids, False)
            finally:
                conn.close()
            self._action_queue.append((email, INBOX, uids, "read", ""))
        self._reload_mail()
        self._run_next_action()

    def _switch_folder(self, name: str):
        if self._unified:
            role = "inbox" if name == INBOX else name
            if role == self._role:
                return
            self._role = role
            self._folder = (self._fol(self._account.email) or INBOX) if self._account else INBOX
        else:
            if name == self._folder:
                return
            self._folder = name
        self._action_error = ""
        self._inbox.set_reader_mode(False)
        self._inbox.clear_selection()
        self._reload_mail()
        if self._unified:
            self._on_sync_timer()
        else:
            self._request_sync()

    def _open_message(self, uid: int):
        uid = self._focus(uid)
        conn = self._db()
        try:
            row = db.message(conn, self._folder, uid)
            body = db.body(conn, self._folder, uid)
        finally:
            conn.close()
        reader = self._inbox.reader
        reader.image_account = self._account.email if self._account else ""
        if row is None:
            reader.show_placeholder()
            return
        if body is not None and body["unsub_post"] >= 0:
            reader.show_message(row, body)
            self._warm_attachments(body)
            if row["unread"]:
                self._mark_read_cached(uid)
            return
        reader.show_loading(row)
        self._request_body(self._folder, uid, bool(row["unread"]))

    def _mark_read_cached(self, uid: int):
        self._action_error = ""
        conn = self._db()
        try:
            db.set_unread_many(conn, self._folder, [uid], False)
        finally:
            conn.close()
        self._action_queue.append((self._account.email, self._folder, [uid], "read", ""))
        self._inbox.set_rows_unread([self._vk(uid)], False)
        self._reload_mail(refresh_list=False)
        self._run_next_action()

    def _request_body(self, folder: str, uid: int, mark_seen: bool = True):
        if self._body_worker is not None:
            self._pending_body = (self._account.email, folder, self._vk(uid))
            return
        acc = self._account
        password = accounts.get_password(acc.email) if acc else ""
        if not password:
            return
        worker = BodyWorker(acc, password, folder, uid, mark_seen, self)
        worker.loaded.connect(self._on_body_loaded)
        worker.failed.connect(self._on_body_failed)
        worker.gone.connect(self._on_body_gone)
        worker.finished.connect(self._on_body_finished)
        register_qthread(worker)
        self._body_worker = worker
        worker.start()

    def _body_is_current(self, uid: int) -> bool:
        worker = self._body_worker
        return (worker is not None and self._account is not None and worker.acc.email == self._account.email
                and worker.folder == self._folder and self._inbox.selected_uid == self._vk(uid))

    def _on_body_loaded(self, uid: int):
        if is_shutting_down() or not shiboken6.isValid(self):
            return
        worker = self._body_worker
        if worker is None or self._account is None or worker.acc.email != self._account.email:
            return
        current = self._body_is_current(uid)
        if worker.mark_seen:
            self._inbox.set_rows_unread([self._vk(uid)], False)
        self._reload_mail(refresh_list=False)
        if current:
            conn = self._db()
            try:
                row = db.message(conn, self._folder, uid)
                body = db.body(conn, self._folder, uid)
            finally:
                conn.close()
            if row is not None and body is not None:
                self._inbox.reader.image_account = self._account.email
                self._inbox.reader.show_message(row, body)
                self._warm_attachments(body)

    def _on_body_failed(self, uid: int, error: str):
        if is_shutting_down() or not shiboken6.isValid(self) or not self._body_is_current(uid):
            return
        conn = self._db()
        try:
            row = db.message(conn, self._folder, uid)
        finally:
            conn.close()
        if row is not None:
            self._inbox.reader.show_error(row, friendly(error, sep=" "))

    def _on_body_gone(self, uid: int):
        """The server no longer has this message: forget the stored copy now instead of showing an error."""
        if is_shutting_down() or not shiboken6.isValid(self):
            return
        worker = self._body_worker
        if worker is None:
            return
        current = self._body_is_current(uid)
        conn = db.connect(worker.acc.email)
        try:
            db.delete_messages(conn, worker.folder, [uid])
        finally:
            conn.close()
        schedule_repair(worker.acc.email, worker.folder, [uid])     # if it was only a hiccup, the next sync restores it
        if self._account is not None and worker.acc.email == self._account.email:
            if current:
                self._inbox.reader.show_placeholder()
            self._reload_mail()

    def _on_body_finished(self):
        worker, self._body_worker = self._body_worker, None
        if worker is not None:
            worker.deleteLater()
        pending, self._pending_body = self._pending_body, None
        if (pending is not None and self._account is not None and pending[0] == self._account.email
                and pending[1] == self._folder and pending[2] == self._inbox.selected_uid):
            QTimer.singleShot(0, lambda: self._open_message(pending[2]))

    def _warm_attachments(self, body):
        """A mail with attachments is open: their connection is opened now, not at the first hover or click."""
        if self._account is None or not json.loads(body["attachments"] or "[]"):
            return
        password = accounts.get_password(self._account.email)
        if password:
            imap_session.warm(self._account, password, self._folder, "attachments")

    def _attachment_names(self, uid: int) -> list:
        conn = self._db()
        try:
            body = db.body(conn, self._folder, uid)
        finally:
            conn.close()
        return json.loads(body["attachments"] or "[]") if body is not None else []

    def _save_attachment(self, index: int):
        uid = self._inbox.selected_uid
        if uid is not None:
            uid = self._focus(uid)
        acc = self._account
        password = accounts.get_password(acc.email) if acc else ""
        if uid is None or not password:
            return
        names = self._attachment_names(uid)
        if not 0 <= index < len(names):
            return
        if names[index][0].lower().endswith(".eml"):
            self._open_attachment_eml(acc, password, uid, index)
            return
        path = ask_save_path(self, T("reader_save_title"), _safe_filename(names[index][0]))
        if not path:
            return
        self._run_download(AttachmentWorker(acc, password, self._folder, uid, index, path, self), Path(path).name)
        self.activateWindow()

    def _on_attachment_hover(self, index: int, card):
        self._thumb_hover = (index, card)
        QTimer.singleShot(250, lambda: self._start_thumb(index, card))

    def _on_attachment_left(self):
        self._thumb_hover = None
        self._hide_thumb_loading()
        if self._thumb_popup is not None:
            self._thumb_popup.hide()

    def _show_thumb_loading(self, card):
        """A big picture takes a while to download: show a small spinner where the preview will appear."""
        if not shiboken6.isValid(card) or not self._cursor_on_card(card):
            return
        if self._thumb_loading is None:
            frame = QFrame(None, Qt.ToolTip | Qt.FramelessWindowHint)
            frame.setObjectName("thumbLoading")
            frame.setAttribute(Qt.WA_ShowWithoutActivating)
            frame.setAttribute(Qt.WA_TransparentForMouseEvents)
            frame.setAttribute(Qt.WA_TranslucentBackground)
            frame.setStyleSheet(f"QFrame#thumbLoading {{ background: {DARK['popup_bg']}; "
                                f"border: 1px solid {DARK['border_soft']}; border-radius: 8px; }}")
            lay = QVBoxLayout(frame)
            lay.setContentsMargins(10, 10, 10, 10)
            ring = IndeterminateProgressRing()
            ring.setFixedSize(24, 24)
            ring.setStrokeWidth(3)
            lay.addWidget(ring)
            self._thumb_loading = frame
        frame = self._thumb_loading
        frame.adjustSize()
        self._place_near_card(frame, card)
        frame.show()
        self._thumb_loading_card = card
        self._thumb_loading_timer.start()

    def _hide_thumb_loading(self):
        self._thumb_loading_timer.stop()
        self._thumb_loading_card = None
        if self._thumb_loading is not None:
            self._thumb_loading.hide()

    def _check_thumb_loading(self):
        # safety net: the spinner never outlives the cursor being over the attachment
        card = self._thumb_loading_card
        if card is None or not shiboken6.isValid(card) or not self._cursor_on_card(card):
            self._hide_thumb_loading()

    @staticmethod
    def _cursor_on_card(card) -> bool:
        return card.isVisible() and card.rect().contains(card.mapFromGlobal(QCursor.pos()))

    @staticmethod
    def _place_near_card(popup, card):
        top_left = card.mapToGlobal(QPoint(0, 0))
        screen = QGuiApplication.screenAt(top_left) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        x = max(area.left(), min(top_left.x(), area.right() - popup.width()))
        y = top_left.y() - popup.height() - 6
        if y < area.top():
            y = top_left.y() + card.height() + 6
        popup.move(x, y)

    def _start_thumb(self, index: int, card):
        if self._thumb_hover is None or self._thumb_hover[1] is not card or not shiboken6.isValid(card):
            return
        uid = self._inbox.selected_uid
        if uid is not None:
            uid = self._focus(uid)
        acc = self._account
        password = accounts.get_password(acc.email) if acc else ""
        if uid is None or not password:
            return
        names = self._attachment_names(uid)
        if not 0 <= index < len(names):
            return
        name, size = names[index][0], names[index][1]
        ext = Path(name).suffix.lower()
        if ext not in _THUMB_EXT or size > _THUMB_MAX_BYTES:
            return
        key = (acc.email.lower(), self._folder, uid, index)
        pix = self._thumbs.get(key)
        if pix is not None:
            self._show_thumb(pix, card)
            return
        self._show_thumb_loading(card)
        if key in self._thumb_jobs.values():
            return
        tmp = _new_tmp(ext)
        worker = AttachmentWorker(acc, password, self._folder, uid, index, tmp, self)
        worker.finished_ok.connect(lambda path, k=key: self._on_thumb_ready(k, path))
        worker.failed.connect(lambda _error, p=tmp: (_remove_tmp(p), self._hide_thumb_loading()))
        worker.finished.connect(lambda w=worker: self._on_thumb_finished(w))
        self._thumb_jobs[worker] = key
        register_qthread(worker)
        worker.start()

    def _on_thumb_finished(self, worker):
        self._thumb_jobs.pop(worker, None)
        worker.deleteLater()

    def _on_thumb_ready(self, key, path: str):
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid():
            reader.setScaledSize(size.scaled(*_THUMB_BOX, Qt.KeepAspectRatio))
        image = reader.read()
        _remove_tmp(path)
        if image.isNull() or is_shutting_down():
            self._hide_thumb_loading()
            return
        if len(self._thumbs) >= _THUMB_CACHE:
            self._thumbs.pop(next(iter(self._thumbs)))
        self._thumbs[key] = QPixmap.fromImage(image)
        if self._thumb_hover is not None and shiboken6.isValid(self._thumb_hover[1]):
            index, card = self._thumb_hover
            if key[3] == index and self._inbox.selected_uid is not None and self._focus(self._inbox.selected_uid) == key[2]:
                self._show_thumb(self._thumbs[key], card)

    def _show_thumb(self, pix, card):
        if not shiboken6.isValid(card) or not card.underMouse():
            return
        self._hide_thumb_loading()
        if self._thumb_popup is None:
            popup = QLabel(None, Qt.ToolTip | Qt.FramelessWindowHint)
            popup.setAttribute(Qt.WA_ShowWithoutActivating)
            popup.setAttribute(Qt.WA_TransparentForMouseEvents)
            popup.setAlignment(Qt.AlignCenter)
            self._thumb_popup = popup
        popup = self._thumb_popup
        popup.setStyleSheet(f"background: {DARK['popup_bg']}; border: 1px solid {DARK['border_soft']};"
                            " border-radius: 8px; padding: 4px;")
        popup.setPixmap(pix)
        popup.adjustSize()
        self._place_near_card(popup, card)
        popup.show()

    def _open_attachment_eml(self, acc, password: str, uid: int, index: int):
        if any(not job["shown"] for job in self._att_jobs.values()):
            self._notify(T("reader_loading"))
            return
        self._eml_tmp = _new_tmp(".eml")
        self._notify(T("reader_loading"))
        worker = AttachmentWorker(acc, password, self._folder, uid, index, self._eml_tmp, self)
        worker.finished_ok.connect(self._on_eml_ready)
        worker.failed.connect(self._on_eml_failed)
        self._run_download(worker, "", shown=False)

    def _remove_eml_tmp(self):
        _remove_tmp(self._eml_tmp)

    def _on_eml_ready(self, path: str):
        with open(path, "rb") as f:
            raw = f.read()
        self._remove_eml_tmp()
        self._show_eml(raw, saveable=True)

    def _on_eml_failed(self, error: str):
        self._remove_eml_tmp()
        self._notify(T("att_failed", error=friendly(error, short=True)))

    def _show_eml(self, raw: bytes, saveable: bool = False, path: str = ""):
        try:
            win = EmlWindow(raw, saveable, len(self._eml_windows), path)
        except Exception as e:
            self._notify(T("att_failed", error=friendly(str(e), short=True)))
            return
        win.compose_requested.connect(self._compose_from_eml)
        win.destroyed.connect(lambda _o=None, w=win: self._eml_windows.discard(w))
        self._eml_windows.add(win)

    def _compose_from_eml(self, mode: str, row, body):
        if self._account is None:
            return
        self._from_contacts = False
        self._reader_before_compose = False
        self._compose_page.start(mode, row, body, "", self._account.email)
        self.switchTo(self._compose_page)
        self._sync_rail()
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def _save_eml(self):
        uid = self._inbox.selected_uid
        if uid is not None:
            uid = self._focus(uid)
        acc = self._account
        password = accounts.get_password(acc.email) if acc else ""
        if uid is None or not password:
            return
        conn = self._db()
        try:
            row = db.message(conn, self._folder, uid)
        finally:
            conn.close()
        if row is None:
            return
        start = downloads_path(_safe_filename(row["subject"] or "mail") + ".eml")
        with quiet_faulthandler():
            path, _filter = QFileDialog.getSaveFileName(self, T("mail_save_eml"), start, "E-mail (*.eml)")
        if not path:
            return
        if not path.lower().endswith(".eml"):
            path += ".eml"
        self._run_download(AttachmentWorker(acc, password, self._folder, uid, -1, path, self), Path(path).name,
                           "mail_eml_saved")

    def _run_download(self, worker, name: str, saved_key: str = "att_saved", shown: bool = True):
        self._att_jobs[worker] = {"name": name, "percent": None, "done": False, "shown": shown,
                                  "t": 0.0, "rate": 0.0, "span": 1.0}
        if shown:
            worker.progress.connect(lambda percent, w=worker: self._on_download_progress(w, percent))
            worker.finished_ok.connect(lambda path, w=worker: self._on_download_done(w, T(saved_key, path=path)))
            worker.failed.connect(
                lambda error, w=worker: self._on_download_done(w, T("att_failed", error=friendly(error, short=True))))
        worker.finished.connect(lambda w=worker: self._on_download_finished(w))
        register_qthread(worker)
        worker.start()
        if shown:
            self._show_downloads()

    def _show_downloads(self):
        jobs = [job for job in self._att_jobs.values() if job["shown"] and not job["done"]]
        if not jobs:
            return
        known = [self._shown_percent(job) for job in jobs if job["percent"] is not None]
        text = T("att_saving_named", name=jobs[0]["name"]) if len(jobs) == 1 else T("att_saving_many", n=len(jobs))
        if known:
            text += f" {sum(known) // len(known)}%"
        if self._att_note:
            text = f"{self._att_note}  ·  {text}"
        self._notify_download(text, sticky=True)

    @staticmethod
    def _shown_percent(job) -> int:
        """The progress arrives one downloaded piece at a time: between two pieces it is carried on at the speed
        measured so far, never further than the piece being downloaded can reach, so the number moves smoothly."""
        percent = job["percent"]
        if percent >= 100:
            return 100
        ahead = min(job["rate"] * (time.monotonic() - job["t"]), job["span"] * 0.95)
        return min(int(percent + ahead), 99)

    def _on_download_progress(self, worker, percent: int):
        job = self._att_jobs.get(worker)
        if job is not None:
            now = time.monotonic()
            if job["percent"] is not None and now > job["t"] and percent > job["percent"]:
                step, speed = percent - job["percent"], (percent - job["percent"]) / (now - job["t"])
                job["rate"] = speed if job["rate"] == 0 else (job["rate"] + speed) / 2
                job["span"] = max(step, 1)
            job["percent"], job["t"] = percent, now
            self._show_downloads()
            if not self._download_ticker.isActive():
                self._download_ticker.start()

    def _tick_downloads(self):
        if any(job["shown"] and not job["done"] for job in self._att_jobs.values()):
            self._show_downloads()
        else:
            self._download_ticker.stop()

    def _on_download_done(self, worker, text: str):
        if is_shutting_down() or not shiboken6.isValid(self):
            return
        job = self._att_jobs.get(worker)
        if job is not None:
            job["done"] = True
        if any(item["shown"] and not item["done"] for item in self._att_jobs.values()):
            self._att_note = text
            self._show_downloads()
            return
        self._att_note = ""
        self._notify_download(text)
        if not self.isVisible() and self._tray is not None:
            self._tray_say(T("att_done_title"), text)

    def _on_download_finished(self, worker):
        self._att_jobs.pop(worker, None)
        worker.deleteLater()

    def _selected_rows(self) -> list:
        keys = self._inbox.selected_uids
        if not keys:
            return []
        groups = {}
        for key in keys:
            email, uid = self._split_key(key)
            groups.setdefault(email, {})[uid] = key
        out = []
        for email, by_uid in groups.items():
            folder = self._fol(email)
            if folder is None:
                continue
            conn = db.connect(email)
            try:
                for r in db.messages_by_uids(conn, folder, list(by_uid)):
                    d = dict(r)
                    d["email"] = email
                    d["key"] = by_uid.get(r["uid"], r["uid"])
                    out.append(d)
            finally:
                conn.close()
        return out

    def _folder_by_role(self, role: str, email: str = ""):
        conn = db.connect(email) if email else self._db()
        try:
            return db.folder_by_role(conn, role)
        finally:
            conn.close()

    def _delete_selected(self):
        rows = self._selected_rows()
        if not rows:
            return
        plans = []
        for email, group in self._group_rows(rows).items():
            trash = self._folder_by_role("trash", email)
            permanent = trash is None or self._fol(email) == trash
            plans.append((email, [r["uid"] for r in group],
                          "delete" if permanent else "move", "" if permanent else trash))
        if any(p[2] == "delete" for p in plans):
            text = (T("mail_delete_confirm_many", n=len(rows)) if len(rows) > 1 else T("mail_delete_confirm"))
            if not HOTSDialog.ask(self, T("mail_delete"), text):
                return
        self._remove_selected(plans, [r["key"] for r in rows], "deleted")

    def _role_of(self, email: str, folder: str) -> str:
        if folder == INBOX:
            return "inbox"
        conn = db.connect(email)
        try:
            return next((r["role"] for r in db.list_folders(conn) if r["name"] == folder), "")
        finally:
            conn.close()

    def _archive_selected(self):
        rows = self._selected_rows()
        if not rows:
            return
        plans, keys, missing = [], [], False
        for email, group in self._group_rows(rows).items():
            if self._role_of(email, self._fol(email)) in _NO_ARCHIVE:
                continue
            target = self._folder_by_role("archive", email)
            if target is None:
                missing = True
                continue
            plans.append((email, [r["uid"] for r in group], "move", target))
            keys += [r["key"] for r in group]
        if not plans:
            self._notify(T("mail_archive_none" if missing else "mail_archive_na"))
            return
        self._remove_selected(plans, keys, "archived")

    def _set_sender_category(self, category: str):
        rows = self._selected_rows()
        addresses = sorted({(r["address"] or "").strip().lower() for r in rows if "@" in (r["address"] or "")})
        if not addresses:
            return
        chosen = load_sender_categories()
        for address in addresses:
            if category == "auto":
                chosen.pop(address, None)
            else:
                chosen[address] = category
        save_sender_categories(chosen)
        if category != "auto":
            for acc in self._accounts:
                conn = db.connect(acc.email)
                try:
                    for address in addresses:
                        db.set_sender_category(conn, address, category)
                finally:
                    conn.close()
        self._reload_mail()
        text = T("mail_category_auto" if category == "auto" else "mail_category_set", address=addresses[0],
                 category=T("cat_" + category) if category != "auto" else "")
        self._notify(text)

    def _block_selected(self):
        rows = self._selected_rows()
        if not rows:
            return
        addresses = {(r["address"] or "").strip().lower() for r in rows}
        addresses = sorted(a for a in addresses if "@" in a)
        if not addresses:
            return
        save_blocked_senders(load_blocked_senders() + addresses)
        plans, keys = [], []
        for email, group in self._group_rows(rows).items():
            if self._role_of(email, self._fol(email)) == "junk":
                continue
            target = self._folder_by_role("junk", email)
            if target is None:
                continue
            plans.append((email, [r["uid"] for r in group], "move", target))
            keys += [r["key"] for r in group]
        if plans:
            self._remove_selected(plans, keys, "moved")
        self._notify(T("mail_blocked", n=len(addresses), address=addresses[0]))

    def _move_entries(self):
        emails = {self._split_key(k)[0] for k in self._inbox.selected_uids}
        if len(emails) != 1:
            return None
        email = emails.pop()
        current = self._fol(email)
        conn = db.connect(email)
        try:
            return [(r["name"], r["role"], 0, 0) for r in db.list_folders(conn) if r["name"] != current]
        finally:
            conn.close()

    def _move_selected(self, target: str):
        rows = self._selected_rows()
        if not rows:
            return
        plans = [(email, [r["uid"] for r in group], "move", target)
                 for email, group in self._group_rows(rows).items() if self._fol(email) != target]
        if not plans:
            return
        self._remove_selected(plans, [r["key"] for r in rows], "moved")

    def _notify(self, text: str):
        self._inbox.set_status(text)
        if self._inbox.reader_mode or self.stackedWidget.currentWidget() is not self._inbox:
            self._notice_toast.show_text(text)

    def _notify_download(self, text: str, sticky: bool = False):
        self._inbox.set_status(text)
        if self._inbox.reader_mode and self.stackedWidget.currentWidget() is self._inbox:
            self._notice_toast.show_text(text, sticky)
        else:
            self._notice_toast.dismiss()

    def _undo_anchor(self):
        if self.stackedWidget.currentWidget() is self._inbox:
            return self._inbox.undo_anchor_rect()
        button = self._main_widget.wallpaper_button()
        if button.isVisible():
            return QRect(button.mapToGlobal(QPoint(0, 0)), button.size())
        return None

    def _stage_removal(self, batch: list, what: str):
        if self._removal and what != self._removal_what:
            self._commit_removal()
        self._action_error = ""
        for email, folder, uids, _op, _target in batch:
            conn = db.connect(email)
            try:
                db.hide(conn, folder, uids)
            finally:
                conn.close()
        self._removal = (self._removal or []) + batch
        self._removal_what = what
        self._undo_toast.show_text(T(f"mail_undo_{what}", n=sum(len(item[2]) for item in self._removal)))
        self._removal_timer.start()

    def _following(self, keys: list):
        if self._triage and self._inbox.reader_mode:
            return self._inbox.neighbor_unread(keys)
        return self._inbox.neighbor_uid(keys) if load_settings().get("after_remove") == "next" else None

    def _after_removal(self, following, triage: bool):
        self._inbox.clear_selection()
        if self._inbox.reader_mode and following is None:
            if triage or self._inbox.reader_from_list:
                self._inbox.set_reader_mode(False)
            else:
                self._go_home()
        self._reload_mail()
        if following is not None:
            self._inbox.select_uid(following)
        elif triage:
            self._inbox.set_status(T("mail_triage_done"))

    def _remove_selected(self, plans: list, keys: list, what: str):
        triage = self._triage and self._inbox.reader_mode
        following = self._following(keys)
        self._stage_removal([(email, self._fol(email), uids, op, target) for email, uids, op, target in plans], what)
        self._after_removal(following, triage)

    def _start_triage(self):
        self._go_inbox()
        key = self._inbox.first_unread_uid()
        if key is None:
            self._inbox.set_status(T("mail_triage_none"))
            return
        self._inbox.clear_selection()
        self._inbox.select_uid(key)
        self._inbox.set_reader_mode(self._inbox.selected_uid == key)
        self._triage = self._inbox.reader_mode

    def _end_triage(self):
        self._triage = False

    def _next_unread(self):
        key = self._inbox.next_unread_uid()
        if key is None:
            self._notify(T("mail_triage_none"))
        else:
            self._inbox.select_uid(key)

    def _commit_removal(self):
        batch, self._removal = self._removal, None
        self._removal_timer.stop()
        self._undo_toast.dismiss()
        if not batch:
            return
        for email, folder, uids, op, target in batch:
            self._action_queue.append((email, folder, uids, op, target))
            conn = db.connect(email)
            try:
                db.delete_messages(conn, folder, uids)
            finally:
                conn.close()
        self._run_next_action()

    def _undo_removal(self):
        batch, self._removal = self._removal, None
        self._removal_timer.stop()
        self._undo_toast.dismiss()
        if not batch:
            return
        for email, folder, uids, _op, _target in batch:
            conn = db.connect(email)
            try:
                db.unhide(conn, folder, uids)
            finally:
                conn.close()
        self._reload_mail()

    def _toggle_read(self):
        rows = self._selected_rows()
        if not rows:
            return
        self._action_error = ""
        make_read = any(r["unread"] for r in rows)
        for email, group in self._group_rows(rows).items():
            uids = [r["uid"] for r in group]
            folder = self._fol(email)
            conn = db.connect(email)
            try:
                db.set_unread_many(conn, folder, uids, not make_read)
            finally:
                conn.close()
            self._action_queue.append((email, folder, uids, "read" if make_read else "unread", ""))
        self._inbox.set_rows_unread([r["key"] for r in rows], not make_read)
        self._reload_mail(refresh_list=False)
        self._run_next_action()

    def _toggle_flag(self):
        rows = self._selected_rows()
        if not rows:
            return
        self._action_error = ""
        make_flag = any(not r["flagged"] for r in rows)
        for email, group in self._group_rows(rows).items():
            uids = [r["uid"] for r in group]
            folder = self._fol(email)
            conn = db.connect(email)
            try:
                db.set_flagged_many(conn, folder, uids, make_flag)
            finally:
                conn.close()
            self._action_queue.append((email, folder, uids, "flag" if make_flag else "unflag", ""))
        self._inbox.set_rows_flagged([r["key"] for r in rows], make_flag)
        self._run_next_action()

    def _run_next_action(self):
        if self._action_worker is not None:
            return
        while self._action_queue:
            email, folder, uids, op, target = self._action_queue.pop(0)
            acc = accounts.get_account(email)
            password = accounts.get_password(email) if acc else ""
            if not password:
                continue
            worker = ActionWorker(acc, password, folder, uids, op, target, self)
            worker.failed.connect(self._on_action_failed)
            worker.finished.connect(self._on_action_finished)
            register_qthread(worker)
            self._action_worker = worker
            worker.start()
            return

    def _on_action_failed(self, error: str):
        if is_shutting_down() or not shiboken6.isValid(self):
            return
        worker = self._action_worker
        if worker is None:
            return
        if worker.uids:     # only the messages the action touched are read again from the server
            schedule_repair(worker.acc.email, worker.folder, list(worker.uids))
        else:               # "empty the folder": everything was removed locally, start the folder anew
            conn = db.connect(worker.acc.email)
            try:
                db.reset_folder(conn, worker.folder, 0)
            finally:
                conn.close()
        if self._account is None or worker.acc.email.lower() != self._account.email.lower():
            self._queue_bg(worker.acc.email)
        if self._unified or (self._account is not None and worker.acc.email == self._account.email):
            self._action_error = T("mail_action_failed", error=friendly(error, short=True))
            self._notify(self._action_error)
            self._reload_mail()
        self._resync = True

    def _on_action_finished(self):
        worker, self._action_worker = self._action_worker, None
        if worker is not None:
            worker.deleteLater()
            self._remember_extra_folders(worker)
        if self._action_queue:
            self._run_next_action()
        else:
            self._request_sync()

    def _remember_extra_folders(self, worker):
        """After a move or delete the other folders holding the message (Trash, the target, and on Gmail the
        All Mail copy) are brought up to date too, so they do not show stale mail until someone opens them."""
        if worker.op not in ("move", "delete", "empty") or self._account is None:
            return
        if worker.acc.email.lower() != self._account.email.lower():
            return
        extra = [worker.target] if worker.target else []
        if worker.acc.imap_host.lower() in ("imap.gmail.com", "imap.googlemail.com"):
            extra.append(self._folder_by_role("archive", worker.acc.email))
            extra.append(self._folder_by_role("trash", worker.acc.email))
        for name in extra:
            if name and name not in self._extra_folders:
                self._extra_folders.append(name)

    def _request_sync(self):
        if self._sync_worker is not None:
            self._resync = True
        else:
            self._start_sync()

    def _start_sync(self):
        acc = self._account
        if acc is None or self._sync_worker is not None:
            return
        password = accounts.get_password(acc.email)
        if not password:
            return
        self._last_sync = time.time()
        self._inbox.set_syncing(True)       # the ring around the avatar replaces the "syncing…" text
        if self._backfill_text:
            self._inbox.set_status(self._backfill_text)
        elif not self._inbox.has_avatar():  # no avatar to turn around (the option is off): keep the text
            self._inbox.set_status(T("mail_syncing", email=acc.email))
        self._warm_pause()
        folders = list(dict.fromkeys([INBOX, self._folder, *self._extra_folders]))
        self._extra_folders = []
        worker = SyncWorker(acc, password, folders, self)
        worker.prefetched.connect(self._on_prefetched)
        worker.finished_ok.connect(self._on_sync_ok)
        worker.failed.connect(self._on_sync_failed)
        worker.finished.connect(self._on_sync_finished)
        register_qthread(worker)
        self._sync_worker = worker
        worker.start()

    def _sync_is_stale(self, worker=None) -> bool:
        w = worker or self._sync_worker
        return self._account is None or w is None or w.acc.email != self._account.email

    def _restart_idle(self, changed: str = ""):
        """One IDLE watcher per account; `changed` is an account whose login details were just saved."""
        if is_shutting_down() or not shiboken6.isValid(self):
            return
        wanted = {acc.email.lower(): acc for acc in self._accounts}
        for key in list(self._idle):
            watcher = self._idle[key]
            if key not in wanted or watcher.acc != wanted[key] or key == changed.lower():
                del self._idle[key]
                watcher.stop()
        for key, acc in wanted.items():
            if key in self._idle:
                continue
            password = accounts.get_password(acc.email)
            if not password:
                continue
            watcher = IdleWatcher(acc, password, self)
            watcher.changed.connect(self._on_idle_change)
            register_qthread(watcher)
            self._idle[key] = watcher
            watcher.start()

    def _stop_idle(self):
        for watcher in list(self._idle.values()):
            watcher.stop()

    def _on_idle_change(self, email: str):
        # The server says something changed in this inbox: sync it now.
        if is_shutting_down() or not shiboken6.isValid(self):
            return
        if self._account is not None and email.lower() == self._account.email.lower():
            self._request_sync()
            return
        if email.lower() not in (e.lower() for e in self._bg_queue):
            self._bg_queue.append(email)
        if self._bg_worker is None:
            self._start_next_bg()

    def _on_app_state(self, state):
        # Back in the app after a while away: check for mail now instead of waiting for the timer.
        if (state == Qt.ApplicationState.ApplicationActive and self._account is not None
                and not self._action_queue and time.time() - self._last_sync > 30):
            self._on_sync_timer()

    def _on_sync_timer(self):
        self._last_sync = time.time()
        active = self._account.email.lower() if self._account else ""
        self._bg_queue = [a.email for a in self._accounts if a.email.lower() != active]
        self._set_sync_interval()
        self._request_sync()
        if self._bg_worker is None:
            self._start_next_bg()

    def _set_sync_interval(self):
        """IDLE tells about new mail in the inbox at once, so when it works for every account (and the inbox is
        what is on screen) the timer is only a safety net and can be slower, which is gentler for the servers."""
        watching = bool(self._idle) and len(self._idle) == len(self._accounts) and all(
            w.active for w in self._idle.values())
        inbox_shown = (self._role == "inbox") if self._unified else (self._folder == INBOX)
        self._sync_timer.setInterval((5 if watching and inbox_shown else 2) * 60 * 1000)

    def _start_next_bg(self):
        while self._bg_queue and self._bg_worker is None:
            acc = accounts.get_account(self._bg_queue.pop(0))
            password = accounts.get_password(acc.email) if acc else ""
            if not password:
                continue
            folders = [INBOX]
            extra = self._fol(acc.email) if self._unified else None
            if extra and extra != INBOX:
                folders.append(extra)
            self._warm_pause()
            worker = SyncWorker(acc, password, folders, self)
            worker.bg = True
            worker.finished_ok.connect(self._on_sync_ok)
            worker.failed.connect(self._on_sync_failed)
            worker.finished.connect(self._on_sync_finished)
            register_qthread(worker)
            self._bg_worker = worker
            worker.start()

    def _finished_worker(self):
        """The synchronisation worker that emitted the signal being handled."""
        sender = self.sender()
        return sender if isinstance(sender, SyncWorker) else (self._sync_worker or self._bg_worker)

    def _on_sync_ok(self, result):
        if is_shutting_down() or not shiboken6.isValid(self):
            return
        worker = self._finished_worker()
        if not getattr(worker, "bg", False):
            self._inbox.set_syncing(False)
        self._sync_retried = False
        more = (result or {}).get("more") or {}   # folders whose older mail is still being downloaded
        indexing = (result or {}).get("indexing") or {}   # folders whose text is still being downloaded for the search
        if worker is not None:
            self._note_sync_result(worker.acc)
            try:
                self._notify_new(worker.acc, result)
            except Exception:
                log.get("app").exception("New-mail notification failed")
            if getattr(worker, "bg", False):
                if more or indexing:   # keep filling this account's history in the background, without hurrying
                    QTimer.singleShot(400, lambda e=worker.acc.email: self._queue_bg(e))
                if self._unified:
                    self._reload_mail()
                else:
                    self._refresh_home()
                return
        if self._sync_is_stale(worker):
            self._resync = True
            return
        if more:
            done, total = more.get(self._folder) or more.get(INBOX) or next(iter(more.values()))
            self._backfill_text = T("mail_backfill", n=done, total=total)
            QTimer.singleShot(400, self._request_sync)
        elif indexing:
            done, total = indexing.get(self._folder) or indexing.get(INBOX) or next(iter(indexing.values()))
            self._backfill_text = T("mail_indexing", n=done, total=total)
            QTimer.singleShot(400, self._request_sync)
        else:
            self._backfill_text = ""
        if self._want_page is not None and (not self._page_missing(self._want_page) or self._folder not in more):
            # a folder that is fully downloaded but has fewer messages than the server reports: take what exists
            self._page, self._want_page = min(self._want_page, self._stored_last_page()), None
        self._reload_mail()
        if self._action_error:
            self._inbox.set_status(self._action_error)
            return
        if self._notice_once:
            self._inbox.set_status(self._notice_once)
            self._notice_once = ""
            return
        if self._backfill_text:
            self._inbox.set_status(self._backfill_text)
            return
        stamp = QLocale(current_lang()).toString(QTime.currentTime(), QLocale.ShortFormat)
        self._inbox.set_status(
            T("mail_synced", email=self._account.email, unread=self._unread_total, time=stamp))

    def _on_prefetched(self):
        if self._in_sizemove:
            QTimer.singleShot(500, self._on_prefetched)
            return
        if not (is_shutting_down() or not shiboken6.isValid(self) or self._sync_is_stale()):
            self._reload_mail()
        if not (is_shutting_down() or not shiboken6.isValid(self)):
            self._refresh_popup_code()

    def _note_sync_result(self, acc, error: str = ""):
        key = acc.email.lower()
        if error:
            self._sync_errors[key] = (self._sync_errors.get(key, (0, ""))[0] + 1, error)
        else:
            self._sync_errors.pop(key, None)
            self._sync_told.discard(key)
        self._sync_shown = {k: e for k, (n, e) in self._sync_errors.items()
                            if (n >= 2 or "invalid_grant" in e) and any(a.email.lower() == k for a in self._accounts)}
        self._inbox.set_account_errors({k: friendly(e) for k, e in self._sync_shown.items()})
        self._rail.set_tile_alert("accounts", bool(self._sync_shown))

    def _retry_sync(self):
        if not (is_shutting_down() or not shiboken6.isValid(self) or self._account is None):
            self._on_sync_timer()

    def _on_sync_failed(self, error: str):
        worker = self._finished_worker()
        if not (is_shutting_down() or not shiboken6.isValid(self)) and not getattr(worker, "bg", False):
            self._inbox.set_syncing(False)
        if not (is_shutting_down() or not shiboken6.isValid(self)) and not self._sync_retried and "invalid_grant" not in error:
            self._sync_retried = True
            QTimer.singleShot(10000, self._retry_sync)
        if worker is not None and not (is_shutting_down() or not shiboken6.isValid(self)):
            self._note_sync_result(worker.acc, error)
        if (is_shutting_down() or not shiboken6.isValid(self) or self._sync_is_stale(worker)
                or getattr(worker, "bg", False)):
            return
        self._want_page = None
        self._inbox.set_status(T("mail_sync_failed", email=self._account.email, error=friendly(error, short=True)))

    def _on_sync_finished(self):
        worker = self._finished_worker()
        if worker is not None and worker is self._bg_worker:
            self._bg_worker = None
        elif worker is not None and worker is self._sync_worker:
            self._sync_worker = None
        if worker is not None:
            worker.deleteLater()
            if not getattr(worker, "bg", False) and not is_shutting_down() and shiboken6.isValid(self):
                self._inbox.set_syncing(False)      # safety net; a queued re-sync switches it on again
        if self._resync and self._sync_worker is None:
            self._resync = False
            QTimer.singleShot(0, self._start_sync)
        if self._bg_queue and self._bg_worker is None:
            QTimer.singleShot(0, self._start_next_bg)
        if worker is not None and getattr(worker, "backlog", False) and not is_shutting_down():
            # the text of more mail is still waiting to be downloaded: carry on soon, not at the next timer tick
            QTimer.singleShot(15000, lambda e=worker.acc.email: self._prefetch_followup(e))
        self._warm_kick()

    def _prefetch_followup(self, email: str):
        if is_shutting_down() or not shiboken6.isValid(self):
            return
        if self._account is not None and self._account.email.lower() == email.lower():
            self._request_sync()
        else:
            if email.lower() not in (e.lower() for e in self._bg_queue):
                self._bg_queue.append(email)
            if self._bg_worker is None:
                self._start_next_bg()

    # --- background download of the folders nobody has opened yet (Trash, Spam, Archive...) ---------------------
    # One low-priority worker at a time, only while nothing else is going on; it steps aside the moment a normal
    # synchronisation or action needs the connection and carries on afterwards. First the headers of every such
    # folder (that gives the counts), then the message text for the search.

    def _warm_kick(self, delay: int = 3000):
        if (not is_shutting_down() and shiboken6.isValid(self) and self._warm_worker is None
                and not self._warm_timer.isActive()):
            self._warm_timer.start(delay)

    def _warm_pause(self):
        if self._warm_worker is not None:
            self._warm_worker.requestInterruption()

    def _warm_pending(self) -> bool:
        now = time.time()
        return any(self._warm.get(a.email.lower(), {"due": 0.0})["due"] <= now for a in self._accounts)

    def _warm_folders(self, acc) -> list:
        """Folders of this account that the background pass takes care of: not the inbox and not the one on screen
        (normal synchronisation keeps those up to date)."""
        skip = {INBOX}
        if self._unified:
            skip.add(self._fol(acc.email))
        elif self._account is not None and acc.email.lower() == self._account.email.lower():
            skip.add(self._folder)
        by_role = {}
        conn = db.connect(acc.email)
        try:
            for f in db.list_folders(conn):
                if f["role"] in _WARM_ROLES and f["name"] not in skip:
                    by_role.setdefault(f["role"], f["name"])
        finally:
            conn.close()
        return [by_role[r] for r in _WARM_ROLES if r in by_role]

    def _warm_step(self):
        if is_shutting_down() or not shiboken6.isValid(self) or self._warm_worker is not None:
            return
        if (self._sync_worker is not None or self._bg_worker is not None or self._resync or self._bg_queue or self._action_queue
                or self._action_worker is not None or self._removal or self._in_sizemove):
            self._warm_timer.start(_WARM_RECHECK_MS)
            return
        now = time.time()
        for acc in self._accounts:
            state = self._warm.setdefault(acc.email.lower(), {"phase": 0, "due": 0.0})
            if state["due"] > now:
                continue
            password = accounts.get_password(acc.email)
            folders = self._warm_folders(acc) if password else []
            if not folders:
                state["due"] = now + _WARM_EVERY
                continue
            worker = WarmWorker(acc, password, folders, state["phase"] == 1, self)
            worker.finished_ok.connect(self._on_warm_ok)
            worker.failed.connect(self._on_warm_failed)
            worker.finished.connect(self._on_warm_finished)
            register_qthread(worker)
            self._warm_worker = worker
            worker.start()
            return

    def _on_warm_ok(self, result):
        worker = self._warm_worker
        if worker is None or is_shutting_down() or not shiboken6.isValid(self):
            return
        state = self._warm.setdefault(worker.acc.email.lower(), {"phase": 0, "due": 0.0})
        result = result or {}
        if not result.get("stopped"):       # a pass that stepped aside is not finished: it is simply run again
            if state["phase"] == 0:
                if not result.get("more"):
                    state["phase"] = 1
            elif not result.get("more") and not result.get("indexing"):
                state["phase"], state["due"] = 0, time.time() + _WARM_EVERY
        if not self._in_sizemove:
            self._reload_mail(refresh_list=False)       # the counts next to the folder names are up to date now

    def _on_warm_failed(self, _error: str):
        worker = self._warm_worker
        if worker is not None:
            state = self._warm.setdefault(worker.acc.email.lower(), {"phase": 0, "due": 0.0})
            state["due"] = time.time() + 120        # the reason is in the log; try again later, not in a loop

    def _on_warm_finished(self):
        worker, self._warm_worker = self._warm_worker, None
        if worker is not None:
            worker.deleteLater()
        if not is_shutting_down() and shiboken6.isValid(self) and self._warm_pending():
            self._warm_kick(1500)

    def _update_badge(self, force: bool = False):
        self._update_tray_tip()
        if self.isVisible():
            self._badge.set_count(int(self.winId()), self._badge_count, force)

    def _setup_ticker(self):
        self._watchdog = StallWatchdog(self)
        QApplication.instance().aboutToQuit.connect(self._watchdog.stop)
        self._ticker = QTimer(self)
        self._ticker.setInterval(15 * 1000)
        self._ticker.timeout.connect(self._on_tick)
        self._ticker.start()
        self._apply_focus(force=True)
        QTimer.singleShot(2000, self._wake_snoozed)

    def _on_tick(self):
        if self._in_sizemove:       # the window is being dragged or resized: nothing here is urgent
            return
        self._apply_focus()
        self._wake_snoozed()

    def _toggle_focus(self):
        settings = load_settings()
        if focus_now(settings):
            updates = {"focus_mode": False}
            end = focus_hours_end(settings)
            if end is not None:
                # the schedule would switch focus straight back on: skip it until this window ends
                updates["focus_skip_until"] = end.timestamp()
            self._save_settings_merged(**updates)
        elif focus_hours_end(settings) is not None:
            # switched off during focus hours: bring the schedule back, it ends focus when the window does
            self._save_settings_merged(focus_mode=False, focus_skip_until=0)
        else:
            self._save_settings_merged(focus_mode=True)
        self._apply_focus(force=True)

    def _apply_focus(self, force: bool = False):
        settings = load_settings()
        on = focus_now(settings)
        auto = on and not setting_flag(settings, "focus_mode", False)
        if on == self._focus_on and auto == self._focus_auto and not force:
            return
        changed = on != self._focus_on
        self._focus_on, self._focus_auto = on, auto
        self._main_widget.set_focus(on, auto)
        if changed or force:
            self._reload_mail()
        self._update_tray_tip()

    def _snooze_selected(self, until_ts):
        rows = self._selected_rows()
        if not rows:
            return
        keys = [r["key"] for r in rows]
        triage = self._triage and self._inbox.reader_mode
        following = self._following(keys)
        for email, group in self._group_rows(rows).items():
            conn = db.connect(email)
            try:
                db.snooze(conn, self._fol(email), [r["uid"] for r in group], int(until_ts))
            finally:
                conn.close()
        self._after_removal(following, triage)
        when = QLocale(current_lang()).toString(QDateTime.fromSecsSinceEpoch(int(until_ts)), QLocale.ShortFormat)
        self._notify(T("mail_snoozed", time=when))

    def _wake_snoozed(self):
        now = int(time.time())
        woke = False
        for acc in self._accounts:
            fresh = []
            conn = db.connect(acc.email)
            try:
                by_folder = {}
                for folder, uid in db.due_snoozed(conn, now):
                    by_folder.setdefault(folder, []).append(uid)
                for folder, uids in by_folder.items():
                    rows = db.messages_by_uids(conn, folder, uids)
                    alive = [r["uid"] for r in rows]
                    db.unsnooze(conn, folder, uids)
                    if alive:
                        db.set_unread_many(conn, folder, alive, True)
                        self._action_queue.append((acc.email, folder, alive, "unread", ""))
                        if folder == INBOX:
                            fresh += [dict(r) for r in rows]
                    woke = True
            finally:
                conn.close()
            if fresh:
                self._notify_new(acc, {"inbox_new": fresh})
        if woke:
            self._reload_mail()
            self._run_next_action()

    def _on_inbox_zero(self):
        settings = load_settings()
        if setting_flag(settings, "sound_new", True) and not quiet_now(settings):
            sounds.play("soft")

    def _setup_shortcuts(self):
        mail_pages = (self._main_widget, self._inbox)
        bindings = (
            ("Ctrl+N", lambda: self._compose("new"), mail_pages),
            ("Ctrl+R", lambda: self._compose("reply"), (self._inbox,)),
            ("Ctrl+Shift+R", lambda: self._compose("reply_all"), (self._inbox,)),
            ("Ctrl+Shift+F", lambda: self._compose("forward"), (self._inbox,)),
            ("F5", self._request_sync, mail_pages),
            ("Ctrl+F", self._search_from_home, mail_pages),
            ("E", lambda: self._on_inbox_action("archive"), (self._inbox,)),
            ("#", lambda: self._on_inbox_action("delete"), (self._inbox,)),
            ("Delete", lambda: self._on_inbox_action("delete"), (self._inbox,)),
            ("S", lambda: self._on_inbox_action("flag"), (self._inbox,)),
            ("U", lambda: self._on_inbox_action("mark_read"), (self._inbox,)),
            ("Z", self._inbox.open_snooze_menu, (self._inbox,)),
            ("J", lambda: self._inbox.step_selection(1), (self._inbox,)),
            ("K", lambda: self._inbox.step_selection(-1), (self._inbox,)),
            ("X", self._inbox.toggle_current, (self._inbox,)),
            ("N", self._next_unread, (self._inbox,)),
            ("T", self._start_triage, (self._inbox,)),
        )
        self._shortcuts = []
        for keys, fn, pages in bindings:
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.activated.connect(
                lambda f=fn, p=pages: f() if self.stackedWidget.currentWidget() in p else None)
            self._shortcuts.append(shortcut)

        # Back, like in a browser: Alt+Left, the keyboard's Back key and the mouse's Back button
        for key in (QKeySequence("Alt+Left"), QKeySequence(Qt.Key_Back)):
            shortcut = QShortcut(key, self)
            shortcut.activated.connect(self._go_back)
            self._shortcuts.append(shortcut)
        self._page_history = []     # pages visited before the current one
        self._page_now = self.stackedWidget.currentWidget()
        self.stackedWidget.currentChanged.connect(self._track_page)
        QApplication.instance().installEventFilter(self)    # the mouse button also works above the mail view

    def _track_page(self, _index):
        now = self.stackedWidget.currentWidget()
        if self._page_now is not None and self._page_now is not now:
            self._page_history.append(self._page_now)
            del self._page_history[:-20]
        self._page_now = now

    def _go_back(self):
        page = self.stackedWidget.currentWidget()
        if page is self._compose_page:      # an open message is never closed by accident
            return
        if page is self._inbox and self._inbox.go_back():
            return
        while self._page_history:
            prev = self._page_history.pop()
            if prev is not page and prev is not self._compose_page:
                self._page_now = prev       # going back is not a new step in the history
                self.switchTo(prev)
                self._sync_rail()
                return

    def eventFilter(self, obj, event):
        if (event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease)
                and event.button() == Qt.BackButton and self.isActiveWindow()):
            if event.type() == QEvent.MouseButtonRelease:
                self._go_back()
            return True
        return super().eventFilter(obj, event)

    _TRAY_DOTS = {"focus": "#2ecc71", "mail": "#ff4d4d"}   # green: focus mode on, red: unread mail

    def _setup_tray(self):
        self._tray = None
        self._tray_dot = None
        self._tray_icons = {}
        self._quitting = False
        self._tray_hint_shown = False
        self._tray_hint_popup = None
        self._notify_email = ""
        self._popup = None
        self._popup_target = ("", 0)
        self._popup_code = ""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(self.windowIcon(), self)
        tray.setToolTip("HOTS Mail")
        tray.activated.connect(self._on_tray_activated)
        tray.messageClicked.connect(self._on_tray_message_clicked)
        tray.show()
        self._tray = tray
        self._tip_timer = QTimer(self)
        self._tip_timer.setInterval(60 * 1000)
        self._tip_timer.timeout.connect(self._update_tray_tip)
        self._tip_timer.start()
        self._update_tray_tip()

    def _update_tray_tip(self):
        tray = getattr(self, "_tray", None)
        if tray is None:
            return
        tip = "HOTS Mail"
        if self._badge_count:
            tip += " – " + T("badge_unread", n=self._badge_count)
        if quiet_now(load_settings()):
            tip += " – " + T("tray_tip_quiet")
        tray.setToolTip(tip)
        dot = "focus" if self._focus_on else ("mail" if self._badge_count else None)
        if dot != self._tray_dot:
            self._tray_dot = dot
            if dot not in self._tray_icons:
                self._tray_icons[dot] = icon_with_dot(self.windowIcon(), self._TRAY_DOTS.get(dot, ""))
            tray.setIcon(self._tray_icons[dot])

    def _show_tray_menu(self):
        old = getattr(self, "_tray_popup", None)
        if old is not None:
            try:
                old.dismiss()
            except RuntimeError:   # already deleted
                pass
        quiet = setting_flag(load_settings(), "quiet_mode", False)
        items = [
            (FIF.MAIL, DARK["accent"], T("tray_open"), self._restore_and_activate),
            (FIF.QUIET_HOURS, DARK["accent"], T("tray_quiet") + ("  ✓" if quiet else ""), self._toggle_quiet_from_tray),
            None,
            (FIF.CLOSE, "#ff5a5f", T("tray_quit"), self._quit_app),
        ]
        self._tray_popup = TrayMenu(items)
        self._tray_popup.popup_at_cursor()

    def _set_quiet(self, on: bool):
        self._save_settings_merged(quiet_mode=on)
        self._update_tray_tip()
        page = getattr(self, "_options_page", None)
        if page is not None:
            page.sync_notify_switches()   # the Options page is built once, so its switch must follow

    def _toggle_quiet_from_tray(self):
        self._set_quiet(not setting_flag(load_settings(), "quiet_mode", False))

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self._restore_and_activate()
        elif reason == QSystemTrayIcon.ActivationReason.Context:
            self._show_tray_menu()

    def _on_tray_message_clicked(self):
        if self._locked:
            self._ask_unlock()
            return
        self._restore_and_activate()
        if self._notify_email:
            self._switch_account(self._notify_email)
            self._go_inbox()

    def _quit_app(self):
        self._quitting = True
        if not self.close():
            self._quitting = False
            return
        # A hidden window (running in the tray) does not reliably end the event loop when it is closed,
        # so quit explicitly instead of waiting for "last window closed".
        if self._tray is not None:
            self._tray.hide()
        QApplication.quit()

    def _game_has_screen(self) -> bool:
        """A game or another full-screen program is in front: no sound and no pop-up (the mail still arrives)."""
        if not fullscreen_app_active():
            return False
        return not (self.isActiveWindow() and (self.isFullScreen() or self.isFullscreenMode()))   # our own full-screen mode is not a game

    def _notify_new(self, acc, result):
        rows = (result or {}).get("inbox_new") or []
        if self._focus_on:
            rows = [r for r in rows if r["category"] == "people"]
        settings = load_settings()
        if not rows or accounts.get_account(acc.email) is None or quiet_now(settings) or self._game_has_screen():
            return
        if setting_flag(settings, "sound_new", True):
            sounds.play("new", settings.get("sound_choice", ""))
        if not setting_flag(settings, "notify", True):
            return
        in_view = ((self._role == "inbox") if self._unified else
                   (self._account is not None and self._account.email.lower() == acc.email.lower()
                    and self._folder == INBOX))
        if (self.isVisible() and self.isActiveWindow() and in_view
                and self.stackedWidget.currentWidget() in (self._inbox, self._main_widget)):
            return
        newest = rows[-1]
        try:
            age_h = (time.time() - int(newest["date_ts"])) / 3600
            log.get("app").info("New-mail notification: %s, %d mail(s), newest uid %s, category %s, %.1f h old",
                                log.mask(acc.email), len(rows), newest["uid"], newest["category"], age_h)
        except Exception:
            pass
        self._notify_email = acc.email
        self._popup_target = (acc.email, int(newest["uid"]))
        code = "" if self._locked else self._mail_code(acc.email, int(newest["uid"]), newest["subject"])
        self._popup_code = code
        copied = self._auto_copy_code(code)
        if self._popup is None:
            self._popup = NotificationPopup(self.windowIcon())
            self._popup.open_requested.connect(self._popup_open)
            self._popup.reply_requested.connect(self._popup_reply)
            self._popup.flag_requested.connect(self._popup_flag)
            self._popup.delete_requested.connect(self._popup_delete)
            self._popup.code_requested.connect(self._popup_copy_code)
            self._popup.quiet_requested.connect(lambda: self._set_quiet(True))
            QApplication.instance().aboutToQuit.connect(self._popup.close)
        account = acc.name or acc.email
        count = T("notify_count", n=len(rows)) if len(rows) > 1 else ""
        if not self._locked and setting_flag(settings, "notify_preview", True):
            self._popup.show_mail(avatar_for(newest["sender"], newest["address"], _POPUP_AVATAR, row_auth(newest)),
                                  newest["sender"] or newest["address"], newest["subject"] or T("reader_no_subject"),
                                  f"{account} · {count}" if count else account, code=code, copied=copied,
                                  footer_account=acc.email)
        else:
            self._popup.show_mail(avatar_for(account, acc.email, _POPUP_AVATAR), acc.email,
                                  count or T("notify_count", n=1), "", with_actions=False)

    def _popup_open(self):
        if self._locked:
            self._ask_unlock()
            return
        email, uid = self._popup_target
        self._restore_and_activate()
        self._open_from_home(email, uid)

    def _popup_reply(self):
        self._popup_open()
        QTimer.singleShot(0, lambda: self._compose("reply"))

    def _popup_flag(self):
        email, uid = self._popup_target
        conn = db.connect(email)
        try:
            db.set_flagged_many(conn, INBOX, [uid], True)
        finally:
            conn.close()
        self._action_error = ""
        self._action_queue.append((email, INBOX, [uid], "flag", ""))
        self._reload_mail()
        self._run_next_action()

    def _mail_code(self, email: str, uid: int, subject: str) -> str:
        conn = db.connect(email)
        try:
            body = db.body(conn, INBOX, uid)
        finally:
            conn.close()
        text = db.plain_text(body["html"], body["text"]) if body is not None else ""
        return codes.find_code(subject, text)

    def _auto_copy_code(self, code: str) -> bool:
        if not code or not setting_flag(load_settings(), "auto_copy_code", False):
            return False
        QApplication.clipboard().setText(code)
        return True

    def _popup_copy_code(self):
        if self._popup_code:
            QApplication.clipboard().setText(self._popup_code)

    def _refresh_popup_code(self):
        popup = self._popup
        if self._locked or popup is None or not popup.isVisible() or popup.has_code():
            return
        code = self._mail_code(*self._popup_target, "")
        if code:
            self._popup_code = code
            popup.set_code(code, self._auto_copy_code(code))

    def _popup_delete(self):
        self._delete_from_home(*self._popup_target)

    def _on_account_saved(self, acc):
        self._accounts = accounts.load_accounts()
        self._activate(acc.email)
        self._restart_idle(acc.email)
        google_contacts.start(force=True)

    def _on_account_removed(self, email: str):
        set_account_photo(email, b"")
        sender_icons.forget(email)
        google_contacts.forget_account(email)
        sender_icons.import_manual_photos()
        self._accounts = accounts.load_accounts()
        self._action_queue = [item for item in self._action_queue if item[0].lower() != email.lower()]
        if self._unified or (self._account is not None and self._account.email.lower() == email.lower()):
            self._activate(self._accounts[0].email if self._accounts else "")
        else:
            self._inbox.set_accounts([a.email for a in self._accounts], self._account.email if self._account else "")
        self._restart_idle()

    def _build_pages(self):
        from .dialogs import SupportPage, AboutPage, OptionsPage, AccountPage, ComposePage
        from .contacts_page import ContactsPage

        self._compose_page = ComposePage(self)
        self._compose_page.sent.connect(self._on_message_sent)
        self._compose_page.send_failed.connect(self._on_send_failed)
        self._compose_page.draft_saved.connect(self._on_draft_saved)
        self._compose_page.closed.connect(self._on_compose_closed)
        self.stackedWidget.addWidget(self._compose_page)

        self._contacts_page = ContactsPage(self)
        self._contacts_page.compose_to.connect(self._compose_to)
        self._contacts_page.show_messages.connect(self._show_contact_messages)
        self._contacts_page.delete_messages.connect(self._delete_contact_messages)
        self.stackedWidget.addWidget(self._contacts_page)

        self._account_page = AccountPage(self)
        self._account_page.saved.connect(self._on_account_saved)
        self._account_page.removed.connect(self._on_account_removed)
        self._account_page.closed.connect(self._close_account)
        self.stackedWidget.addWidget(self._account_page)

        self._support_page = SupportPage(self)
        self.stackedWidget.addWidget(self._support_page)

        self._about_page = AboutPage(self)
        self.stackedWidget.addWidget(self._about_page)

        self._options_page = OptionsPage(
            self,
            on_account_add=self._nav(self._open_account, "options"),
            on_account_edit=self._edit_account,
            on_account_clear=self._clear_account_data,
            on_account_free=self._free_account_space,
            on_account_remove=self._remove_account,
            on_about=self._nav(self._about, "about"),
            on_support=self._nav(self._support, "support"),
            on_language=self._change_language,
            on_appearance=lambda values: self._save_settings_merged(**values),
            on_live_glow=self._apply_live_glow,
            on_live_transparency=self._apply_live_transparency,
            on_restart=self._restart_app,
            get_password_hash=self._get_password_hash,
            set_password_hash=self._set_password_hash,
        )
        self.stackedWidget.addWidget(self._options_page)

        self.stackedWidget.currentChanged.connect(self._on_stack_changed)
        self._main_widget.backdrop_dark.connect(lambda _dark: self._sync_caption_tone())
        self._sync_caption_tone()

    def switchTo(self, page):
        top = 0 if page is getattr(self, "_main_widget", None) else TITLE_BAR_HEIGHT
        self.widgetLayout.setContentsMargins(0, top, 0, 0)
        super().switchTo(page)

    def _on_stack_changed(self, _index):
        top = 0 if self.stackedWidget.currentWidget() is self._main_widget else TITLE_BAR_HEIGHT
        self.widgetLayout.setContentsMargins(0, top, 0, 0)
        self._sync_rail()
        self._sync_caption_tone()

    def _sync_caption_tone(self):
        on_home = self.stackedWidget.currentWidget() is self._main_widget
        self.titleBar.set_backdrop_dark(self._main_widget.is_backdrop_dark() if on_home else None)

    def _open_account(self, email: str = ""):
        previous = self.stackedWidget.currentWidget()
        if previous is not self._account_page:
            self._account_return = previous
        self._account_page.load(email)
        self.switchTo(self._account_page)

    def _close_account(self):
        self.switchTo(self._account_return)
        self._sync_rail()

    def _edit_account(self, email: str):
        self._nav(lambda: self._open_account(email), "options")()

    def _remove_account(self, email: str):
        accounts.remove_account(email)
        self._on_account_removed(email)

    def _free_account_space(self, email: str):
        if self._space_worker is not None:
            return
        worker = FreeSpaceWorker(email, self)
        worker.finished.connect(self._on_space_freed)
        register_qthread(worker)
        self._space_worker = worker
        worker.start()

    def _on_space_freed(self):
        worker, self._space_worker = self._space_worker, None
        if worker is not None:
            worker.deleteLater()
        if is_shutting_down() or not shiboken6.isValid(self):
            return
        self._options_page.refresh_accounts()
        self._reload_mail()

    def _clear_account_data(self, email: str):
        key = email.lower()
        self._action_queue = [item for item in self._action_queue if item[0].lower() != key]
        conn = db.connect(email)
        try:
            db.clear(conn)
        finally:
            conn.close()
        if self._unified or (self._account is not None and self._account.email.lower() == key):
            self._inbox.clear_selection()
            self._reload_mail()
            self._request_sync()

    def _support(self):
        self.switchTo(self._support_page)

    def _about(self):
        self.switchTo(self._about_page)

    def _open_options(self):
        self.switchTo(self._options_page)

    def _change_language(self, code: str):
        if code and code != current_lang():
            set_lang(code)
            self._save_settings_merged(language=code)
            HOTSDialog.info(self, T("lang_title"), T("lang_restart_msg"))

    def _restart_app(self):
        app = QApplication.instance()
        self._quitting = True
        prev_quit_on_last = app.quitOnLastWindowClosed() if app is not None else True
        if app is not None:
            app.setQuitOnLastWindowClosed(False)

        if not self.close():
            if app is not None:
                app.setQuitOnLastWindowClosed(prev_quit_on_last)
            return

        os.environ.pop("_MEIPASS2", None)

        try:
            main_mod = sys.modules.get("__main__")
            release_fn = getattr(main_mod, "release_single_instance_lock", None)
            if callable(release_fn):
                release_fn()
        except Exception:
            pass

        python = sys.executable
        args = sys.argv[1:]
        is_frozen = getattr(sys, "frozen", False) or "__compiled__" in globals()
        if is_frozen:
            python = sys.argv[0]
        try:
            if is_frozen:
                ok = QProcess.startDetached(python, args)
            else:
                launcher_mod = sys.modules.get("__main__")
                launcher_file = getattr(launcher_mod, "__file__", None)
                pkg = (__package__ or "").split(".")[0]
                if launcher_file and callable(getattr(launcher_mod, "release_single_instance_lock", None)):
                    ok = QProcess.startDetached(python, [os.path.abspath(launcher_file)] + args)
                elif pkg:
                    ok = QProcess.startDetached(python, ["-m", pkg] + args)
                else:
                    ok = QProcess.startDetached(python, sys.argv)
        except Exception as e:
            print(f"_restart_app: QProcess.startDetached raised: {e!r}", flush=True)
            ok = False
        if not ok:
            if app is not None:
                app.setQuitOnLastWindowClosed(prev_quit_on_last)
            HOTSDialog.error(self, T("app_title"), T("app_restart_fail_msg"))
            return
        QApplication.quit()

    def _get_password_hash(self) -> str:
        from .__main__ import _reg_get_password
        return _reg_get_password()

    def _set_password_hash(self, hash_value: str) -> bool:
        from .__main__ import _reg_set_password
        return bool(_reg_set_password(hash_value))

    def _apply_live_glow(self, value: int):
        set_live_glow(value)
        self.refresh_live_appearance()

    def _apply_live_transparency(self, value: int):
        set_live_transparency(value)
        self.refresh_live_appearance()

    def _remember_geometry(self, **extra):
        geo = self.geometry()
        if self.isFullScreen() or self.isMaximized() or self.isMinimized() or self.isFullscreenMode():
            normal = self.normalGeometry()
            if normal.isValid() and not normal.isNull():
                geo = normal
        if geo.width() >= self.MIN_WINDOW_SIZE[0] and geo.height() >= self.MIN_WINDOW_SIZE[1]:
            extra["geometry"] = f"{geo.width()}x{geo.height()}+{geo.x()}+{geo.y()}"
        self._save_settings_merged(**extra)

    def _save_settings_merged(self, **updates):
        fresh = load_settings()
        fresh.update(updates)
        self._settings = fresh
        save_settings(fresh)

    def _show_tray_hint(self):
        self._tray_say(T("tray_hint_title"), T("tray_hint"))

    def _tray_say(self, title: str, text: str):
        """Uses the same window as the new-mail notification, so it is exactly as wide as that one."""
        if self._tray_hint_popup is None:
            self._tray_hint_popup = NotificationPopup(self.windowIcon())
            self._tray_hint_popup.open_requested.connect(self._restore_and_activate)
            self._tray_hint_popup.quiet_requested.connect(lambda: self._set_quiet(True))
            QApplication.instance().aboutToQuit.connect(self._tray_hint_popup.close)
        self._tray_hint_popup.show_mail(self.windowIcon().pixmap(_POPUP_AVATAR, _POPUP_AVATAR), title,
                                        text, "", with_actions=False, wrap_subject=True)

    def _on_close_event(self, event):
        # Windows is shutting down / logging off: refusing to close (tray, confirmation) would cancel it
        try:
            saving = QGuiApplication.instance().isSavingSession()
        except Exception:
            saving = False
        if (not self._quitting and not saving and self._tray is not None
                and setting_flag(load_settings(), "close_to_tray", False)):
            event.ignore()
            self._remember_geometry()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self._show_tray_hint()
            return
        if not saving and any(worker.isRunning() for worker in self._att_jobs):
            self.activateWindow()
            if not HOTSDialog.ask(self, T("att_quit_title"), T("att_quit_confirm")):
                self._quitting = False
                event.ignore()
                return
        if not saving and self._compose_page.has_unsent():
            self._restore_and_activate()
            self.switchTo(self._compose_page)
            self._sync_rail()
            if not HOTSDialog.ask(self, T("compose_quit_title"), T("compose_quit_msg")):
                self._quitting = False
                event.ignore()
                return
        self._commit_removal()
        self._compose_page.flush_pending_send()
        for _ in range(5):
            QApplication.processEvents()

        self._remember_geometry(language=current_lang())
        event.accept()
