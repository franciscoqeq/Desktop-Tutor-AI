"""Captura sob demanda de uma janela ou de uma região da tela.

Coordenadas em pixels físicos: o processo precisa ser "per-monitor DPI aware" (o Qt já configura isso).
"""

from __future__ import annotations

import ctypes
import os
import threading
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any

import mss
import win32api
import win32con
import win32gui
import win32process
import win32ui
from PIL import Image
from PySide6.QtCore import QRect
from PySide6.QtGui import QRegion

from .protection import ProtectionError, Rect, mask, password_rects
from .settings import Settings

_user32 = ctypes.WinDLL("user32")
_dwmapi = ctypes.WinDLL("dwmapi")
_PW_RENDERFULLCONTENT = 2
_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_DWMWA_CLOAKED = 14
_STILL_ATTEMPTS = 4
_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


class CaptureError(RuntimeError):
    """A captura não pôde ser feita; a mensagem é exibida ao usuário."""


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    process: str


@dataclass
class Capture:
    image: Image.Image
    source: str
    masked: int = 0


def _process_name(hwnd: int) -> str:
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    try:
        handle = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        try:
            path = win32process.GetModuleFileNameEx(handle, 0)
        finally:
            handle.Close()
    except win32api.error:
        return ""
    return os.path.splitext(os.path.basename(path))[0].lower()


def _cloaked(hwnd: int) -> bool:
    value = wintypes.DWORD()
    _dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), _DWMWA_CLOAKED, ctypes.byref(value), 4)
    return bool(value.value)


def _frame_bounds(hwnd: int) -> Rect:
    """Retângulo visível, sem a borda invisível de redimensionamento."""
    rect = wintypes.RECT()
    failed = _dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd), _DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)
    )
    return win32gui.GetWindowRect(hwnd) if failed else (rect.left, rect.top, rect.right, rect.bottom)


def _visible_windows() -> list[int]:
    """Janelas de nível superior na tela, da frente para o fundo."""
    handles: list[int] = []

    def visit(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and not win32gui.IsIconic(hwnd) and not _cloaked(hwnd):
            handles.append(hwnd)
        return True

    win32gui.EnumWindows(visit, None)
    return handles


def is_blocked(title: str, process: str, settings: Settings) -> bool:
    lowered = title.lower()
    return process in settings.blocked_processes or any(term in lowered for term in settings.blocked_titles)


def list_windows(settings: Settings) -> list[WindowInfo]:
    """Janelas que o usuário pode escolher; as bloqueadas e as do próprio app ficam de fora."""
    result = []
    for hwnd in _visible_windows():
        title = win32gui.GetWindowText(hwnd).strip()
        if not title or win32gui.GetClassName(hwnd) in _SHELL_CLASSES:
            continue
        if win32process.GetWindowThreadProcessId(hwnd)[1] == os.getpid():
            continue
        process = _process_name(hwnd)
        if not is_blocked(title, process, settings):
            result.append(WindowInfo(hwnd, title, process))
    return result


def _check_allowed(hwnd: int, settings: Settings) -> None:
    title = win32gui.GetWindowText(hwnd)
    if is_blocked(title, _process_name(hwnd), settings):
        raise ProtectionError(f"A janela “{title}” está na lista de aplicativos bloqueados.")


def _refuses_capture(hwnd: int) -> bool:
    affinity = wintypes.DWORD()
    _user32.GetWindowDisplayAffinity(wintypes.HWND(hwnd), ctypes.byref(affinity))
    return affinity.value != 0


def _print_window(hwnd: int) -> tuple[Image.Image, tuple[int, int]] | None:
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        raise CaptureError("A janela não tem área visível.")
    window_dc = win32gui.GetWindowDC(hwnd)
    source = memory = bitmap = None
    try:
        source = win32ui.CreateDCFromHandle(window_dc)
        memory = source.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(source, width, height)
        memory.SelectObject(bitmap)
        if not _user32.PrintWindow(
            wintypes.HWND(hwnd), wintypes.HDC(memory.GetSafeHdc()), _PW_RENDERFULLCONTENT
        ):
            return None
        data = bitmap.GetBitmapBits(True)
        image = Image.frombuffer("RGB", (width, height), data, "raw", "BGRX", 0, 1).copy()
    finally:
        if memory:
            memory.DeleteDC()
        if source:
            source.DeleteDC()
        if bitmap:
            win32gui.DeleteObject(bitmap.GetHandle())
        win32gui.ReleaseDC(hwnd, window_dc)
    return image, (left, top)


def _is_black(image: Image.Image) -> bool:
    return all(high == 0 for _, high in image.getextrema())


def _graphics_capture(hwnd: int, timeout: float = 3.0) -> tuple[Image.Image, tuple[int, int]] | None:
    """Reserva para janelas que o PrintWindow devolve pretas (Windows.Graphics.Capture)."""
    from windows_capture import WindowsCapture

    frames: list[Image.Image] = []
    done = threading.Event()
    capture = WindowsCapture(cursor_capture=False, window_hwnd=hwnd)

    @capture.event
    def on_frame_arrived(frame, capture_control):
        if not frames:
            frames.append(Image.fromarray(frame.frame_buffer[:, :, 2::-1].copy()))
        capture_control.stop()
        done.set()

    @capture.event
    def on_closed():
        done.set()

    control = capture.start_free_threaded()
    if not done.wait(timeout):
        control.stop()
    return (frames[0], _frame_bounds(hwnd)[:2]) if frames else None


def _grab_when_still(locate: Callable[[], Any], grab: Callable[[], Any]) -> tuple[Any, Any]:
    """Captura entre duas localizações iguais.

    Se a janela se mover ou a página rolar no meio, a máscara cairia no lugar errado; a imagem é descartada.
    """
    before = locate()
    for _ in range(_STILL_ATTEMPTS):
        result = grab()
        after = locate()
        if after == before:
            return result, after
        before = after
    raise ProtectionError("A tela estava se movendo. Deixe a janela parada e tente de novo.")


def capture_window(hwnd: int, settings: Settings) -> Capture:
    if not win32gui.IsWindow(hwnd) or win32gui.IsIconic(hwnd):
        raise CaptureError("A janela foi fechada ou está minimizada.")
    _check_allowed(hwnd, settings)
    if _refuses_capture(hwnd):
        raise CaptureError("Este aplicativo bloqueia capturas de tela, e o bloqueio é respeitado.")

    def locate() -> tuple:
        return win32gui.GetWindowRect(hwnd), set(password_rects(hwnd))

    def grab() -> tuple[Image.Image, tuple[int, int]]:
        result = _print_window(hwnd)
        if result is None or _is_black(result[0]):
            result = _graphics_capture(hwnd)
        if result is None:
            raise CaptureError("O Windows não conseguiu capturar esta janela.")
        return result

    (image, origin), (_, rects) = _grab_when_still(locate, grab)
    _check_allowed(hwnd, settings)  # o título muda quando se troca de aba
    return Capture(image, win32gui.GetWindowText(hwnd), mask(image, origin, rects))


def _sensitive_in_region(region: Rect, settings: Settings) -> set[Rect]:
    """Senhas visíveis na região. Recusa a região se um aplicativo bloqueado aparece nela."""
    left, top, right, bottom = region
    remaining = QRegion(QRect(left, top, right - left, bottom - top))
    found: set[Rect] = set()
    for hwnd in _visible_windows():
        if remaining.isEmpty():
            break
        x1, y1, x2, y2 = _frame_bounds(hwnd)
        area = QRegion(QRect(x1, y1, x2 - x1, y2 - y1))
        if not remaining.intersects(area):
            continue
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
        see_through = style & (win32con.WS_EX_LAYERED | win32con.WS_EX_TRANSPARENT)
        if win32gui.GetClassName(hwnd) not in _SHELL_CLASSES:
            _check_allowed(hwnd, settings)
            found.update(password_rects(hwnd))
        if not see_through:  # uma janela translúcida não esconde o que está atrás
            remaining = remaining.subtracted(area)
    return found


def capture_region(region: Rect, settings: Settings) -> Capture:
    left, top, right, bottom = region
    if right - left < 8 or bottom - top < 8:
        raise CaptureError("A região selecionada é pequena demais.")

    def grab() -> Image.Image:
        with mss.MSS() as screen:
            shot = screen.grab({"left": left, "top": top, "width": right - left, "height": bottom - top})
        return Image.frombytes("RGB", shot.size, shot.rgb)

    image, rects = _grab_when_still(lambda: _sensitive_in_region(region, settings), grab)
    return Capture(image, "Região da tela", mask(image, (left, top), rects))
