"""Keep a click in the console window from pausing the logger.

With QuickEdit on (the Windows default), clicking in a console window starts a text
selection and freezes the program until Enter or Esc. Nothing says so on screen.
"""
from __future__ import annotations

from typing import Callable

ENABLE_QUICK_EDIT_MODE = 0x0040
ENABLE_EXTENDED_FLAGS = 0x0080


def quick_edit_off(get_mode: Callable[[], int | None], set_mode: Callable[[int], bool]) -> bool:
    mode = get_mode()
    if mode is None:
        return False
    return bool(set_mode((mode & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS))


def disable_quick_edit() -> bool:
    """True if QuickEdit is now off for this console; False when there is no console."""
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        handle = k32.GetStdHandle(-10)          # STD_INPUT_HANDLE
    except (AttributeError, OSError):
        return False

    def get_mode() -> int | None:
        mode = wintypes.DWORD()
        return mode.value if k32.GetConsoleMode(handle, ctypes.byref(mode)) else None

    def set_mode(m: int) -> bool:
        return bool(k32.SetConsoleMode(handle, m))

    try:
        return quick_edit_off(get_mode, set_mode)
    except OSError:
        return False
