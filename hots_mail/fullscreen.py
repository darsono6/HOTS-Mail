"""Tells whether a game (or another full-screen program, or a presentation) has the screen, so a new mail does not pop up over it."""
import ctypes

_BUSY, _D3D_FULL_SCREEN, _PRESENTATION = 2, 3, 4     # QUERY_USER_NOTIFICATION_STATE values that mean "do not disturb"


def fullscreen_app_active() -> bool:
    """Same signal Windows uses to hold back its own toasts; False when it cannot be asked."""
    try:
        state = ctypes.c_int()
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
            return False
        return state.value in (_BUSY, _D3D_FULL_SCREEN, _PRESENTATION)
    except Exception:
        return False
