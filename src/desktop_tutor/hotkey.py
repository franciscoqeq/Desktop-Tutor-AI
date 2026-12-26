"""Atalho global por RegisterHotKey: o Windows avisa só esta combinação, sem observar o teclado."""

from __future__ import annotations

import ctypes
from collections.abc import Callable
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_WM_HOTKEY = 0x0312
_MOD_NOREPEAT = 0x4000
_MODIFIERS = {"Alt": 1, "Ctrl": 2, "Shift": 4, "Meta": 8}


class HotkeyError(ValueError):
    """Atalho inválido ou ocupado; a mensagem é exibida ao usuário."""


def parse(text: str) -> tuple[int, int]:
    """Converte "Ctrl+Shift+F9" em modificadores e código de tecla do Windows."""
    *names, key = text.split("+")
    if any(name not in _MODIFIERS for name in names) or len(set(names)) != len(names):
        raise HotkeyError(f"Atalho inválido: “{text}”.")
    modifiers = sum(_MODIFIERS[name] for name in names)
    if key.startswith("F") and key[1:].isdecimal() and 1 <= int(key[1:]) <= 24:
        if not set(names) & {"Ctrl", "Alt"} or text == "Alt+F4":
            raise HotkeyError("Combine a tecla de função com Ctrl ou Alt (Alt+F4 é do Windows).")
        return modifiers, 0x6F + int(key[1:])
    if key == "Space":
        code = 0x20
    elif len(key) == 1 and key.isascii() and key.isalnum():
        code = ord(key.upper())
    else:
        raise HotkeyError("Use uma letra, um número, Espaço ou de F1 a F24.")
    # Com um só modificador, o atalho roubaria comandos comuns, como Ctrl+C.
    if len(names) < 2 or not set(names) & {"Ctrl", "Alt"}:
        raise HotkeyError("Use pelo menos dois modificadores, como Ctrl+Shift ou Ctrl+Alt.")
    return modifiers, code


class GlobalHotkey(QAbstractNativeEventFilter):
    """Criar e usar na thread da interface, que é quem recebe o aviso do Windows."""

    def __init__(self, callback: Callable[[], None]) -> None:
        super().__init__()
        self._callback = callback
        self._id = 0
        self.current: str | None = None
        QCoreApplication.instance().installNativeEventFilter(self)

    def set(self, text: str) -> None:
        """Troca o atalho; se o novo falhar, o anterior continua valendo."""
        modifiers, code = parse(text)
        if text == self.current:
            return
        new_id = self._id + 1
        if not _user32.RegisterHotKey(None, new_id, modifiers | _MOD_NOREPEAT, code):
            raise HotkeyError(f"{text} já está em uso por outro programa.")
        self._unregister()
        self._id, self.current = new_id, text

    def _unregister(self) -> None:
        if self.current:
            _user32.UnregisterHotKey(None, self._id)
            self.current = None

    def close(self) -> None:
        self._unregister()
        app = QCoreApplication.instance()
        if app:
            app.removeNativeEventFilter(self)

    def nativeEventFilter(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == _WM_HOTKEY and self.current and msg.wParam == self._id:
                self._callback()
                return True, 0
        return False, 0
