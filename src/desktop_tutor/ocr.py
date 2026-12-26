"""Leitura local de texto com RapidOCR, sem rede."""

from __future__ import annotations

import logging
import statistics
import threading
from dataclasses import dataclass

import numpy as np
from PIL import Image

from .protection import mask, redact

_MAX_SIDE = 2000  # limite interno do RapidOCR; acima disso ele reduz a imagem
_engine = None
_lock = threading.Lock()


@dataclass(frozen=True)
class Fragment:
    text: str
    left: float
    top: float
    right: float
    bottom: float

    @property
    def height(self) -> float:
        return self.bottom - self.top

    @property
    def middle(self) -> float:
        return (self.top + self.bottom) / 2


def _recognize(image: Image.Image) -> list[Fragment]:
    global _engine
    scale = max(1.0, min(2.0, _MAX_SIDE / max(image.size)))
    if scale > 1:
        size = (round(image.width * scale), round(image.height * scale))
        image = image.resize(size, Image.Resampling.LANCZOS)
    pixels = np.asarray(image.convert("RGB"))[:, :, ::-1]
    with _lock:
        if _engine is None:
            from rapidocr import RapidOCR

            # Texto de tela nunca está de cabeça para baixo; o detector de rotação só estragava linhas boas.
            _engine = RapidOCR(params={"Global.log_level": "error", "Global.use_cls": False})
            logging.getLogger("RapidOCR").setLevel(logging.ERROR)
        result = _engine(pixels)
    if result.boxes is None or not result.txts:
        return []
    fragments = []
    for box, text in zip(result.boxes, result.txts, strict=True):
        xs, ys = box[:, 0] / scale, box[:, 1] / scale
        fragments.append(Fragment(text, float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())))
    return fragments


def _rows(fragments: list[Fragment]) -> list[list[Fragment]]:
    rows: list[list[Fragment]] = []
    for item in sorted(fragments, key=lambda f: f.middle):
        if rows and abs(item.middle - rows[-1][0].middle) < 0.5 * min(item.height, rows[-1][0].height):
            rows[-1].append(item)
        else:
            rows.append([item])
    return [sorted(row, key=lambda f: f.left) for row in rows]


def _char_width(fragments: list[Fragment]) -> float | None:
    """Largura do caractere se a fonte for monoespaçada; None se for proporcional."""
    widths = [(f.right - f.left) / len(f.text) for f in fragments if len(f.text) >= 6]
    if len(widths) < 2:
        return None
    center = statistics.median(widths)
    close = sum(abs(w - center) <= 0.08 * center for w in widths)
    return center if close >= 0.75 * len(widths) else None


def layout(fragments: list[Fragment]) -> str:
    """Monta o texto na ordem de leitura; em código, recupera a indentação pelas coordenadas."""
    rows = _rows(fragments)
    if not rows:
        return ""
    char = _char_width(fragments)
    margin = min(f.left for f in fragments)
    pitch = None
    if len(rows) > 2:
        steps = [b[0].middle - a[0].middle for a, b in zip(rows, rows[1:], strict=False)]
        pitch = statistics.median(steps)
    lines: list[str] = []
    for index, row in enumerate(rows):
        if pitch and index and row[0].middle - rows[index - 1][0].middle > 1.7 * pitch:
            lines.append("")
        if char is None:
            lines.append(" ".join(f.text for f in row))
            continue
        line = ""
        for item in row:
            column = round((item.left - margin) / char)
            line += " " * max(column - len(line), 1 if line else 0) + item.text
        lines.append(line)
    return "\n".join(lines)


def read(image: Image.Image) -> str:
    """Lê a imagem. Cartões e CPFs saem do texto e são cobertos na própria imagem."""
    fragments, hidden = [], []
    for item in _recognize(image):
        text, changed = redact(item.text)
        if changed:
            hidden.append((int(item.left), int(item.top), int(item.right) + 1, int(item.bottom) + 1))
        fragments.append(Fragment(text, item.left, item.top, item.right, item.bottom))
    mask(image, (0, 0), hidden)
    return layout(fragments)
