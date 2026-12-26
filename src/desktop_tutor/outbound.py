"""Único caminho de saída de dados da máquina.

Nenhum outro módulo chama um provedor. A autorização vale para um conteúdo exato, um destino e uma única
vez; a do debate vale para um número fixo de rodadas com a mesma pergunta e a mesma tela.
"""

from __future__ import annotations

import hashlib
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol

from .modes import DEBATE, DEFAULT, Turn


class NotAuthorized(RuntimeError):
    """Tentativa de envio sem autorização do usuário para este conteúdo e destino."""


class ProviderError(RuntimeError):
    """Falha do provedor; a mensagem é exibida ao usuário."""


@dataclass(frozen=True)
class Request:
    question: str
    screen_text: str = ""
    image_png: bytes | None = None
    mode: str = DEFAULT
    turns: tuple[Turn, ...] = ()  # respostas anteriores, reenviadas a cada pergunta
    analyses: str = ""  # só no debate: o que as IAs escreveram na etapa anterior

    @property
    def prompt(self) -> str:
        return f"{self.question}\n\n{self.analyses}" if self.analyses else self.question

    def digest(self) -> str:
        """Identifica o que é do usuário: modo, pergunta, tela, imagem e conversa."""
        sha = hashlib.sha256()
        parts = [self.mode.encode(), self.question.encode(), self.screen_text.encode(), self.image_png or b""]
        for turn in self.turns:
            parts += [turn.mode.encode(), turn.question.encode(), turn.answer.encode()]
        for part in parts:
            sha.update(len(part).to_bytes(8, "big"))
            sha.update(part)
        return sha.hexdigest()


class Provider(Protocol):
    name: str
    notice: str  # o que o serviço faz com os dados; aparece na autorização
    sees_images: bool  # se não, a imagem não é enviada a ele

    def answer(
        self, request: Request, on_text: Callable[[str], None], cancelled: threading.Event
    ) -> None: ...


MAIN = "claude"


class Outbound:
    """`provider` responde às perguntas; `others` só participam da comparação."""

    def __init__(self, provider: Provider, others: Mapping[str, Provider] | None = None) -> None:
        self.providers: dict[str, Provider] = {MAIN: provider, **(others or {})}
        self._approved: Counter[tuple[str, str, str]] = Counter()
        self._lock = threading.Lock()

    @staticmethod
    def _permission(request: Request, to: str) -> tuple[str, str, str]:
        # No debate, as análises mudam a cada rodada e são escritas pelas próprias IAs autorizadas.
        # Em qualquer outro pedido elas entram na conta, para que nada saia sem ter sido mostrado.
        analyses = "" if request.mode == DEBATE.key else request.analyses
        return to, request.digest(), analyses

    def approve(self, request: Request, to: Iterable[str] = (MAIN,), rounds: int = 1) -> None:
        """Chamar somente em resposta direta ao clique do usuário em autorizar.

        `rounds` maior que 1 só vale para o debate, com a mesma pergunta e a mesma tela.
        """
        if rounds > 1 and request.mode != DEBATE.key:
            raise ValueError("só o debate pode ser autorizado por várias rodadas")
        with self._lock:
            for key in to:
                self._approved[self._permission(request, key)] = rounds

    def revoke(self, request: Request) -> None:
        """Cancela o que restou da autorização deste conteúdo."""
        with self._lock:
            for key in self.providers:
                self._approved.pop(self._permission(request, key), None)

    def send(
        self, request: Request, on_text: Callable[[str], None], cancelled: threading.Event, to: str = MAIN
    ) -> None:
        permission = self._permission(request, to)
        with self._lock:
            if self._approved[permission] < 1:
                raise NotAuthorized("Este conteúdo não foi autorizado para envio.")
            self._approved[permission] -= 1
        self.providers[to].answer(request, on_text, cancelled)
