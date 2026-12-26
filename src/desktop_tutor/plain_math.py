"""Troca o LaTeX mais comum por texto. Algumas IAs o usam mesmo instruídas a não usar."""

from __future__ import annotations

import re

_SYMBOLS = {
    "cdot": "·", "times": "×", "div": "÷", "pm": "±", "lnot": "¬", "neg": "¬", "land": "∧", "wedge": "∧",
    "lor": "∨", "vee": "∨", "oplus": "⊕", "approx": "≈", "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥",
    "neq": "≠", "ne": "≠", "equiv": "≡", "sum": "Σ", "prod": "Π", "int": "∫", "dots": "…", "cdots": "…",
    "ldots": "…", "Theta": "Θ", "theta": "θ", "Omega": "Ω", "Delta": "Δ", "alpha": "α", "beta": "β",
    "lambda": "λ", "mu": "μ", "sigma": "σ", "pi": "π", "infty": "∞", "in": "∈", "to": "→",
    "rightarrow": "→", "Rightarrow": "⇒", "Longrightarrow": "⇒", "implies": "⇒", "log": "log", "ln": "ln",
    "sin": "sin", "cos": "cos", "tan": "tan", "lim": "lim", "max": "max", "min": "min", "left": "",
    "right": "", "quad": " ", "qquad": " ", "displaystyle": "",
}  # fmt: skip
_UPPER = str.maketrans("0123456789+-n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ⁿ")
_LOWER = str.maketrans("0123456789+-", "₀₁₂₃₄₅₆₇₈₉₊₋")
_HAS_LATEX = re.compile(r"\\[()\[\]]|\\[A-Za-z]+|\$\$")


def _group(text: str) -> str:
    return text if re.fullmatch(r"[\w.,·]+", text) else f"({text})"


def _script(mark: str, text: str) -> str:
    table, allowed = (_UPPER, r"[\d+\-n]+") if mark == "^" else (_LOWER, r"[\d+\-]+")
    return text.translate(table) if re.fullmatch(allowed, text) else mark + _group(text)


def _convert(text: str) -> str:
    text = re.sub(r"\\[()\[\]]|\$\$", "", text)
    text = re.sub(r"\$([^$\n]*\\[A-Za-z][^$\n]*)\$", r"\1", text)
    text = text.replace("{,}", ",").replace(r"\%", "%")
    text = re.sub(r"\\[,;:! ]", " ", text)
    previous = None
    while previous != text:  # de dentro para fora
        previous = text
        text = re.sub(r"\\(?:text|textbf|mathrm|mathbf|boxed|operatorname)\{([^{}]*)\}", r"\1", text)
        text = re.sub(r"\\sqrt\{([^{}]*)\}", lambda m: "√" + _group(m[1]), text)
        text = re.sub(
            r"\\[dt]?frac\{([^{}]*)\}\{([^{}]*)\}", lambda m: f"{_group(m[1])}/{_group(m[2])}", text
        )
        text = re.sub(r"([\^_])\{([^{}]*)\}", lambda m: _script(m[1], m[2]), text)
    text = re.sub(r"\\([A-Za-z]+)", lambda m: _SYMBOLS.get(m[1], m[0]), text)
    text = re.sub(r"([·¬]) +(?=[\w¬(])", r"\1", text)
    return re.sub(r"(?<=[A-Za-z\d)])(\^[\dn]|_\d)(?!\w)", lambda m: _script(m[1][0], m[1][1]), text)


def plain_math(line: str) -> str:
    """Uma linha de Markdown fora de bloco de código; trechos entre crases ficam intactos."""
    parts = re.split(r"(`+[^`]*`+)", line)
    return "".join(
        part if part.startswith("`") or not _HAS_LATEX.search(part) else _convert(part) for part in parts
    )
