"""Provedor Claude, pela API da Anthropic."""

from __future__ import annotations

import base64
import threading
from collections.abc import Callable
from contextlib import contextmanager

import anthropic
import keyring
import keyring.errors

from .outbound import ProviderError, Request
from .prompt import build_system
from .settings import Settings

_KEYRING = ("desktop-tutor-ai", "anthropic-api-key")
_MAX_TOKENS = 32000


def save_api_key(key: str) -> None:
    keyring.set_password(*_KEYRING, key)


def delete_api_key() -> None:
    try:
        keyring.delete_password(*_KEYRING)
    except keyring.errors.PasswordDeleteError:
        pass


def build_messages(request: Request) -> list[dict]:
    """A tela entra uma vez, antes da primeira pergunta; as respostas anteriores vão só como texto."""
    screen: list[dict] = []
    if request.image_png:
        data = base64.standard_b64encode(request.image_png).decode("ascii")
        source = {"type": "base64", "media_type": "image/png", "data": data}
        screen.append({"type": "image", "source": source})
    if request.screen_text:
        text = f"<conteudo_da_tela>\n{request.screen_text}\n</conteudo_da_tela>"
        screen.append({"type": "text", "text": text})
    messages: list[dict] = []
    for turn in request.turns:
        messages.append({"role": "user", "content": [{"type": "text", "text": turn.question}]})
        messages.append({"role": "assistant", "content": [{"type": "text", "text": turn.answer}]})
    messages.append({"role": "user", "content": [{"type": "text", "text": request.prompt}]})
    messages[0]["content"] = screen + messages[0]["content"]
    return messages


@contextmanager
def _close_on_cancel(stream, cancelled: threading.Event):
    """Encerra a conexão assim que o usuário cancela, mesmo antes de chegar texto."""
    finished = threading.Event()

    def watch() -> None:
        while not finished.is_set():
            if cancelled.wait(0.1):
                stream.close()
                return

    threading.Thread(target=watch, daemon=True).start()
    try:
        yield
    finally:
        finished.set()


class ClaudeProvider:
    name = "Claude (API da Anthropic)"
    notice = "o modelo padrão exige que os dados fiquem retidos por 30 dias; uso pago"
    sees_images = True

    def __init__(
        self, settings: Settings, client_factory: Callable[[], anthropic.Anthropic] | None = None
    ) -> None:
        self._settings = settings
        self._client_factory = client_factory or self._default_client

    @staticmethod
    def _default_client() -> anthropic.Anthropic:
        # Sem chave salva pelo app, o SDK procura ANTHROPIC_API_KEY ou o login de `ant auth login`.
        key = keyring.get_password(*_KEYRING)
        return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()

    def answer(self, request: Request, on_text: Callable[[str], None], cancelled: threading.Event) -> None:
        try:
            self._stream(request, on_text, cancelled)
        except Exception:
            # Fechar a conexão no meio da leitura gera erros variados; após o cancelamento, não importam.
            if not cancelled.is_set():
                raise

    def _stream(self, request: Request, on_text: Callable[[str], None], cancelled: threading.Event) -> None:
        try:
            with (
                self._client_factory() as client,
                client.beta.messages.stream(
                    model=self._settings.model,
                    max_tokens=_MAX_TOKENS,
                    system=build_system(request),
                    thinking={"type": "adaptive"},
                    output_config={"effort": self._settings.effort},
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                    messages=build_messages(request),
                ) as stream,
                _close_on_cancel(stream, cancelled),
            ):
                for text in stream.text_stream:
                    if cancelled.is_set():
                        return
                    on_text(text)
                if cancelled.is_set():
                    return
                reason = stream.get_final_message().stop_reason
        except anthropic.AuthenticationError as exc:
            raise ProviderError("A credencial do Claude foi recusada. Configure a chave novamente.") from exc
        except anthropic.PermissionDeniedError as exc:
            raise ProviderError("Esta conta não tem permissão para usar o modelo configurado.") from exc
        except anthropic.NotFoundError as exc:
            raise ProviderError(f"O modelo “{self._settings.model}” não foi encontrado.") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderError("O limite de uso foi atingido. Tente de novo em alguns minutos.") from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code >= 500:
                message = "O serviço do Claude está instável. Tente de novo em instantes."
            else:
                message = f"O Claude recusou o pedido: {exc.message}"
            raise ProviderError(message) from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError("Sem conexão com o Claude. Verifique a internet.") from exc
        except anthropic.AnthropicError as exc:
            raise ProviderError(f"Falha ao falar com o Claude: {exc}") from exc
        except TypeError as exc:
            # Sem nenhuma credencial, o SDK lança TypeError antes de fazer o pedido.
            if "authentication method" not in str(exc):
                raise
            raise ProviderError("Nenhuma credencial do Claude foi encontrada. Configure a chave.") from exc
        if reason == "refusal":
            raise ProviderError("O Claude não pôde responder a este conteúdo. Desconsidere o trecho exibido.")
        if reason == "max_tokens":
            on_text("\n\n*(resposta interrompida por atingir o tamanho máximo)*")
