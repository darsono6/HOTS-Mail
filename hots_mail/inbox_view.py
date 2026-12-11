import math
import random
import time
from datetime import date, datetime, timedelta
from functools import lru_cache

from PySide6.QtCore import (
    Qt, QObject, QEvent, QPropertyAnimation, QVariantAnimation, QEasingCurve, QSize, Signal, QLocale, QDateTime, QDate,
    QAbstractListModel, QModelIndex, QItemSelection, QItemSelectionModel, QRect, QRectF, QTimer, QPoint, QTime,
)
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QIcon, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame, QLineEdit, QGraphicsOpacityEffect, QSizePolicy,
    QListView, QAbstractItemView, QStyledItemDelegate, QStyle, QSplitter, QToolTip, QPushButton,
)

from .constants import DARK, UNIFIED_ACCOUNT, all_accounts_tint, load_settings, save_settings
from .i18n import T
from .icons import FIF
from .ui_parts import IconWidget, list_card_colors
from . import db, sender_icons
from .cat import HintCat
from .contact_photo import ACCOUNT_AVATAR, account_avatar
from .home_page import _FILTERS, Elided, _background_paths, _cover, account_color, avatar_for, row_auth
from .i18n import current_lang
from .reader_view import ReaderView
from .folders import display_name, sort_key
from .widgets_qt import (
    HOTSButton, HOTSContextMenu, SmoothWheel, TransparentToolButton, attach_fluent_tip, colored_svg_icon,
    attach_line_edit_context_menu, fade_line_style,
)


def _counts_label(unread: int, total: int) -> str:
    """"  (unread / all)" next to a folder name, the same everywhere; nothing for an empty folder."""
    total = max(total, unread)
    return f"  ({unread} / {total})" if total else ""


def _snooze_options() -> list:
    now = datetime.now()
    at = lambda day, hour: (now + timedelta(days=day)).replace(hour=hour, minute=0, second=0, microsecond=0)
    options = [("snooze_hour", now + timedelta(hours=1))]
    if now.hour < 17:
        options.append(("snooze_evening", at(0, 18)))
    options.append(("snooze_tomorrow", at(1, 8)))
    monday = at(7 - now.weekday(), 8)
    if monday != at(1, 8):
        options.append(("snooze_week", monday))
    return [(key, int(moment.timestamp())) for key, moment in options]


class _ZeroPanel(QWidget):
    """Empty-list area; for inbox zero it shows a random calm background picture."""

    def __init__(self):
        super().__init__()
        self._paths = _background_paths()
        self._src = QPixmap()
        self._scaled = QPixmap()
        self._on = False

    @property
    def scenic(self) -> bool:
        return self._on and not self._src.isNull()

    def set_scenic(self, on: bool):
        if on == self._on:
            return
        self._on = on
        if on and self._paths:
            self._src = QPixmap(random.choice(self._paths))
            self._scaled = QPixmap()
        self.update()

    def fade_in(self):
        effect = QGraphicsOpacityEffect(self)
        effect.setOpacity(0.0)
        self.setGraphicsEffect(effect)
        self._fade = QPropertyAnimation(effect, b"opacity", self)
        self._fade.setDuration(900)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)
        self._fade.finished.connect(lambda: self.setGraphicsEffect(None))
        self._fade.start()

    def paintEvent(self, _event):
        if not self.scenic:
            return
        if self._scaled.isNull() or self._scaled.size() != self.size():
            self._scaled = _cover(self._src, self.width(), self.height())
        p = QPainter(self)
        clip = QPainterPath()
        clip.addRoundedRect(self.rect(), 10, 10)
        p.setClipPath(clip)
        p.drawPixmap(0, 0, self._scaled)
        p.fillRect(self.rect(), QColor(0, 0, 0, 90))


class _ClickableLabel(QLabel):
    clicked = Signal()

    def mousePressEvent(self, event):
        self.clicked.emit()


class _SyncRing(QWidget):
    """A soft ring around `anchor` (the account avatar) that gently pulses while the mailbox is synchronised.
    It fades in when a synchronisation starts and fades out when it ends, so it never appears or vanishes abruptly."""

    MARGIN = 3              # how far the ring reaches beyond the anchor
    PULSE_SECONDS = 2.0     # one slow breath
    FADE_IN = 0.45          # seconds
    FADE_OUT = 0.9
    ALPHA_LOW, ALPHA_HIGH = 60, 205

    def __init__(self, host: QWidget, anchor: QWidget, color: str):
        super().__init__(host)
        self._anchor = anchor
        self._color = QColor(color)
        self._active = False
        self._level = 0.0           # 0 = invisible, 1 = fully shown; moves smoothly towards the wanted state
        self._origin = 0.0          # when the current pulse series began (so it always starts from the dim phase)
        self._last = 0.0
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        anchor.installEventFilter(self)
        self.hide()

    def set_active(self, on: bool):
        if on and not self._active and self._level <= 0:
            self._origin = time.monotonic()
        self._active = on
        self._follow()

    def eventFilter(self, obj, event):
        if obj is self._anchor and event.type() in (QEvent.Type.Move, QEvent.Type.Resize,
                                                     QEvent.Type.Show, QEvent.Type.Hide):
            self._follow()
        return False

    def _follow(self):
        if self._anchor.isHidden():
            self._level = 0.0
        if (self._active or self._level > 0) and not self._anchor.isHidden():
            m = self.MARGIN
            self.setGeometry(self._anchor.geometry().adjusted(-m, -m, m, m))
            self.show()
            self.raise_()
            if not self._timer.isActive():
                self._last = time.monotonic()
                self._timer.start()
        else:
            self._timer.stop()
            self.hide()

    def _tick(self):
        now = time.monotonic()
        dt, self._last = now - self._last, now
        if self._active:
            self._level = min(1.0, self._level + dt / self.FADE_IN)
        else:
            self._level = max(0.0, self._level - dt / self.FADE_OUT)
        if not self._active and self._level <= 0:
            self._follow()          # fully faded out: stop and hide
        else:
            self.update()

    def paintEvent(self, _event):
        if self._level <= 0:
            return
        shown = self._level * self._level * (3 - 2 * self._level)           # eased fade
        phase = (time.monotonic() - self._origin) / self.PULSE_SECONDS
        pulse = (1 - math.cos(phase * 2 * math.pi)) / 2                      # 0..1, starts dim
        strength = shown * (self.ALPHA_LOW + (self.ALPHA_HIGH - self.ALPHA_LOW) * pulse) / 255
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(2.5, 2.5, -2.5, -2.5)
        halo = QColor(self._color)
        halo.setAlphaF(strength * 0.22)
        p.setPen(QPen(halo, 4.5))
        p.drawEllipse(rect)
        line = QColor(self._color)
        line.setAlphaF(strength)
        p.setPen(QPen(line, 1.8))
        p.drawEllipse(rect)


_READER_COLUMN = 1000
_CLOCK_DELAY_MS = 10_000      # the pill shows the time this long after the last button was hovered
_CLOCK_OPACITY = 0.75         # the time is an ambient detail, a little dimmer than a hint
_CLOCK_FADE_MS = 700


# the pill in the toolbars of the new message and of a mail file: the same width in both, wide enough for the longest
# text ("Enregistrer le brouillon") even with the cat sitting at one end
TOOLBAR_HINT_WIDTH = 260


class _HoverHint(QFrame):
    def __init__(self):
        super().__init__()
        self.setMinimumWidth(150)
        self.setMaximumWidth(300)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setStyleSheet(
            f"QFrame {{ background: {DARK['border_faint']}; border: 1px solid {DARK['border_soft']};"
            " border-radius: 8px; }"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 10, 0)

        self._text = QLabel()
        self._text.setAlignment(Qt.AlignCenter)
        self._text.setStyleSheet(f"color: {DARK['accent']}; background: transparent; border: none;")
        self._font = QFont(self._text.font())
        self._font.setWeight(QFont.Weight.DemiBold)
        lay.addWidget(self._text, 1)

        self._opacity = QGraphicsOpacityEffect(self._text)
        self._opacity.setOpacity(0.0)
        self._text.setGraphicsEffect(self._opacity)
        self._anim = QPropertyAnimation(self._opacity, b"opacity", self)
        self._anim.setDuration(160)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

        self._lay = lay
        self._room = 10.0           # margin on the cat's end of the pill; glides to make room for the cat
        self._cat_side = 1          # 1 = the cat sits on the left end of the pill, -1 = on the right end
        self._margin_anim = QVariantAnimation(self)
        self._margin_anim.setEasingCurve(QEasingCurve.InOutCubic)
        self._margin_anim.valueChanged.connect(self._set_room)
        self._shown = ""
        self._clock_on = False
        self._clock_timer = QTimer(self)
        self._clock_timer.setSingleShot(True)
        self._clock_timer.timeout.connect(self._show_clock)
        self._cat = HintCat(self)   # a visitor after a few minutes of inactivity; see cat.py
        self._cat.presence.connect(self._on_cat)

    def cat_event(self, kind: str, n: int = 1):
        """Tells the cat what just happened in the app (see HintCat.notify)."""
        self._cat.notify(kind, n)

    def _on_cat(self, present: bool):
        """The cat sits at one end of the pill (usually the left, sometimes the right): the text glides
        away from it while it is there."""
        self._margin_anim.stop()
        if present:
            side = self._cat.side()
            if side != self._cat_side:          # it picked the other end this time
                self._cat_side = side
                self._room = 10.0
                self._apply_margins()
            end = float(self._cat.inset())
        else:
            end = 10.0
        self._margin_anim.setDuration(800 if present else 600)
        self._margin_anim.setStartValue(self._room)
        self._margin_anim.setEndValue(end)
        self._margin_anim.start()

    def _set_room(self, value):
        self._room = float(value)
        self._apply_margins()

    def _apply_margins(self):
        room = round(self._room)
        left, right = (room, 10) if self._cat_side > 0 else (10, room)
        self._lay.setContentsMargins(left, 0, right, 0)
        if self._shown:
            self._fit(self._shown)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._clock_on and not self._shown and not self._clock_timer.isActive():
            self._clock_timer.start(_CLOCK_DELAY_MS)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._cat.setGeometry(self.rect())

    def _fade_to(self, target: float, ms: int = 160):
        self._anim.stop()
        self._anim.setDuration(ms)
        self._anim.setStartValue(self._opacity.opacity())
        self._anim.setEndValue(target)
        self._anim.start()

    def show_hint(self, _icon, text: str):
        self._cat.poke()
        self._clock_on = False
        self._clock_timer.stop()
        self._shown = text
        self._fit(text)
        self._fade_to(1.0)

    def _fit(self, text: str):
        margins = self._lay.contentsMargins()
        room = max(40, self.width() - margins.left() - margins.right() - 2)
        font = QFont(self._font)
        for size in ((17, 16, 15, 14, 13, 12, 11, 10) if self._clock_on else (10, 9.5, 9, 8.5, 8)):
            font.setPointSizeF(size)
            if QFontMetrics(font).horizontalAdvance(text) <= room:
                break
        self._text.setFont(font)
        self._text.setText(QFontMetrics(font).elidedText(text, Qt.ElideRight, room))

    def clear_hint(self):
        if self._clock_on:
            return
        self._shown = ""
        self._fade_to(0.0)
        if not self._clock_timer.isActive():
            self._clock_timer.start(_CLOCK_DELAY_MS)

    def _show_clock(self):
        """Some seconds after a button was left the pill shows the time; hovering a button replaces it."""
        if not self.isVisible():
            self._clock_on = False
            self._shown = ""
            self._anim.stop()
            self._opacity.setOpacity(0.0)
            return
        now = QTime.currentTime()
        self._clock_timer.start((60 - now.second()) * 1000 - now.msec() + 50)    # next full minute
        text = QLocale(current_lang()).toString(now, QLocale.ShortFormat)
        if self._clock_on:   # the minute changed: the digits just change, without any flicker
            self._shown = text
            self._fit(text)
        else:
            self._clock_on = True
            self._reveal_clock(text)

    def _reveal_clock(self, text: str):
        self._shown = text
        self._fit(text)
        self._fade_to(_CLOCK_OPACITY, _CLOCK_FADE_MS)


class _HoverFilter(QObject):
    def __init__(self, btn, hint: _HoverHint, icon, text: str):
        super().__init__(btn)
        self._hint, self._icon, self._text = hint, icon, text
        btn.installEventFilter(self)

    def eventFilter(self, obj, event):
        if obj.isEnabled():
            if event.type() == QEvent.Type.Enter:
                self._hint.show_hint(self._icon, self._text)
            elif event.type() == QEvent.Type.Leave:
                self._hint.clear_hint()
        return False


@lru_cache(maxsize=4096)
def _format_date(ts: int) -> str:
    if not ts:
        return ""
    loc = QLocale(current_lang())
    dt = QDateTime.fromSecsSinceEpoch(ts)
    today = QDate.currentDate()
    if dt.date() == today:
        return loc.toString(dt.time(), QLocale.ShortFormat)
    return loc.toString(dt.date(), "d MMM" if dt.date().year() == today.year() else "d MMM yyyy")


def _qcolor(value: str) -> QColor:
    if value.startswith("rgba("):
        r, g, b, a = (float(x) for x in value[5:-1].split(","))
        return QColor(int(r), int(g), int(b), round(a * 255))
    return QColor(value)


_UID_ROLE = Qt.UserRole
_ROW_ROLE = Qt.UserRole + 1


def _group_label(ts: int) -> str:
    days = (date.today() - datetime.fromtimestamp(ts).date()).days
    if days <= 0:
        return T("group_today")
    if days == 1:
        return T("group_yesterday")
    return T("group_week") if days < 7 else T("group_older")


def _mark_groups(rows: list):
    last = None
    for r in rows:
        label = _group_label(r["date_ts"])
        r["_head"] = label if label != last else ""
        last = label


class _MessageModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self._rows):
            return None
        if role == _UID_ROLE:
            return self._rows[index.row()]["uid"]
        if role == _ROW_ROLE:
            return self._rows[index.row()]
        return None

    def uid_at(self, row: int):
        return self._rows[row]["uid"] if 0 <= row < len(self._rows) else None

    def row_of(self, uid: int) -> int:
        return next((i for i, r in enumerate(self._rows) if r["uid"] == uid), -1)

    def set_rows(self, rows: list) -> bool:
        """Returns True when the whole list was replaced (scroll position and selection are gone)."""
        old = self._rows
        heads = {r["uid"]: r.get("_head") for r in old}   # rows may be shared with the caller: _mark_groups edits them
        _mark_groups(rows)
        old_ids = [r["uid"] for r in old]
        new_ids = [r["uid"] for r in rows]
        if not old:
            if rows:
                self.beginResetModel()
                self._rows = rows
                self.endResetModel()
                return True
            return False
        if old_ids != new_ids and not self._patch(old_ids, new_ids, rows):
            self.beginResetModel()
            self._rows = rows
            self.endResetModel()
            return True
        self._emit_changed(self._rows, rows, heads)
        self._rows = rows
        return False

    def _emit_changed(self, before: list, after: list, heads: dict):
        for i, (a, b) in enumerate(zip(before, after)):
            if a != b or heads.get(b["uid"]) != b.get("_head"):
                self.dataChanged.emit(self.index(i), self.index(i))

    def _patch(self, old_ids: list, new_ids: list, rows: list) -> bool:
        """Removes / inserts only the rows that differ (keeps scroll position and selection); False when the
        order changed in a way that cannot be expressed like that."""
        def is_subsequence(small, big):
            it = iter(big)
            return all(u in it for u in small)

        if len(new_ids) <= len(old_ids) and is_subsequence(new_ids, old_ids):
            keep = set(new_ids)
            runs = self._runs([i for i, u in enumerate(old_ids) if u not in keep])
            for first, last in reversed(runs):
                self.beginRemoveRows(QModelIndex(), first, last)
                del self._rows[first:last + 1]
                self.endRemoveRows()
            return True
        if len(new_ids) >= len(old_ids) and is_subsequence(old_ids, new_ids):
            known = set(old_ids)
            runs = self._runs([i for i, u in enumerate(new_ids) if u not in known])
            for first, last in runs:
                self.beginInsertRows(QModelIndex(), first, last)
                self._rows[first:first] = rows[first:last + 1]
                self.endInsertRows()
            return True
        return False

    @staticmethod
    def _runs(indexes: list) -> list:
        runs = []
        for i in indexes:
            if runs and runs[-1][1] == i - 1:
                runs[-1][1] = i
            else:
                runs.append([i, i])
        return runs

    def refresh_uid(self, uid: int):
        row = self.row_of(uid)
        if row >= 0:
            self.dataChanged.emit(self.index(row), self.index(row))


class _RowDelegate(QStyledItemDelegate):
    HEIGHT = 80
    HEAD = 30
    AVATAR = 40
    BTN = 26                                   # hover quick-action buttons (Spark style)
    ACTIONS = (("snooze", FIF.HISTORY), ("delete", FIF.DELETE))

    def __init__(self, parent=None):
        super().__init__(parent)
        self._avatars: dict = {}
        self._account_pix: dict = {}
        self._accent = _qcolor(DARK["accent"])
        self._hover, self._selected, self._selected_edge = list_card_colors()
        self._fg = _qcolor(DARK["fg"])
        self._fg2 = _qcolor(DARK["fg2"])
        self._muted = _qcolor(DARK["muted_fg"])
        self._pill = QColor(0, 0, 0, 70)
        self._hot_fill = _qcolor(DARK["accent"])
        self._hot_fill.setAlpha(55)
        self.hot_row = -1
        self.hot_btn = ""
        self._glyphs: dict = {}
        self._font_base = None
        self._font_set = None

    def _fonts(self, base: QFont):
        if self._font_set is None or base != self._font_base:
            small = QFont(base)
            small.setPointSizeF(9)
            head = QFont(small)
            head.setBold(True)
            normal = QFont(base)
            normal.setPointSizeF(10)
            strong = QFont(normal)
            strong.setBold(True)
            subject = QFont(base)
            subject.setPointSizeF(9.5)
            self._font_base, self._font_set = QFont(base), (small, head, normal, strong, subject)
        return self._font_set

    def card_rect(self, rect, row):
        if row.get("_head"):
            rect = rect.adjusted(0, self.HEAD, 0, 0)
        return rect.adjusted(8, 2, -8, -2)

    def actions_width(self) -> int:
        return len(self.ACTIONS) * self.BTN + 6

    def buttons(self, card) -> list:
        x = card.right() - 12 - len(self.ACTIONS) * self.BTN
        return [(name, QRect(x + i * self.BTN, card.top() + 5, self.BTN, self.BTN))
                for i, (name, _icon) in enumerate(self.ACTIONS)]

    def _glyph(self, name: str, icon, hot: bool):
        key = (name, hot)
        pix = self._glyphs.get(key)
        if pix is None:
            color = self._accent if hot else self._fg2
            pix = self._glyphs[key] = colored_svg_icon(icon, color, sizes=(16,)).pixmap(QSize(16, 16))
        return pix

    def avatar(self, row):
        auth = row_auth(row)
        key = (row["sender"], row["address"], auth)
        pix = self._avatars.get(key)
        if pix is None:
            pix = self._avatars[key] = avatar_for(row["sender"], row["address"], self.AVATAR, auth)
        return pix

    def account_pix(self, email: str):
        if email not in self._account_pix:
            self._account_pix[email] = account_avatar(email, ACCOUNT_AVATAR)
        return self._account_pix[email]

    def reset_avatars(self):
        self._avatars.clear()
        self._account_pix.clear()
        self._glyphs.clear()

    def sizeHint(self, option, index):
        row = index.data(_ROW_ROLE)
        return QSize(0, self.HEIGHT + (self.HEAD if row is not None and row.get("_head") else 0))

    def _line_text(self, painter, font, color, rect, text):
        painter.setFont(font)
        painter.setPen(color)
        painter.drawText(rect, Qt.AlignVCenter | Qt.AlignLeft,
                         painter.fontMetrics().elidedText(text or "", Qt.ElideRight, rect.width()))

    def paint(self, painter, option, index):
        row = index.data(_ROW_ROLE)
        if row is None:
            return
        r = option.rect
        unread = bool(row["unread"])
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        small, head, normal_font, strong_font, subject = self._fonts(option.font)

        if row.get("_head"):
            painter.setFont(head)
            painter.setPen(self._accent)
            painter.drawText(QRect(r.left() + 20, r.top(), r.width() - 40, self.HEAD),
                             Qt.AlignVCenter | Qt.AlignLeft, row["_head"])
            r = r.adjusted(0, self.HEAD, 0, 0)

        card = r.adjusted(8, 2, -8, -2)
        painter.setPen(Qt.NoPen)
        if option.state & QStyle.State_Selected:
            painter.setBrush(self._selected)
            painter.setPen(QPen(self._selected_edge, 1))
            painter.drawRoundedRect(card.adjusted(0, 0, -1, -1), 10, 10)
        elif option.state & QStyle.State_MouseOver:
            painter.setBrush(self._hover)
            painter.drawRoundedRect(card, 10, 10)
        if unread:
            painter.setPen(Qt.NoPen)
            painter.setBrush(self._accent)
            painter.drawEllipse(card.left() + 6, card.center().y() - 3, 7, 7)

        painter.drawPixmap(card.left() + 20, card.top() + (card.height() - self.AVATAR) // 2, self.avatar(row))

        normal = strong_font if unread else normal_font

        left = card.left() + 20 + self.AVATAR + 14
        right = card.right() - 12
        date_text = _format_date(row["date_ts"])
        painter.setFont(small)
        date_w = painter.fontMetrics().horizontalAdvance(date_text) + 2
        line_h = 20
        y = card.top() + 6

        if option.state & QStyle.State_MouseOver:
            # Spark-style quick actions take the place of the date while the mouse is over the row
            date_w = self.actions_width()
            buttons = self.buttons(card)
            first, last = buttons[0][1], buttons[-1][1]
            painter.setPen(Qt.NoPen)
            painter.setBrush(self._pill)
            painter.drawRoundedRect(QRect(first.left() - 3, first.top(), last.right() - first.left() + 7, self.BTN), 8, 8)
            for (name, rect), (_n, icon) in zip(buttons, self.ACTIONS):
                hot = index.row() == self.hot_row and name == self.hot_btn
                if hot:
                    painter.setBrush(self._hot_fill)
                    painter.drawRoundedRect(rect, 8, 8)
                painter.drawPixmap(rect.left() + (self.BTN - 16) // 2, rect.top() + (self.BTN - 16) // 2,
                                   self._glyph(name, icon, hot))
        else:
            painter.setPen(self._accent if unread else self._muted)
            painter.drawText(QRect(right - date_w, y, date_w, line_h), Qt.AlignVCenter | Qt.AlignRight, date_text)
        self._line_text(painter, normal, self._fg, QRect(left, y, right - left - date_w - 10, line_h),
                        row["sender"] or row["address"] or T("reader_no_sender"))
        star_w = 22 if row.get("flagged") else 0
        if star_w:
            painter.drawPixmap(right - 16, y + line_h + 2, self._glyph("flag", FIF.STAR_FILLED, True))
        self._line_text(painter, subject, self._fg if unread else self._fg2,
                        QRect(left, y + line_h, right - left - star_w, line_h), row["subject"] or T("reader_no_subject"))
        preview = row["preview"] if "preview" in row.keys() else ""
        tag_w = 0
        email = row["email"] if "email" in row.keys() else ""
        if email:
            mine = self.account_pix(email)
            if mine is not None:
                tag_w = ACCOUNT_AVATAR + 10
                painter.drawPixmap(right - ACCOUNT_AVATAR, y + 2 * line_h + (line_h - ACCOUNT_AVATAR) // 2, mine)
            else:
                tag = email.partition("@")[0][:14]
                painter.setFont(small)
                text_w = painter.fontMetrics().horizontalAdvance(tag)
                tag_w = text_w + 10
                painter.setPen(QColor(account_color(email)))
                painter.drawText(QRect(right - text_w, y + 2 * line_h, text_w, line_h),
                                 Qt.AlignVCenter | Qt.AlignRight, tag)
        self._line_text(painter, small, self._muted, QRect(left, y + 2 * line_h, right - left - tag_w, line_h), preview)
        painter.restore()


class _QuickActionFilter(QObject):
    """Hover buttons on message rows: hit-testing, cursor, tooltip and clicks (the click never selects the row)."""

    def __init__(self, view):
        super().__init__(view._list.viewport())
        self._v = view
        self._pressed = ""

    def _hit(self, pos):
        v = self._v
        index = v._list.indexAt(pos)
        row = index.data(_ROW_ROLE) if index.isValid() else None
        if row is None:
            return index, ""
        card = v._delegate.card_rect(v._list.visualRect(index), row)
        for name, rect in v._delegate.buttons(card):
            if rect.contains(pos):
                return index, name
        return index, ""

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Type.MouseMove:
            index, name = self._hit(event.position().toPoint())
            self._v._set_hot(index.row() if name else -1, name, event.globalPosition().toPoint())
        elif kind == QEvent.Type.Leave:
            self._v._set_hot(-1, "", None)
        elif kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick) and event.button() == Qt.LeftButton:
            index, name = self._hit(event.position().toPoint())
            if name:
                self._pressed = name
                return True
        elif kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick) and event.button() == Qt.RightButton:
            return True   # a right click must neither select nor open the message
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.RightButton:
            self._v._row_menu(event.position().toPoint(), event.globalPosition().toPoint())
            return True
        elif kind == QEvent.Type.ContextMenu and event.reason() == event.Reason.Mouse:
            return True
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.LeftButton and self._pressed:
            pressed, self._pressed = self._pressed, ""
            index, name = self._hit(event.position().toPoint())
            if name == pressed:
                self._v._quick_action(index, name, event.globalPosition().toPoint())
            return True
        return False


class _DeleteKeyFilter(QObject):
    def __init__(self, view):
        super().__init__(view)
        self._view = view

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key_Delete:
            self._view.action.emit("delete")
            return True
        return False


class InboxView(QWidget):
    BADGE = 26   # account avatar in the status bar
    action = Signal(str)
    search_changed = Signal(str)
    _rows_search = None     # the search the rows on the list were loaded for (None: not known)
    message_selected = Signal(object)  # list key (can exceed 32 bits in the shared inbox)
    folder_chosen = Signal(str)
    move_chosen = Signal(str)
    attachment_requested = Signal(int)
    attachment_hovered = Signal(int, object)
    attachment_left = Signal()
    unsubscribe_mail = Signal(str, str, str)
    mailto_requested = Signal(str)
    account_chosen = Signal(str)
    account_edit_chosen = Signal(str)
    snooze_chosen = Signal(object)  # unix time the messages should come back
    category_chosen = Signal(str)   # people / newsletters / notifications, or auto
    reader_closed = Signal()
    reader_mode_changed = Signal()
    inbox_zero = Signal()
    page_step = Signal(int)   # -1 = newer page, +1 = older page
    page_edge = Signal(int)   # -1 = first (newest) page, +1 = last (oldest) page
    view_filter_changed = Signal()   # category / unread only / flagged only changed: the list is read again with it

    _ROLE_ICONS = {"inbox": FIF.MAIL, "sent": FIF.SHARE, "drafts": FIF.EDIT, "trash": FIF.DELETE, "junk": FIF.ALERT}

    _LEFT = (
        ("back", FIF.BACK, "mail_back"),
        ("filter", FIF.FILTER, "mail_filter"),
        ("prev", FIF.UP, "mail_prev"),
        ("next", FIF.DOWN, "mail_next"),
        ("new", FIF.EDIT, "mail_new"),
        ("refresh", FIF.SYNC, "mail_refresh"),
        ("flag", FIF.STAR, "mail_flag"),
        ("archive", FIF.ARCHIVE, "mail_archive"),
    )
    _RIGHT = (
        ("reply", FIF.RETURN, "mail_reply"),
        ("reply_all", FIF.REPLY_ALL, "mail_reply_all"),
        ("forward", FIF.SHARE, "mail_forward"),
        ("move", FIF.FOLDER, "mail_move"),
        ("delete", FIF.DELETE, "mail_delete"),
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self._total = 0   # messages in the current folder on the server
        self._flag_on = False
        self._forced = None   # while a hover button acts, the message it belongs to replaces the selection
        self.setObjectName("inboxWidget")
        self.setStyleSheet("#inboxWidget { background: transparent; border: none; }")

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(0)

        gold_line = QFrame()
        gold_line.setFixedHeight(2)
        gold_line.setStyleSheet(fade_line_style())
        root.addWidget(gold_line)
        root.addWidget(self._build_toolbar())
        root.addSpacing(12)

        self._splitter = QSplitter(Qt.Horizontal)
        self._splitter.setChildrenCollapsible(False)
        self._splitter.setHandleWidth(1)
        self._splitter.setStyleSheet(f"QSplitter::handle {{ background: {DARK['border_faint']}; }}")

        left = self._left = QWidget()
        left.setMinimumWidth(340)
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 0, 0)

        self._folder_title = Elided()
        self._folder_title.setStyleSheet(
            f"color: {DARK['fg']}; font-size: 11pt; font-weight: 600; background: transparent; padding: 4px 10px;")
        left_lay.addWidget(self._folder_title)

        self._others = []
        self._others_for = ""
        self._shown = 0
        self._others_btn = QPushButton()
        self._others_btn.setCursor(Qt.PointingHandCursor)
        self._others_btn.setFocusPolicy(Qt.NoFocus)
        self._others_btn.setFlat(True)
        self._others_btn.setStyleSheet(
            f"QPushButton {{ color: {DARK['accent']}; font-size: 9pt; border: none; background: transparent; "
            "text-align: left; padding: 0 10px 4px 10px; }"
            "QPushButton:hover { text-decoration: underline; }")
        self._others_btn.clicked.connect(self._open_others)
        self._others_btn.hide()
        left_lay.addWidget(self._others_btn)

        self._model = _MessageModel(self)
        self._list = QListView()
        self._list.setModel(self._model)
        self._delegate = _RowDelegate(self._list)
        self._list.setItemDelegate(self._delegate)
        sender_icons.hub.changed.connect(self._on_icons_changed)
        self._list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self._list.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._list.setUniformItemSizes(False)
        self._list.setMouseTracking(True)
        self._list.setFrameShape(QFrame.NoFrame)
        self._list.setFocusPolicy(Qt.ClickFocus)
        self._list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._list.setResizeMode(QListView.Adjust)
        SmoothWheel(self._list, step_px=27)
        self._delete_filter = _DeleteKeyFilter(self)
        self._list.installEventFilter(self._delete_filter)
        self._quick_filter = _QuickActionFilter(self)
        self._list.viewport().installEventFilter(self._quick_filter)
        self._list.setStyleSheet("QListView { background: transparent; border: none; outline: none; }")
        self._list.selectionModel().selectionChanged.connect(self._on_selection_changed)
        self._list.doubleClicked.connect(self._on_double_click)
        self._fade_anim = None
        self._selection_timer = QTimer(self)
        self._selection_timer.setSingleShot(True)
        self._selection_timer.setInterval(40)
        self._selection_timer.timeout.connect(self._flush_selection)
        left_lay.addWidget(self._list, 1)

        self._pager = QWidget()
        pager_lay = QHBoxLayout(self._pager)
        pager_lay.setContentsMargins(0, 2, 0, 6)
        pager_lay.setSpacing(12)
        pager_lay.addStretch(1)
        self._first_btn = self._pager_button("mail_page_first", self.page_edge, -1, double=True)
        self._prev_btn = self._pager_button("mail_page_newer", self.page_step, -1)
        self._range = QLabel("")
        self._range.setStyleSheet(f"color: {DARK['fg2']}; font-size: 10pt; background: transparent;")
        self._next_btn = self._pager_button("mail_page_older", self.page_step, 1, mirror=True)
        self._last_btn = self._pager_button("mail_page_last", self.page_edge, 1, mirror=True, double=True)
        for widget in (self._first_btn, self._prev_btn, self._range, self._next_btn, self._last_btn):
            pager_lay.addWidget(widget)
        pager_lay.addStretch(1)
        self._pager.setVisible(False)
        left_lay.addWidget(self._pager)

        self._empty = _ZeroPanel()
        empty_lay = QVBoxLayout(self._empty)
        empty_lay.setAlignment(Qt.AlignCenter)
        empty_lay.setSpacing(14)
        self._zero_mark = QLabel("✓")
        self._zero_mark.setAlignment(Qt.AlignCenter)
        self._zero_mark.setStyleSheet(f"color: {DARK['accent']}; font-size: 40pt; background: transparent;")
        empty_lay.addWidget(self._zero_mark)
        self._body = QLabel()
        self._body.setAlignment(Qt.AlignCenter)
        self._body.setStyleSheet(f"color: {DARK['fg2']}; font-size: 12pt; background: transparent;")
        empty_lay.addWidget(self._body)
        self._sub = QLabel()
        self._sub.setAlignment(Qt.AlignCenter)
        empty_lay.addWidget(self._sub)
        self._add_btn = HOTSButton(FIF.ADD, "#ffffff", T("mail_add_account"), accent=True)
        self._add_btn.fit_to_content(min_width=140)
        self._add_btn.clicked.connect(lambda: self.action.emit("add_account"))
        empty_lay.addWidget(self._add_btn, 0, Qt.AlignHCenter)
        left_lay.addWidget(self._empty, 1)

        self._reader = ReaderView()
        self._reader.set_menu_extras(self._reader_menu_items)
        self._reader.setMinimumWidth(340)
        self._reader.attachment_requested.connect(self.attachment_requested)
        self._reader.attachment_hovered.connect(self.attachment_hovered)
        self._reader.attachment_left.connect(self.attachment_left)
        self._reader.unsubscribe_mail.connect(self.unsubscribe_mail)
        self._reader.mailto_requested.connect(self.mailto_requested)
        self._reader.pdf_saved.connect(self.set_status)
        self._reader.edit_requested.connect(lambda: self.action.emit("edit_draft"))
        self._splitter.addWidget(left)
        self._splitter.addWidget(self._reader)
        self._splitter.setStretchFactor(0, 4)
        self._splitter.setStretchFactor(1, 5)
        settings = load_settings()
        ratio = settings.get("inbox_split")
        if not isinstance(ratio, (int, float)) or not 0.2 <= ratio <= 0.8:
            ratio = 0.44
        self._split_ratio = float(ratio)    # only for the first layout when no width was saved yet
        width = settings.get("inbox_split_px")
        self._split_left = int(width) if isinstance(width, int) and 200 <= width <= 3000 else None
        self._splitter.setSizes([int(ratio * 1000), int((1 - ratio) * 1000)])
        self._splitter.installEventFilter(self)
        self._split_timer = QTimer(self)
        self._split_timer.setSingleShot(True)
        self._split_timer.setInterval(400)
        self._split_timer.timeout.connect(self._save_split)
        self._splitter.splitterMoved.connect(self._on_split_moved)
        root.addWidget(self._splitter, 1)

        self._rows: list = []
        self._reader_mode = False
        self._reader_from_list = False
        self._has_account = False
        self._category = "all"
        self._unread_only = False
        self._flagged_only = False
        self._view_key = None
        self._folders: list = []
        self._accounts: list = []
        self._account_errors: dict = {}
        self._active_account = ""
        self._current_folder = ""
        self._current_role = ""
        self._move_source = None

        self._status_wrap = QWidget()
        wrap_lay = QVBoxLayout(self._status_wrap)
        wrap_lay.setContentsMargins(0, 12, 0, 0)
        wrap_lay.addWidget(self._build_status_bar())
        root.addWidget(self._status_wrap)
        self.set_account("")

    def _tool_button(self, hint: _HoverHint, name: str, icon, label_key: str) -> HOTSButton:
        btn = HOTSButton(icon, DARK["accent"], "", icon_size=22, radius=10, h_margins=(12, 12))
        btn.setFixedSize(46, 46)
        btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        btn.clicked.connect(lambda _c=False, n=name, b=btn: self._on_tool(n, b))
        _HoverFilter(btn, hint, icon, T(label_key))
        return btn

    def _build_toolbar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("toolbar")
        bar.setFixedHeight(68)
        bar.setStyleSheet(
            f"#toolbar {{ background-color: {DARK['toolbar_bg']}; "
            f"border-left: 1px solid {DARK['border_faint']}; "
            f"border-right: 1px solid {DARK['border_faint']}; "
            f"border-bottom: 1px solid {DARK['border_faint']}; "
            "border-bottom-left-radius: 6px; border-bottom-right-radius: 6px; }"
        )
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 10, 16, 10)
        lay.setSpacing(8)

        hint = self._hint = _HoverHint()
        self.action.connect(self._cat_on_action)
        self.snooze_chosen.connect(lambda _ts: hint.cat_event("snoozed"))
        self.move_chosen.connect(lambda _folder: hint.cat_event("moved"))
        self.inbox_zero.connect(lambda: hint.cat_event("inbox_zero"))
        self.message_selected.connect(lambda _key: hint.cat_event("selected"))
        self._tools = {}
        for spec in self._LEFT:
            self._tools[spec[0]] = self._tool_button(hint, *spec)
            lay.addWidget(self._tools[spec[0]])
        for name in ("back", "prev", "next"):
            self._tools[name].setVisible(False)
        lay.addStretch(1)
        lay.addWidget(hint, 100)
        lay.addStretch(1)
        for spec in self._RIGHT:
            self._tools[spec[0]] = self._tool_button(hint, *spec)
            lay.addWidget(self._tools[spec[0]])
        return bar

    def _build_status_bar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("statusBar")
        bar.setFixedHeight(54)
        bar.setStyleSheet(
            f"#statusBar {{ background-color: {DARK['statusbar_bg']}; "
            f"border: 1px solid {DARK['border_faint']}; border-radius: 6px; }}"
        )
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(14, 0, 10, 0)
        lay.setSpacing(10)

        self._account_text = ""
        self._account_unified = False
        self._acct_badge = _ClickableLabel()    # the account's round avatar; its address is in the tooltip
        self._acct_badge.setCursor(Qt.PointingHandCursor)
        self._acct_badge.clicked.connect(self._open_status_folder_menu)
        self._acct_badge.setFixedSize(self.BADGE + 2, self.BADGE + 2)
        self._acct_badge.setAlignment(Qt.AlignCenter)
        self._acct_badge.setStyleSheet("background: transparent;")
        self._acct_badge.hide()
        lay.addWidget(self._acct_badge)
        self._sync_ring = _SyncRing(bar, self._acct_badge, DARK["accent"])
        self._acct_name = _ClickableLabel("")   # shown instead of the avatar when the "account avatars" option is off
        self._acct_name.setStyleSheet(f"color: {DARK['fg2']}; font-size: 10pt; background: transparent;")
        self._acct_name.setCursor(Qt.PointingHandCursor)
        self._acct_name.clicked.connect(self._open_status_folder_menu)
        self._acct_name.hide()
        lay.addWidget(self._acct_name)

        self._status = QLabel("")
        self._status.setStyleSheet(f"color: {DARK['fg2']}; font-size: 10pt; background: transparent;")
        lay.addWidget(self._status, 1)

        frame = QFrame()
        frame.setObjectName("statusSearch")
        frame.setFixedHeight(34)
        frame.setMinimumWidth(165)
        frame.setMaximumWidth(255)
        normal = (f"#statusSearch {{ background-color: {DARK['search_frame_bg']}; "
                  f"border: 1px solid {DARK['border_soft2']}; border-radius: 8px; }}")
        focus = (f"#statusSearch {{ background-color: {DARK['search_frame_bg']}; "
                 f"border: 1px solid {DARK['border_soft2']}; "
                 f"border-bottom: 2px solid {DARK['accent']}; border-radius: 8px; }}")
        frame.setStyleSheet(normal)
        flay = QHBoxLayout(frame)
        flay.setContentsMargins(10, 0, 8, 0)
        flay.setSpacing(6)

        lupa = IconWidget(FIF.SEARCH)
        lupa.setFixedSize(16, 16)
        lupa.setAttribute(Qt.WA_TransparentForMouseEvents)
        flay.addWidget(lupa)

        self._search_edit = QLineEdit()
        self._search_edit.setPlaceholderText(T("mail_search"))
        attach_fluent_tip(self._search_edit, T("mail_search_help"), width=320)
        self._search_edit.setStyleSheet(
            f"QLineEdit {{ background: transparent; color: {DARK['fg']}; border: none; "
            "font-size: 10pt; font-weight: bold; padding: 0; }"
        )
        attach_line_edit_context_menu(self._search_edit)
        self._search_edit.textChanged.connect(self.search_changed)
        self._search_edit.textChanged.connect(lambda _t: self._render())
        flay.addWidget(self._search_edit, 1)

        class _FocusGuard(QObject):
            def eventFilter(self_, obj, event):
                if event.type() == QEvent.Type.FocusIn:
                    frame.setStyleSheet(focus)
                elif event.type() == QEvent.Type.FocusOut:
                    frame.setStyleSheet(normal)
                return False

        self._focus_guard = _FocusGuard(self._search_edit)
        self._search_edit.installEventFilter(self._focus_guard)

        clear = _ClickableLabel("✕")
        clear.setStyleSheet(f"color: {DARK['muted_fg']}; font-size: 11px; background: transparent;")
        clear.setCursor(Qt.PointingHandCursor)
        clear.clicked.connect(self._search_edit.clear)
        flay.addWidget(clear)

        lay.addWidget(frame)
        return bar

    def _on_split_moved(self, *_):
        left, right = self._splitter.sizes()
        if left > 0 and right > 0:
            self._split_left = left
            self._split_timer.start()

    def _apply_split(self):
        """Puts the divider back where the person left it (Qt would otherwise share the width equally or by stretch)."""
        if not (self._left.isVisibleTo(self._splitter) and self._reader.isVisibleTo(self._splitter)):
            return
        total = self._splitter.width() - self._splitter.handleWidth()
        if total <= 0:
            return
        wanted = self._split_left if self._split_left is not None else round(total * self._split_ratio)
        if self._split_left is None:
            self._split_left = wanted
        left = max(self._left.minimumWidth(), min(wanted, total - self._reader.minimumWidth()))
        if self._splitter.sizes() != [left, total - left]:
            self._splitter.setSizes([left, total - left])

    def eventFilter(self, obj, event):
        if obj is self._splitter and event.type() == QEvent.Resize:
            self._apply_split()
        return super().eventFilter(obj, event)

    def _save_split(self):
        settings = load_settings()
        settings["inbox_split_px"] = self._split_left
        save_settings(settings)

    def _on_tool(self, name: str, btn):
        if name == "filter":
            self._open_filter_menu(btn)
        elif name == "prev":
            self.step_selection(-1)
        elif name == "next":
            self.step_selection(1)
        elif name == "move":
            self._open_move_menu(btn)
        elif name == "back" and self._reader_from_list:
            self.set_reader_mode(False)
        else:
            self.action.emit(name)

    def go_back(self) -> bool:
        """Does what the Back button of the reader does (Alt+Left, the mouse's Back button). False: not in the reader."""
        if not self._reader_mode:
            return False
        self._on_tool("back", self._tools["back"])
        return True

    def _select_all(self):
        if self._model.rowCount():
            self._list.setFocus()
            self._list.selectAll()

    def _row_menu(self, pos, global_pos):
        """Right click on a message: a small menu instead of opening it. Inside a multi-selection it acts on
        the whole selection, otherwise on that one message (the selection and the reader stay as they are)."""
        index = self._list.indexAt(pos)
        if not index.isValid() or index.data(_ROW_ROLE) is None:
            return
        QToolTip.hideText()
        key = self._model.uid_at(index.row())
        selected = self.selected_uids
        keys = selected if key in selected and len(selected) > 1 else [key]
        rows = [self._model.index(self._model.row_of(k)).data(_ROW_ROLE) for k in keys]
        rows = [r for r in rows if r is not None]
        if not rows:
            return
        make_read = any(r["unread"] for r in rows)
        make_flag = any(not r.get("flagged") for r in rows)

        def run(name):
            if len(keys) > 1:
                self.action.emit(name)
            else:
                self._with_message(key, lambda: self.action.emit(name))

        items = [
            (FIF.ACCEPT if make_read else FIF.MAIL, DARK["accent"],
             T("mail_mark_read" if make_read else "mail_mark_unread"), lambda: run("mark_read")),
            (FIF.STAR, DARK["accent"], T("mail_ctx_flag" if make_flag else "mail_ctx_unflag"), lambda: run("flag")),
        ]
        if len(selected) < self._model.rowCount():
            items.append((FIF.MAIL_MULTIPLE, DARK["accent"], T("mail_select_all"), self._select_all))
        items.append((FIF.ARCHIVE, DARK["accent"], T("mail_archive"), lambda: run("archive")))
        if len(keys) == 1:
            items.append((FIF.DOWNLOAD, DARK["accent"], T("mail_save_eml"), lambda: run("save_eml")))
        if self._current_role not in ("sent", "drafts"):
            items.append((FIF.NEWS, DARK["accent"], T("mail_set_category"),
                          lambda: self._open_category_menu(key, len(keys) > 1)))
            items.append((FIF.ALERT, DARK["accent"], T("mail_block_sender"), lambda: run("block_sender")))
        items.append((FIF.DELETE, "#ff5a5f", T("mail_delete"), lambda: run("delete")))
        menu = HOTSContextMenu(self._list.viewport(), items)
        self._row_context_menu = menu
        menu.popup(global_pos)

    def _popup_below(self, menu, anchor):
        menu.adjustSize()
        pos = anchor.mapToGlobal(anchor.rect().bottomLeft())
        if anchor.mapTo(self, anchor.rect().center()).x() > self.width() // 2:
            pos.setX(anchor.mapToGlobal(anchor.rect().bottomRight()).x() - menu.width())
        menu.popup(pos)

    def _open_filter_menu(self, anchor):
        mark = lambda on: "  ✓" if on else ""
        items = [(FIF.PLAY, DARK["accent"], T("mail_triage"), lambda: self.action.emit("triage"))]
        items += [(glyph, DARK["accent"], T("home_filter_" + key) + mark(key == self._category),
                  lambda k=key: self.set_view(k, self._unread_only, self._flagged_only))
                 for key, glyph in sorted(_FILTERS, key=lambda f: f[0] != "all")]
        items.append((FIF.DOT, DARK["accent"], T("mail_unread_only") + mark(self._unread_only),
                      lambda: self.set_view(self._category, not self._unread_only, self._flagged_only)))
        items.append((FIF.STAR, DARK["accent"], T("mail_flagged_only") + mark(self._flagged_only),
                      lambda: self.set_view(self._category, self._unread_only, not self._flagged_only)))
        menu = HOTSContextMenu(anchor, items)
        self._filter_menu = menu
        self._popup_below(menu, anchor)

    def set_move_source(self, source):
        self._move_source = source

    def _folder_items(self, callback, skip: str = "", entries=None, current: str = "") -> list:
        items = []
        for name, role, unread, total in sorted(self._folders if entries is None else entries, key=sort_key):
            if name == skip:
                continue
            label = display_name(name, role) + _counts_label(unread, total) + ("  ✓" if name == current else "")
            items.append((self._ROLE_ICONS.get(role, FIF.FOLDER), DARK["accent"], label, lambda n=name: callback(n)))
        return items

    def _on_icons_changed(self):
        self._delegate.reset_avatars()
        self._list.viewport().update()

    def set_accounts(self, emails: list, active: str):
        self._accounts = emails
        self._active_account = active
        self._delegate.reset_avatars()
        self._update_account_badge()
        self._list.viewport().update()

    def set_account_errors(self, errors: dict):
        self._account_errors = errors

    def open_account_menu(self, anchor):
        items = []
        if len(self._accounts) > 1:
            items.append((FIF.ACCEPT if self._active_account == UNIFIED_ACCOUNT else "",  DARK["accent"],
                          T("mail_all_accounts"), lambda: self.account_chosen.emit(UNIFIED_ACCOUNT)))
        items += [(FIF.ACCEPT if e.lower() == self._active_account.lower() else "", DARK["accent"], e,
                   lambda e=e: self.account_chosen.emit(e), self._account_errors.get(e.lower(), "")) for e in self._accounts]
        items.append((FIF.ADD, DARK["accent"], T("mail_add_account"), lambda: self.action.emit("add_account")))
        if len(self._accounts) > 1 and self._active_account == UNIFIED_ACCOUNT:
            items.append((FIF.SETTING, DARK["accent"], T("mail_edit_account_pick"),
                          lambda: self._open_edit_account_menu(anchor)))
        elif self._accounts:
            items.append((FIF.SETTING, DARK["accent"], T("mail_edit_account"), lambda: self.action.emit("edit_account")))
        self._popup_account_menu(HOTSContextMenu(anchor, items), anchor)

    def _popup_account_menu(self, menu, anchor):
        self._account_menu = menu
        pos = anchor.mapToGlobal(QPoint(anchor.width() + 4, anchor.height()))
        pos.setY(pos.y() - menu.height())
        menu.popup(pos)

    def _open_edit_account_menu(self, anchor):
        items = [(FIF.SETTING, DARK["accent"], e, lambda e=e: self.account_edit_chosen.emit(e),
                  self._account_errors.get(e.lower(), "")) for e in self._accounts]
        self._popup_account_menu(HOTSContextMenu(anchor, items), anchor)

    def _open_status_folder_menu(self):
        self._open_folder_menu(self._acct_badge if self._acct_badge.isVisible() else self._acct_name)

    def _open_folder_menu(self, anchor):
        items = self._folder_items(self.folder_chosen.emit, current=self._current_folder)
        if not items:
            return
        unread = next((u for n, _r, u, _t in self._folders if n == self._current_folder), 0)
        extra = []
        if unread:
            extra.append((FIF.ACCEPT, DARK["accent"], T("home_mark_all"), lambda: self.action.emit("mark_folder_read")))
        if self._current_role in ("trash", "junk"):
            role = self._current_role
            extra.append((FIF.DELETE, "#ff5a5f", T("mail_empty_" + role), lambda: self.action.emit("empty_" + role)))
        if extra:
            items += [None, *extra]
        menu = HOTSContextMenu(anchor, items)
        self._folder_menu = menu
        pos = anchor.mapToGlobal(QPoint(0, 0))
        pos.setY(pos.y() - menu.height() - 4)
        menu.popup(pos)

    def _open_move_menu(self, anchor):
        if not self.selected_uids:
            self.set_status(T("mail_move_select"))
            return
        entries = self._move_source() if self._move_source else None
        if self._move_source and entries is None:
            self.set_status(T("mail_move_one_account"))
            return
        items = self._folder_items(self.move_chosen.emit, skip=self._current_folder, entries=entries)
        if not items:
            self.set_status(T("mail_move_none"))
            return
        menu = HOTSContextMenu(anchor, items)
        self._move_menu = menu
        self._popup_below(menu, anchor)

    def _open_category_menu(self, key, many: bool):
        def choose(category):
            if many:
                self.category_chosen.emit(category)
            else:
                self._with_message(key, lambda: self.category_chosen.emit(category))

        items = [(glyph, DARK["accent"], T("cat_" + name), lambda c=name: choose(c)) for name, glyph in _FILTERS if name != "all"]
        items.append((FIF.SETTING, DARK["accent"], T("cat_auto"), lambda: choose("auto")))
        menu = HOTSContextMenu(self._list.viewport(), items)
        self._category_menu = menu
        menu.popup(QCursor.pos())

    def _open_snooze_menu(self, anchor, at_cursor: bool = False):
        if not self.selected_uids:
            return
        items = [(FIF.HISTORY, DARK["accent"], T(key), lambda ts=ts: self.snooze_chosen.emit(ts))
                 for key, ts in _snooze_options()]
        menu = HOTSContextMenu(anchor, items)
        self._snooze_menu = menu
        if at_cursor:
            menu.popup(QCursor.pos())
        else:
            self._popup_below(menu, anchor)

    def _selected_rows_data(self) -> list:
        rows = [self._model.index(self._model.row_of(k)).data(_ROW_ROLE) for k in self.selected_uids]
        return [r for r in rows if r is not None]

    def _reader_menu_items(self) -> list:
        rows = self._selected_rows_data()
        if not self._reader_mode or not rows:
            return []
        make_read = any(r["unread"] for r in rows)
        return [
            (FIF.ACCEPT if make_read else FIF.MAIL, DARK["accent"],
             T("mail_mark_read" if make_read else "mail_mark_unread"), lambda: self.action.emit("mark_read")),
            (FIF.HISTORY, DARK["accent"], T("mail_snooze"), lambda: self._open_snooze_menu(self._reader, True)),
        ]

    def _sync_flag(self):
        rows = self._selected_rows_data()
        on = bool(rows) and all(r.get("flagged") for r in rows)
        if on != self._flag_on:
            self._flag_on = on
            self._tools["flag"].set_icon(FIF.STAR_FILLED if on else FIF.STAR)

    def set_folders(self, entries: list, current: str):
        self._folders = entries
        self._current_folder = current
        role = next((r for n, r, _u, _t in entries if n == current), "")
        self._current_role = role
        self._refresh_title()
        self._reader.set_draft_mode(role == "drafts")
        for name in ("reply", "reply_all", "forward"):   # a draft is edited, not answered
            self._tools[name].setVisible(role != "drafts")

    def _refresh_title(self):
        if not self._current_folder:
            self._folder_title.set_full("")
            return
        parts = [display_name(self._current_folder, self._current_role)]
        if self._category != "all" and not self._search_edit.text().strip():
            parts.append(T("home_filter_" + self._category))
        if self._unread_only:
            parts.append(T("mail_unread_only"))
        if self._flagged_only:
            parts.append(T("mail_flagged_only"))
        elif len(parts) == 1 and self._total:
            parts.append(T("mail_total", n=self._total))
        if self._search_edit.text().strip():
            parts.append(T("mail_found_more" if self._shown >= 1000 else "mail_found", n=self._shown))
        self._folder_title.set_full(" · ".join(parts))

    def set_page(self, offset: int, size: int, total: int):
        self._total = total
        self._pager.setVisible(total > size)
        self._first_btn.setEnabled(offset > 0)
        self._prev_btn.setEnabled(offset > 0)
        self._next_btn.setEnabled(offset + size < total)
        self._last_btn.setEnabled(offset + size < total)
        self._range.setText(T("mail_range", a=offset + 1, b=min(offset + size, total), total=total))
        self._refresh_title()

    def _pager_button(self, tip_key: str, signal, value: int, mirror: bool = False, double: bool = False):
        """An arrow (or a double arrow for first/last page) that emits `signal(value)`."""
        btn = TransparentToolButton(FIF.BACK)
        btn.setFixedSize(34, 34)
        dpr = self.devicePixelRatioF()
        pix = colored_svg_icon(FIF.BACK, QColor(DARK["accent"]), sizes=(18,)).pixmap(QSize(18, 18), dpr)
        shift = 6
        if double:   # two chevrons side by side
            offset = round(shift * dpr)
            canvas = QPixmap(pix.width() + offset, pix.height())
            canvas.fill(Qt.transparent)
            painter = QPainter(canvas)
            painter.drawPixmap(0, 0, pix)
            painter.drawPixmap(offset, 0, pix)
            painter.end()
            canvas.setDevicePixelRatio(dpr)
            pix = canvas
        btn.setIconSize(QSize(18 + (shift if double else 0), 18))
        btn.setIcon(QIcon(pix.transformed(QTransform().scale(-1, 1)) if mirror else pix))
        btn.setCursor(Qt.PointingHandCursor)
        attach_fluent_tip(btn, T(tip_key), width=240)
        btn.clicked.connect(lambda _c=False: signal.emit(value))
        return btn

    @property
    def reader_mode(self) -> bool:
        return self._reader_mode

    @property
    def reader_from_list(self) -> bool:
        return self._reader_from_list

    def set_reader_mode(self, enabled: bool, from_list: bool = False):
        if enabled != self._reader_mode and self.isVisible():
            self._reader.veil()
        changed = enabled != self._reader_mode
        self._reader_mode = enabled
        if changed and not enabled:
            self.reader_closed.emit()
        self._reader_from_list = enabled and from_list
        self._reader.set_column(_READER_COLUMN if enabled else 0)
        self._left.setVisible(not enabled)
        if not enabled:
            self._apply_split()
        self._status_wrap.setVisible(not enabled)
        for name in ("back", "prev", "next"):
            self._tools[name].setVisible(enabled)
        for name in ("filter", "new", "refresh"):
            self._tools[name].setVisible(not enabled)
        if changed:
            self.reader_mode_changed.emit()

    def undo_anchor_rect(self) -> QRect:
        """Where the undo toast sits (to its left): the search field on the bottom bar, in the reader the
        right end of the spot where that bar would be."""
        self.layout().activate()
        if self._status_wrap.isVisible():
            frame = self._search_edit.parentWidget()
            return QRect(frame.mapToGlobal(QPoint(0, 0)), frame.size())
        bar = self._status_wrap.sizeHint().height() - 12
        return QRect(self.mapToGlobal(QPoint(self.width() - 24, self.height() - 20 - bar)), QSize(0, bar))

    def play_enter(self):
        if self._reader_mode:
            self._reader.veil()

    def _fade_in(self):
        if self._fade_anim is not None:
            self._fade_anim.stop()
        effect = QGraphicsOpacityEffect(self._left)
        effect.setOpacity(0.0)
        self._left.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(260)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.finished.connect(lambda: self._fade_done(anim))
        self._fade_anim = anim
        anim.start()

    def _fade_done(self, anim):
        if anim is self._fade_anim:
            self._fade_anim = None
            self._left.setGraphicsEffect(None)

    def clear_selection(self):
        self._selection_timer.stop()
        self._reader.show_placeholder()
        selection = self._list.selectionModel()
        selection.blockSignals(True)
        selection.clearSelection()
        selection.clear()
        selection.blockSignals(False)

    def clear_search(self):
        self._search_edit.clear()

    def set_search(self, text: str):
        self._search_edit.setText(text)

    def focus_search(self):
        self._search_edit.setFocus()

    def set_status(self, text: str):
        self._status.setText(text)

    def step_selection(self, delta: int):
        count = self._model.rowCount()
        if not count:
            return
        current = self._list.currentIndex()
        row = current.row() + delta if current.isValid() else (0 if delta > 0 else count - 1)
        index = self._model.index(max(0, min(count - 1, row)))
        self._list.setCurrentIndex(index)
        self._list.scrollTo(index)

    def first_unread_uid(self):
        return next((self._model.uid_at(r) for r in range(self._model.rowCount())
                     if (self._model.index(r).data(_ROW_ROLE) or {}).get("unread")), None)

    def next_unread_uid(self):
        current = self._list.currentIndex()
        start = current.row() + 1 if current.isValid() else 0
        return next((self._model.uid_at(r) for r in range(start, self._model.rowCount())
                     if (self._model.index(r).data(_ROW_ROLE) or {}).get("unread")), None)

    def neighbor_unread(self, uids: list):
        gone = set(uids)
        rows = [r for r in (self._model.row_of(u) for u in uids) if r >= 0]
        if not rows:
            return None
        order = (*range(max(rows) + 1, self._model.rowCount()), *range(min(rows) - 1, -1, -1))
        return next((self._model.uid_at(r) for r in order
                     if self._model.uid_at(r) not in gone and (self._model.index(r).data(_ROW_ROLE) or {}).get("unread")),
                    None)

    def toggle_current(self):
        index = self._list.currentIndex()
        if index.isValid():
            self._list.selectionModel().select(index, QItemSelectionModel.Toggle)

    def open_snooze_menu(self):
        self._open_snooze_menu(self._tools["move"])

    def set_syncing(self, on: bool):
        """A soft ring pulses around the account avatar while a synchronisation runs."""
        self._sync_ring.set_active(on)
        if on:
            self._hint.cat_event("sync")

    _CAT_NEWS = {"delete": "deleted", "flag": "flagged", "mark_read": "read", "mark_folder_read": "read",
                 "archive": "moved"}

    def _cat_on_action(self, name: str):
        kind = self._CAT_NEWS.get(name) or ("deleted" if name.startswith("empty_") else None)
        if kind:
            self._hint.cat_event(kind)

    def _fresh_unread(self, rows: list) -> int:
        """How many unread messages are new at the top of the list (what a synchronisation brought). Zero when
        the list holds something else (another page, another folder): then nothing it had is in it any more."""
        known = {r["uid"] for r in self._model._rows}
        first_old = next((i for i, r in enumerate(rows) if r["uid"] in known), None)
        if not known or first_old is None:
            return 0
        return sum(1 for r in rows[:first_old] if r["unread"])

    def has_avatar(self) -> bool:
        return not self._acct_badge.isHidden()

    def _update_account_badge(self):
        text, pix = self._account_text, None
        if text and self._account_unified:
            pix = colored_svg_icon(FIF.PERSON, QColor(all_accounts_tint()), sizes=(22,)).pixmap(
                QSize(22, 22), self.devicePixelRatioF())
        elif text:
            pix = account_avatar(text, self.BADGE)
        if pix is not None:
            self._acct_badge.setPixmap(pix)
            attach_fluent_tip(self._acct_badge, text, width=300)
        self._acct_badge.setVisible(pix is not None)
        self._acct_name.setText(text if pix is None else "")
        self._acct_name.setVisible(pix is None and bool(text))

    def set_account(self, email: str, unified: bool = False):
        """`email` is the chosen account (or the "All accounts" label when `unified`)."""
        self._has_account = bool(email)
        self._account_text, self._account_unified = email, unified
        self._update_account_badge()
        if not email:
            self._rows = []
            self.clear_selection()
        self._render()

    def set_other_hits(self, search: str, hits: list):
        self._others = hits
        self._others_for = search.strip().lower()
        if len(hits) == 1:
            self._others_btn.setText(T("mail_search_elsewhere_one", folder=hits[0][1], n=self._count_text(hits[0])))
        else:
            self._others_btn.setText(T("mail_search_elsewhere_many", count=len(hits)))
        self._sync_others()

    @staticmethod
    def _count_text(hit: tuple) -> str:
        return f"{hit[2]}+" if hit[3] else str(hit[2])

    def _sync_others(self):
        query = self._search_edit.text().strip().lower()
        self._others_btn.setVisible(bool(query) and bool(self._others) and self._others_for == query)

    def _open_others(self):
        if len(self._others) == 1:
            self.folder_chosen.emit(self._others[0][0])
            return
        items = [(FIF.FOLDER, DARK["accent"], f"{hit[1]}  ({self._count_text(hit)})",
                  lambda k=hit[0]: self.folder_chosen.emit(k)) for hit in self._others]
        menu = HOTSContextMenu(self, items)
        self._others_menu = menu
        self._popup_below(menu, self._others_btn)

    def set_messages(self, rows: list, search: str = None):
        """`search`: the text the database was asked for. Those rows already hold every match (also the ones found
        only in the text of a mail), so the list must not narrow them a second time by sender and subject."""
        self._rows_search = None if search is None else search.strip().lower()
        self._rows = [dict(r) for r in rows]
        self._render()

    def set_rows_flagged(self, uids: list, flagged: bool):
        wanted = set(uids)
        for row in self._rows:
            if row["uid"] in wanted:
                row["flagged"] = int(flagged)
                self._model.refresh_uid(row["uid"])
        if self._flagged_only:
            self._render()
        self._sync_flag()

    def set_rows_unread(self, uids: list, unread: bool):
        wanted = set(uids)
        for row in self._rows:
            if row["uid"] in wanted:
                row["unread"] = int(unread)
                self._model.refresh_uid(row["uid"])

    def view_filter(self) -> dict:
        """The filters of the view as arguments for db.messages: they have to be applied by the query, because the
        list only holds one page of the folder and the matching mail can well be on another one."""
        searching = bool(self._search_edit.text().strip())
        return {"category": "" if self._category == "all" or searching else self._category,
                "unread_only": self._unread_only, "flagged_only": self._flagged_only}

    def set_view(self, category: str, unread_only: bool, flagged_only: bool = False):
        changed = (category, unread_only, flagged_only) != (self._category, self._unread_only, self._flagged_only)
        self._category = category
        self._unread_only = unread_only
        self._flagged_only = flagged_only
        self._render()
        if changed:
            self.view_filter_changed.emit()

    def _render(self):
        query = self._search_edit.text().strip().lower()
        parsed = db.parse_search(query)
        # while the person types, the rows on screen are narrowed at once; when the database has answered for this
        # very text, its rows are taken as they are
        asked = bool(query) and self._rows_search != query
        category = self._category
        rows = [
            r for r in self._rows
            if (category == "all" or query or r["category"] == category)
            and (not self._unread_only or r["unread"])
            and (not self._flagged_only or r["flagged"])
            and (not asked or db.search_matches(parsed, r))
        ]
        self._shown = len(rows)
        self._refresh_title()
        self._sync_others()
        view_key = (self._active_account, self._current_folder, category, self._unread_only, self._flagged_only, bool(query))
        zero = self._has_account and not query and self._current_role == "inbox" and not self._rows
        emptied = self._model.rowCount() > 0 and not rows and view_key == self._view_key and zero
        view_changed = view_key != self._view_key
        self._view_key = view_key
        keep = self.selected_uids
        fresh = 0 if (query or view_changed or self._current_role != "inbox") else self._fresh_unread(rows)
        selection = self._list.selectionModel()
        selection.blockSignals(True)
        try:
            replaced = self._model.set_rows(rows)
        finally:
            selection.blockSignals(False)
        if fresh and hasattr(self, "_hint"):
            self._hint.cat_event("new_mail", fresh)
        if replaced and keep:
            self._restore_selection(keep)
        if replaced and view_changed and rows and self.isVisible():
            self._fade_in()
        self._sync_flag()

        show_list = bool(rows)
        self._list.setVisible(show_list)
        self._empty.setVisible(not show_list)
        self._empty.set_scenic(zero and not show_list)
        self._zero_mark.setVisible(zero)
        scenic = self._empty.scenic
        ink = "white" if scenic else DARK["accent"]
        self._zero_mark.setFixedSize(72, 72)
        self._zero_mark.setStyleSheet(
            f"color: {ink}; font-size: 30pt; border: 2px solid {ink}; border-radius: 36px; background: transparent;")
        if zero:
            self._body.setStyleSheet(
                f"color: {'white' if scenic else DARK['fg']}; font-size: 20pt; font-weight: 600; background: transparent;")
            self._body.setText(T("mail_inbox_zero"))
            self._sub.setStyleSheet(
                f"color: {'rgba(255, 255, 255, 215)' if scenic else DARK['fg2']}; font-size: 12pt; background: transparent;")
            self._sub.setText(T("mail_inbox_zero_sub"))
        else:
            self._body.setStyleSheet(f"color: {DARK['fg2']}; font-size: 12pt; background: transparent;")
            self._body.setText(T("mail_no_messages") if self._has_account else T("mail_no_account"))
        self._sub.setVisible(zero)
        self._add_btn.setVisible(not self._has_account)
        # the calm picture of an empty inbox spreads over the whole area, the list and the reader together
        self._show_reader(self._has_account and not (scenic and not self._reader_mode))
        if emptied:
            self._empty.fade_in()
            self.inbox_zero.emit()

    def _show_reader(self, shown: bool):
        if shown == self._reader.isVisibleTo(self._splitter):
            return
        self._reader.setVisible(shown)
        if shown:
            self._apply_split()

    def _restore_selection(self, uids: list):
        selection = self._list.selectionModel()
        selection.blockSignals(True)
        picked = QItemSelection()
        first = None
        for uid in uids:
            row = self._model.row_of(uid)
            if row >= 0:
                index = self._model.index(row)
                picked.select(index, index)
                first = first or index
        selection.select(picked, QItemSelectionModel.ClearAndSelect)
        if first is not None:
            selection.setCurrentIndex(first, QItemSelectionModel.NoUpdate)
        selection.blockSignals(False)

    def _on_double_click(self, _index):
        if self._current_role == "drafts":
            self.action.emit("edit_draft")
        elif self.selected_uid is not None:
            self.set_reader_mode(True, from_list=True)

    def _on_selection_changed(self, *_args):
        self._selection_timer.start()

    def _flush_selection(self):
        self._sync_flag()
        uids = self.selected_uids
        if len(uids) == 1:
            self.message_selected.emit(uids[0])
        elif len(uids) > 1:
            self._reader.show_placeholder(T("reader_multi", n=len(uids)))
        else:
            self._reader.show_placeholder()

    def row_count(self) -> int:
        return self._model.rowCount()

    def uid_at(self, row: int):
        return self._model.uid_at(row)

    def select_row(self, row: int):
        if 0 <= row < self._model.rowCount():
            self._list.setCurrentIndex(self._model.index(row))

    def neighbor_uid(self, uids: list):
        gone = set(uids)
        rows = [r for r in (self._model.row_of(u) for u in uids) if r >= 0]
        if not rows:
            return None
        after = range(max(rows) + 1, self._model.rowCount())
        before = range(min(rows) - 1, -1, -1)
        return next((u for u in (self._model.uid_at(r) for r in (*after, *before)) if u not in gone), None)

    def select_uid(self, uid: int):
        self.select_row(self._model.row_of(uid))

    @property
    def reader(self) -> ReaderView:
        return self._reader

    def _set_hot(self, row: int, name: str, global_pos):
        d = self._delegate
        if (d.hot_row, d.hot_btn) == (row, name):
            return
        d.hot_row, d.hot_btn = row, name
        viewport = self._list.viewport()
        viewport.update()
        viewport.setCursor(Qt.PointingHandCursor if name else Qt.ArrowCursor)
        if not name:
            self._hint.clear_hint()
            return
        self._hint.show_hint(None, T("mail_snooze" if name == "snooze" else "mail_delete"))

    def _with_message(self, key, fn):
        self._forced = [key]
        try:
            fn()
        finally:
            self._forced = None

    def _quick_action(self, index, name: str, global_pos):
        key = self._model.uid_at(index.row())
        if key is None:
            return
        QToolTip.hideText()
        if name == "snooze":
            items = [(FIF.HISTORY, DARK["accent"], T(k),
                      lambda ts=ts: self._with_message(key, lambda: self.snooze_chosen.emit(ts)))
                     for k, ts in _snooze_options()]
            menu = HOTSContextMenu(self._list.viewport(), items)
            self._snooze_menu = menu
            menu.popup(global_pos)
        else:
            self._with_message(key, lambda: self.action.emit("delete"))

    @property
    def selected_uids(self) -> list:
        if self._forced is not None:
            return list(self._forced)
        rows = sorted(index.row() for index in self._list.selectionModel().selectedIndexes())
        return [self._model.uid_at(r) for r in rows]

    @property
    def selected_uid(self):
        uids = self.selected_uids
        return uids[0] if len(uids) == 1 else None
