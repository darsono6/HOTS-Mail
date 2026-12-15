from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel

from ..constants import load_settings, save_settings, setting_flag
from ..i18n import T

PAYPAL_LINK   = "https://paypal.me/darsonodark"
PAYPAL_EMAIL  = "darsono.dark@gmail.com"
CONTACT_EMAIL = "hots.support@gmail.com"
KOFI_LINK     = "https://ko-fi.com/darsono"


def _safe_t(key: str, fallback: str) -> str:
    try:
        val = T(key)
        if not val or val == key:
            return fallback
        return val
    except Exception:
        return fallback


def secret_message() -> tuple:
    """Five quick clicks on the banner. (text to show, True when this click has just found the cat).
    The first time the cat is unlocked (and switched on); afterwards only the comet greets the person."""
    settings = load_settings()
    if setting_flag(settings, "cat_found", False):
        return T("support_comet_msg"), False
    settings["cat_found"] = True
    settings["inbox_cat"] = True
    save_settings(settings)
    return T("support_cat_msg"), True


class ClickableLabel(QLabel):
    clicked = Signal()
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)
