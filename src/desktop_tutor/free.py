"""IAs com plano gratuito, usadas na comparação. Todas falam o formato “chat completions” da OpenAI.

Modelos, limites e uso dos dados conferidos nas páginas oficiais em 25/12/2026. Planos grátis mudam sem
aviso; o modelo pode ser trocado em `free_models`, no config.json.
"""

from __future__ import annotations

import base64
import math
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx2 as httpx
import keyring
import keyring.errors

from .modes import DEBATE
from .outbound import ProviderError, Request
from .prompt import build_system
from .settings import Settings

_SERVICE = "desktop-tutor-ai"
_TIMEOUT = httpx.Timeout(180, connect=15)
_MAX_WAIT = 75  # segundos; esperas maiores são de limite diário
_DEFAULT_WAIT = 20  # o Groq nem sempre diz quanto esperar; três destas cobrem o limite por minuto


@dataclass(frozen=True)
class Service:
    """Um site com uma chave própria."""

    key: str
    name: str
    url: str
    key_page: str
    notice: str  # o que o serviço faz com o conteúdo; aparece na autorização


@dataclass(frozen=True)
class FreeModel:
    key: str
    name: str
    service: Service
    model: str
    sees_images: bool
    answer_options: dict = field(default_factory=dict)
    debate_options: dict = field(default_factory=dict)


GROQ = Service(
    "groq",
    "Groq",
    "https://api.groq.com/openai/v1/chat/completions",
    "https://console.groq.com/keys",
    "por padrão não guarda o conteúdo; pode registrar por até 30 dias para investigar falhas ou abuso",
)
GEMINI = Service(
    "gemini",
    "Google Gemini",
    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    "https://aistudio.google.com/apikey",
    "no plano grátis, o Google usa o conteúdo para melhorar produtos e revisores humanos podem lê-lo; "
    "não envie nada pessoal ou confidencial",
)
OPENROUTER = Service(
    "openrouter",
    "OpenRouter",
    "https://openrouter.ai/api/v1/chat/completions",
    "https://openrouter.ai/settings/keys",
    "repassa a um provedor que, no modelo grátis, pode guardar o conteúdo e treinar com ele",
)
SERVICES = {service.key: service for service in (GROQ, GEMINI, OPENROUTER)}


def _groq(tokens: int, effort: str) -> dict:
    # O plano grátis conta 8 mil tokens por minuto, somando o pedido e o máximo reservado à resposta.
    return {"max_completion_tokens": tokens, "reasoning_effort": effort, "reasoning_format": "hidden"}


FREE_MODELS = {
    model.key: model
    for model in (
        FreeModel(
            "gpt-oss", "GPT-OSS 120B", GROQ, "openai/gpt-oss-120b", False,
            _groq(4000, "medium"), _groq(3000, "medium"),
        ),
        FreeModel(
            "qwen", "Qwen 3.8 27B", GROQ, "qwen/qwen3.8-27b", True,
            _groq(4000, "medium"), _groq(3000, "medium"),
        ),
        FreeModel("gemini", "Helium", GEMINI, "gemini-helium", True),
        FreeModel("glm", "GLM 5.3", OPENROUTER, "z-ai/glm-5.3:free", False),
    )
}  # fmt: skip


class _RateLimited(ProviderError):
    def __init__(self, name: str, retry_after: str) -> None:
        try:
            self.wait = float(retry_after)
        except ValueError:
            self.wait = 0.0
        if self.wait > 60:
            when = f"em {math.ceil(self.wait / 60)} minutos"
        elif self.wait:
            when = f"em {math.ceil(self.wait)} segundos"
        else:
            when = "em um minuto; se persistir, amanhã"
        super().__init__(f"O limite grátis do {name} foi atingido. Tente de novo {when}.")


def get_key(service: Service) -> str | None:
    return keyring.get_password(_SERVICE, f"{service.key}-api-key")


def save_key(service: Service, key: str) -> None:
    keyring.set_password(_SERVICE, f"{service.key}-api-key", key)


def delete_key(service: Service) -> None:
    try:
        keyring.delete_password(_SERVICE, f"{service.key}-api-key")
    except keyring.errors.PasswordDeleteError:
        pass


def build_messages(request: Request, sees_images: bool) -> list[dict]:
    parts = []
    if request.screen_text:
        parts.append(f"<conteudo_da_tela>\n{request.screen_text}\n</conteudo_da_tela>")
    parts.append(request.prompt)
    content: str | list[dict] = "\n\n".join(parts)
    if request.image_png and sees_images:
        data = base64.standard_b64encode(request.image_png).decode("ascii")
        image = {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}}
        content = [{"type": "text", "text": content}, image]
    messages = [{"role": "system", "content": build_system(request)}]
    for turn in request.turns:
        messages.append({"role": "user", "content": turn.question})
        messages.append({"role": "assistant", "content": turn.answer})
    messages.append({"role": "user", "content": content})
    return messages


class FreeProvider:
    def __init__(
        self,
        info: FreeModel,
        settings: Settings,
        url: str | None = None,
        find_key: Callable[[Service], str | None] = get_key,
    ) -> None:
        self._info = info
        self._model = settings.free_models.get(info.key, info.model)
        self._url = url or info.service.url
        self._find_key = find_key
        label = info.name if self._model == info.model else self._model
        self.name = f"{label} ({info.service.name})"
        self.notice = info.service.notice
        self.sees_images = info.sees_images

    def answer(self, request: Request, on_text: Callable[[str], None], cancelled: threading.Event) -> None:
        service = self._info.service
        key = self._find_key(service)
        if not key:
            raise ProviderError(f"Falta a chave do {service.name}. Clique em Chaves.")
        debating = request.mode == DEBATE.key
        options = self._info.debate_options if debating else self._info.answer_options
        body = {"model": self._model, "messages": build_messages(request, self.sees_images), **options}
        try:
            text = self._post_with_patience(body, key, cancelled)
        except Exception:
            # Fechar a conexão gera erros variados; após o cancelamento, não importam.
            if cancelled.is_set():
                return
            raise
        if not cancelled.is_set():
            on_text(text)

    def _post_with_patience(self, body: dict, key: str, cancelled: threading.Event) -> str:
        """Espera o limite por minuto do plano grátis, que uma rodada de debate alcança com facilidade."""
        for _ in range(3):
            try:
                return self._post(body, key, cancelled)
            except _RateLimited as exc:
                if exc.wait > _MAX_WAIT:
                    raise
                if cancelled.wait(exc.wait + 0.5 if exc.wait else _DEFAULT_WAIT):
                    return ""
        return self._post(body, key, cancelled)

    def _post(self, body: dict, key: str, cancelled: threading.Event) -> str:
        name = self._info.service.name
        finished = threading.Event()
        with httpx.Client(timeout=_TIMEOUT) as client:

            def watch() -> None:
                while not finished.is_set():
                    if cancelled.wait(0.1):
                        client.close()
                        return

            threading.Thread(target=watch, daemon=True).start()
            try:
                response = client.post(self._url, json=body, headers={"Authorization": f"Bearer {key}"})
            except httpx.TimeoutException as exc:
                raise ProviderError(f"O {name} demorou demais para responder.") from exc
            except httpx.TransportError as exc:
                raise ProviderError(f"Sem conexão com o {name}. Verifique a internet.") from exc
            finally:
                finished.set()
        if response.status_code == 429:
            raise _RateLimited(name, response.headers.get("retry-after", ""))
        if response.status_code != 200:
            raise ProviderError(self._explain(response))
        try:
            data = response.json()
            if data.get("error"):  # o OpenRouter pode devolver erro com status 200
                raise ProviderError(f"O {name} falhou: {_message(data)}")
            choice = data["choices"][0]
            text = choice["message"].get("content") or ""
            reason = choice.get("finish_reason")
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ProviderError(f"O {name} devolveu uma resposta que o app não entendeu.") from exc
        if reason == "content_filter":
            raise ProviderError(f"O filtro de conteúdo do {name} barrou a resposta.")
        if reason == "length":
            text += "\n\n*(resposta cortada por atingir o tamanho máximo)*"
        if not text.strip():
            raise ProviderError(f"O {name} não devolveu texto.")
        return text

    def _explain(self, response: httpx.Response) -> str:
        name, status = self._info.service.name, response.status_code
        try:
            detail = _message(response.json())
        except ValueError:
            detail = ""
        if status == 401 or (status == 400 and "api key" in detail.lower()):
            return f"O {name} recusou a chave. Clique em Chaves e cole outra."
        if status == 404:
            return f"O modelo “{self._model}” não está disponível no {name}. {detail}".strip()
        if status == 413:
            return f"O conteúdo passa do limite do plano grátis do {name}. Reduza o texto da tela."
        if status >= 500:
            return f"O {name} está instável. Tente de novo em instantes."
        return f"O {name} recusou o pedido ({status}). {detail}".strip()


def _message(data: object) -> str:
    if isinstance(data, list) and data:  # o Gemini às vezes devolve o erro dentro de uma lista
        data = data[0]
    error = data.get("error") if isinstance(data, dict) else None
    message = error.get("message") if isinstance(error, dict) else error
    return str(message or "")[:400]
