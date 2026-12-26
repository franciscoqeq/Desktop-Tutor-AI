"""Preferências do usuário, lidas de ~/.desktop-tutor/config.json quando o arquivo existe."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from pathlib import Path

CONFIG_PATH = Path.home() / ".desktop-tutor" / "config.json"


@dataclass(frozen=True)
class Settings:
    model: str = "claude-opus-5-6"
    effort: str = "medium"
    hotkey: str = "Ctrl+Shift+F9"
    save_history: bool = True
    compare: tuple[str, ...] = ("gpt-oss", "qwen")  # IAs marcadas na aba Comparar
    free_models: dict[str, str] = field(default_factory=dict)  # troca o modelo de uma IA grátis
    # Nome do executável, sem ".exe".
    blocked_processes: tuple[str, ...] = (
        "1password",
        "bitwarden",
        "keepass",
        "keepassxc",
        "dashlane",
        "lastpass",
        "credentialuibroker",
    )
    # Trechos do título da janela, sem diferenciar maiúsculas.
    blocked_titles: tuple[str, ...] = (
        "internet banking",
        "banco do brasil",
        "bradesco",
        "itaú",
        "santander",
        "nubank",
        "caixa econômica",
        "banco inter",
        "mercado pago",
        "paypal",
    )

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> Settings:
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("o conteúdo deve ser um objeto JSON")
            values = {}
            for name in (item.name for item in fields(cls)):
                if name not in raw:
                    continue
                value = raw[name]
                if name.startswith("blocked_"):
                    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
                        raise ValueError(f"{name} deve ser uma lista de textos")
                    value = tuple(v.lower() for v in value)
                elif name == "compare":
                    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                        raise ValueError("compare deve ser uma lista de textos")
                    value = tuple(value)
                elif name == "free_models":
                    if not isinstance(value, dict) or not all(
                        isinstance(v, str) and v for v in value.values()
                    ):
                        raise ValueError("free_models deve associar cada IA a um modelo")
                    # No OpenRouter, um modelo sem ":free" seria cobrado.
                    if "glm" in value and not (
                        value["glm"].endswith(":free") or value["glm"] == "openrouter/free"
                    ):
                        raise ValueError("em free_models, o modelo de glm deve terminar em :free")
                elif name == "save_history":
                    if not isinstance(value, bool):
                        raise ValueError("save_history deve ser true ou false")
                elif not isinstance(value, str) or not value:
                    raise ValueError(f"{name} deve ser um texto")
                values[name] = value
        except (OSError, ValueError) as exc:
            # Ignorar o arquivo poderia desligar um bloqueio que o usuário configurou.
            raise ValueError(f"Configuração inválida em {path}: {exc}") from exc
        return cls(**values)


def save(path: Path = CONFIG_PATH, **changes) -> None:
    """Grava só as preferências informadas e preserva o resto do arquivo."""
    raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    raw.update(changes)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
