"""Histórico local de conversas e comparações em SQLite. Guarda só texto, nunca imagens.

O conteúdo é cifrado com a DPAPI do Windows: só a mesma conta, neste computador, consegue ler. Isso não
protege de quem já está usando essa conta.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pywintypes
import win32crypt

from .compare import Round
from .modes import DEFAULT, MODES, Turn
from .protection import redact

HISTORY_PATH = Path.home() / ".desktop-tutor" / "historico.db"
_NO_PROMPT = 1  # CRYPTPROTECT_UI_FORBIDDEN


class HistoryError(RuntimeError):
    """O histórico não pôde ser lido ou gravado; a mensagem é exibida ao usuário."""


@dataclass
class Conversation:
    turns: list[Turn] = field(default_factory=list)
    screen_text: str = ""
    updated: datetime | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex)


def _encrypt(data: dict) -> bytes:
    raw = json.dumps(data, ensure_ascii=False).encode()
    return win32crypt.CryptProtectData(raw, "Desktop Tutor AI", None, None, None, _NO_PROMPT)


def _decrypt(blob: bytes) -> dict:
    return json.loads(win32crypt.CryptUnprotectData(blob, None, None, None, _NO_PROMPT)[1])


def _pack(turn: Turn, screen_text: str) -> bytes:
    texts = {"pergunta": turn.question, "resposta": turn.answer, "tela": screen_text}
    return _encrypt({"modo": turn.mode, **{key: redact(text)[0] for key, text in texts.items()}})


def _redact_all(value: object) -> object:
    if isinstance(value, str):
        return redact(value)[0]
    if isinstance(value, dict):
        return {key: _redact_all(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_all(item) for item in value]
    return value


class History:
    def __init__(self, path: Path = HISTORY_PATH) -> None:
        self._path = path
        self.unreadable = 0  # registros da última consulta que esta conta não conseguiu decifrar

    def _connect(self) -> closing[sqlite3.Connection]:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self._path, timeout=2, autocommit=True)
        try:
            # Sobrescreve o conteúdo apagado, que de outro modo continuaria no arquivo.
            db.execute("PRAGMA secure_delete = ON")
            db.execute(
                "CREATE TABLE IF NOT EXISTS turnos (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " conversa TEXT NOT NULL, criada TEXT NOT NULL, dados BLOB NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS comparacoes (id TEXT PRIMARY KEY,"
                " criada TEXT NOT NULL, dados BLOB NOT NULL)"
            )
            self._encrypt_old_table(db)
        except BaseException:
            db.close()
            raise
        return closing(db)

    @staticmethod
    def _encrypt_old_table(db: sqlite3.Connection) -> None:
        """A primeira versão gravava texto aberto na tabela `duvidas`."""
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'duvidas'").fetchone():
            return
        db.execute("BEGIN IMMEDIATE")
        try:
            old = db.execute("SELECT criada, pergunta, tela, resposta FROM duvidas ORDER BY id").fetchall()
            for created, question, screen_text, answer in old:
                data = _pack(Turn(DEFAULT, question, answer), screen_text)
                db.execute(
                    "INSERT INTO turnos (conversa, criada, dados) VALUES (?, ?, ?)",
                    (uuid.uuid4().hex, created, data),
                )
            db.execute("DELETE FROM duvidas")
            db.execute("DROP TABLE duvidas")
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise

    def _run(self, sql: str, values: tuple = ()) -> list[tuple]:
        try:
            with self._connect() as db:
                return db.execute(sql, values).fetchall()
        except (sqlite3.Error, OSError, pywintypes.error) as exc:
            raise HistoryError(f"Falha no histórico ({self._path}): {exc}") from exc

    def add(self, conversation_id: str, screen_text: str, turn: Turn) -> None:
        try:
            data = _pack(turn, screen_text)
        except pywintypes.error as exc:
            raise HistoryError(f"O Windows não conseguiu cifrar o histórico: {exc}") from exc
        now = datetime.now().isoformat(timespec="milliseconds")
        self._run(
            "INSERT INTO turnos (conversa, criada, dados) VALUES (?, ?, ?)", (conversation_id, now, data)
        )

    def save_comparison(self, comparison: Round) -> None:
        """Grava a comparação ou substitui a versão anterior dela, a cada etapa concluída."""
        try:
            data = _encrypt(_redact_all(comparison.dump()))
        except pywintypes.error as exc:
            raise HistoryError(f"O Windows não conseguiu cifrar o histórico: {exc}") from exc
        now = datetime.now().isoformat(timespec="milliseconds")
        self._run(
            "INSERT INTO comparacoes (id, criada, dados) VALUES (?, ?, ?)"
            " ON CONFLICT (id) DO UPDATE SET criada = excluded.criada, dados = excluded.dados",
            (comparison.id, now, data),
        )

    def entries(self) -> list[Conversation | Round]:
        """Conversas e comparações, da mais recente para a mais antiga."""
        conversations = self.conversations()
        comparisons = self._comparisons()
        return sorted([*conversations, *comparisons], key=lambda entry: entry.updated, reverse=True)

    def _comparisons(self) -> list[Round]:
        """Soma em `unreadable`, que `conversations` zera."""
        if not self._path.exists():
            return []
        found = []
        for round_id, created, blob in self._run("SELECT id, criada, dados FROM comparacoes"):
            try:
                found.append(Round.load(_decrypt(blob), round_id, datetime.fromisoformat(created)))
            except (pywintypes.error, ValueError, KeyError, TypeError, AttributeError):
                self.unreadable += 1
        return found

    def conversations(self) -> list[Conversation]:
        """Da mais recente para a mais antiga."""
        self.unreadable = 0
        if not self._path.exists():
            return []
        found: dict[str, Conversation] = {}
        for conversation_id, created, blob in self._run(
            "SELECT conversa, criada, dados FROM turnos ORDER BY id"
        ):
            try:
                data = _decrypt(blob)
                mode = data["modo"] if data["modo"] in MODES else DEFAULT
                turn = Turn(mode, data["pergunta"], data["resposta"])
                screen_text, updated = data["tela"], datetime.fromisoformat(created)
            except (pywintypes.error, ValueError, KeyError, TypeError):
                self.unreadable += 1
                continue
            # Reinserir mantém o dicionário na ordem da última atividade.
            conversation = found.pop(conversation_id, None) or Conversation(id=conversation_id)
            conversation.turns.append(turn)
            conversation.screen_text, conversation.updated = screen_text, updated
            found[conversation_id] = conversation
        return list(reversed(found.values()))

    def delete(self, entry_id: str) -> None:
        self._run("DELETE FROM turnos WHERE conversa = ?", (entry_id,))
        self._run("DELETE FROM comparacoes WHERE id = ?", (entry_id,))

    def clear(self) -> None:
        if self._path.exists():
            self._run("DELETE FROM turnos")
            self._run("DELETE FROM comparacoes")
