import shutil

from . import accounts, autostart, mailto
from .constants import SETTINGS_PATH


def remove_user_data():
    for acc in accounts.load_accounts():
        try:
            accounts.remove_account(acc.email)
        except Exception:
            pass
    mailto.unregister()
    autostart.set_enabled(False)
    try:
        import winreg
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\HOTS Mail")
    except Exception:
        pass
    shutil.rmtree(SETTINGS_PATH.parent, ignore_errors=True)
