"""Proteção de dados sensíveis, aplicada antes de OCR, gravação ou envio.

Falha fechada: se não for possível verificar uma janela, ProtectionError impede a captura.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Iterable

import comtypes
import comtypes.client
import win32gui
from PIL import Image, ImageDraw

Rect = tuple[int, int, int, int]  # esquerda, topo, direita, base, em pixels físicos da tela

MASK_PADDING = 4
_UIA_TIMEOUT_MS = 3000
_BROWSER_TREE_TIMEOUT_S = 3.0
_SCOPE_DESCENDANTS = 4
_RPC_E_CHANGED_MODE = -2147417850
_PROP_CONTROL_TYPE = 30003
_PROP_IS_PASSWORD = 30019
_TYPE_DOCUMENT = 50030
_thread = threading.local()


class ProtectionError(RuntimeError):
    """A captura foi recusada para não expor dados sensíveis."""


def _automation():
    if not hasattr(_thread, "uia"):
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError as exc:
            if exc.winerror != _RPC_E_CHANGED_MODE:  # a thread já usa COM em outro modo, o que também serve
                raise
        module = comtypes.client.GetModule("UIAutomationCore.dll")
        uia = comtypes.client.CreateObject(module.CUIAutomation8, interface=module.IUIAutomation2)
        uia.ConnectionTimeout = _UIA_TIMEOUT_MS
        uia.TransactionTimeout = _UIA_TIMEOUT_MS
        _thread.uia = uia
    return _thread.uia


def tree_ready(previous: list[int], current: list[int]) -> bool:
    """Duas leituras seguidas, com conteúdo e quase iguais (páginas vivas mudam um pouco o tempo todo)."""
    total = sum(current)
    return total > 0 and len(previous) == len(current) and abs(total - sum(previous)) <= 0.05 * total


def _wait_browser_tree(uia, root) -> None:
    """Navegadores Chromium só montam a árvore de acessibilidade depois da primeira consulta."""
    is_document = uia.CreatePropertyCondition(_PROP_CONTROL_TYPE, _TYPE_DOCUMENT)
    anything = uia.CreateTrueCondition()
    deadline = time.monotonic() + _BROWSER_TREE_TIMEOUT_S
    previous: list[int] = []
    while time.monotonic() < deadline:
        # Alguns aplicativos têm uma página externa vazia e o conteúdo em outra, que surge depois.
        documents = root.FindAll(_SCOPE_DESCENDANTS, is_document)
        sizes = [
            documents.GetElement(i).FindAll(_SCOPE_DESCENDANTS, anything).Length
            for i in range(documents.Length)
        ]
        if tree_ready(previous, sizes):
            return
        previous = sizes
        time.sleep(0.1)
    raise ProtectionError(
        "O navegador não informou o conteúdo da página; sem isso, não dá para localizar senhas."
    )


def password_rects(hwnd: int) -> list[Rect]:
    """Posição dos campos de senha de uma janela."""
    try:
        uia = _automation()
        root = uia.ElementFromHandle(hwnd)
        if win32gui.GetClassName(hwnd).startswith("Chrome_WidgetWin"):
            _wait_browser_tree(uia, root)
        condition = uia.CreatePropertyCondition(_PROP_IS_PASSWORD, True)
        found = root.FindAll(_SCOPE_DESCENDANTS, condition)
        rects = []
        for index in range(found.Length):
            box = found.GetElement(index).CurrentBoundingRectangle
            if box.right > box.left and box.bottom > box.top:
                rects.append((box.left, box.top, box.right, box.bottom))
        return rects
    except ProtectionError:
        raise
    except Exception as exc:  # COMError, pywintypes.error e afins: tudo significa "não verificado"
        raise ProtectionError("Não foi possível verificar se a janela tem campos de senha.") from exc


def mask(image: Image.Image, origin: tuple[int, int], rects: Iterable[Rect]) -> int:
    """Cobre os retângulos na própria imagem e devolve quantos a atingiram."""
    draw = ImageDraw.Draw(image)
    hits = 0
    for left, top, right, bottom in rects:
        box = (
            max(left - origin[0] - MASK_PADDING, 0),
            max(top - origin[1] - MASK_PADDING, 0),
            min(right - origin[0] + MASK_PADDING, image.width) - 1,
            min(bottom - origin[1] + MASK_PADDING, image.height) - 1,
        )
        if box[0] <= box[2] and box[1] <= box[3]:
            draw.rectangle(box, fill="black")
            hits += 1
    return hits


_CARD = re.compile(r"(?<!\d)(?:\d[ .-]?){12,18}\d(?!\d)")
_CPF = re.compile(r"(?<!\d)\d{3}\.\d{3}\.\d{3}-\d{2}(?!\d)")


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char) * (2 if index % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def _valid_cpf(digits: str) -> bool:
    if len(set(digits)) == 1:
        return False
    for size in (9, 10):
        total = sum(int(d) * (size + 1 - i) for i, d in enumerate(digits[:size]))
        if total * 10 % 11 % 10 != int(digits[size]):
            return False
    return True


def redact(text: str) -> tuple[str, bool]:
    """Remove números de cartão e CPFs válidos do texto."""

    def card(match: re.Match) -> str:
        digits = re.sub(r"\D", "", match.group())
        return "[cartão oculto]" if len(set(digits)) > 1 and _luhn(digits) else match.group()

    def cpf(match: re.Match) -> str:
        return "[CPF oculto]" if _valid_cpf(re.sub(r"\D", "", match.group())) else match.group()

    result = _CPF.sub(cpf, _CARD.sub(card, text))
    return result, result != text
