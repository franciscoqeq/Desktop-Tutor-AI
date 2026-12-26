"""Uma só cópia por sessão: abrir de novo mostra o painel que já existe, mesmo oculto."""

from __future__ import annotations

from collections.abc import Callable
from ctypes import wintypes

import win32api
import win32con
import win32event
import win32gui
import winerror
from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication

SHOW_MESSAGE = win32gui.RegisterWindowMessage("DesktopTutorAI.MostrarPainel")


def acquire(name: str = "Local\\DesktopTutorAI"):
    """Devolve o mutex, que deve ser mantido enquanto o app roda, ou None se já há outra cópia."""
    mutex = win32event.CreateMutex(None, False, name)
    return None if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS else mutex


def show_existing() -> None:
    win32gui.PostMessage(win32con.HWND_BROADCAST, SHOW_MESSAGE, 0, 0)


class ShowListener(QAbstractNativeEventFilter):
    def __init__(self, callback: Callable[[], None]) -> None:
        super().__init__()
        self._callback = callback
        QCoreApplication.instance().installNativeEventFilter(self)

    def nativeEventFilter(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            if wintypes.MSG.from_address(int(message)).message == SHOW_MESSAGE:
                self._callback()
        return False, 0
