import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import anthropic
import pytest

from desktop_tutor.claude import ClaudeProvider
from desktop_tutor.modes import DEBATE, MODES, Turn
from desktop_tutor.outbound import NotAuthorized, Outbound, ProviderError, Request
from desktop_tutor.settings import Settings


class Recorder:
    name = "falso"
    notice = "não guarda nada"
    sees_images = True

    def __init__(self):
        self.sent = []

    def answer(self, request, on_text, cancelled):
        self.sent.append(request)


def test_nothing_leaves_without_approval():
    provider = Recorder()
    gate = Outbound(provider)
    request = Request("Por quê?", "x = 1")
    with pytest.raises(NotAuthorized):
        gate.send(request, print, threading.Event())
    gate.approve(request)
    for other in (
        Request("Por quê?", "x = 2"),
        Request("Por quê?", "x = 1", b"png"),
        Request("Por quê?", "x = 1", mode="resolucao"),
        Request("Por quê?", "x = 1", turns=(Turn("dica", "a", "b"),)),
    ):
        with pytest.raises(NotAuthorized):
            gate.send(other, print, threading.Event())
    assert provider.sent == []
    gate.send(request, print, threading.Event())
    with pytest.raises(NotAuthorized):
        gate.send(request, print, threading.Event())
    assert provider.sent == [request]


def test_approval_is_valid_only_for_the_chosen_destinations():
    claude, chosen, other = Recorder(), Recorder(), Recorder()
    gate = Outbound(claude, {"a": chosen, "b": other})
    request = Request("Por quê?")
    gate.approve(request, ["a"])
    for destination in ("claude", "b"):
        with pytest.raises(NotAuthorized):
            gate.send(request, print, threading.Event(), destination)
    gate.send(request, print, threading.Event(), "a")
    with pytest.raises(NotAuthorized):
        gate.send(request, print, threading.Event(), "a")
    assert (claude.sent, chosen.sent, other.sent) == ([], [request], [])


def test_debate_approval_covers_only_its_rounds_and_its_screen():
    first, second = Recorder(), Recorder()
    gate = Outbound(Recorder(), {"a": first, "b": second})

    def step(analyses, screen="x = 1", mode=DEBATE.key):
        return Request("Por quê?", screen, mode=mode, analyses=analyses)

    def refused(request, to="a"):
        with pytest.raises(NotAuthorized):
            gate.send(request, print, threading.Event(), to)

    gate.approve(step("1"), ["a"], rounds=2)
    refused(step("1"), "b")
    refused(step("1", "x = 2"))
    refused(step("1", mode="professor"))
    gate.send(step("1"), print, threading.Event(), "a")
    gate.send(step("2"), print, threading.Event(), "a")
    refused(step("3"))

    gate.approve(step("1"), ["a", "b"], rounds=3)
    gate.revoke(step("2"))
    refused(step("1"))
    refused(step("1"), "b")
    assert [r.analyses for r in first.sent] == ["1", "2"] and second.sent == []

    with pytest.raises(ValueError):
        gate.approve(Request("Por quê?"), rounds=2)
    gate.approve(step("1", mode="professor"), ["a"])
    refused(step("outro", mode="professor"))  # fora do debate, tudo precisa ter sido mostrado


@pytest.fixture
def api():
    """Servidor local que imita a API; `state` define a resposta e guarda o pedido."""
    state = {"stop": "end_turn", "status": 200, "delay": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            state["headers"] = dict(self.headers)
            state["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(state["status"])
            if state["status"] != 200:
                body = json.dumps({"type": "error", "error": {"type": "x", "message": "falhou"}}).encode()
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            message = {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "content": [],
                "model": "m",
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 1, "output_tokens": 1},
            }
            self.event("message_start", message=message)
            self.wfile.flush()
            time.sleep(state["delay"])
            try:
                self.event("content_block_start", index=0, content_block={"type": "text", "text": ""})
                for piece in ("Olá, ", "estudante"):
                    self.event("content_block_delta", index=0, delta={"type": "text_delta", "text": piece})
                self.event("content_block_stop", index=0)
                delta = {"stop_reason": state["stop"], "stop_sequence": None}
                self.event("message_delta", delta=delta, usage={"output_tokens": 5})
                self.event("message_stop")
            except OSError:
                pass

        def event(self, kind, **data):
            self.wfile.write(f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    state["provider"] = ClaudeProvider(
        Settings(), lambda: anthropic.Anthropic(api_key="teste", base_url=url, max_retries=0)
    )
    yield state
    server.shutdown()


def test_claude_request_and_streaming(api):
    received = []
    api["provider"].answer(Request("Explique", "x = 1", b"png"), received.append, threading.Event())
    assert "".join(received) == "Olá, estudante"
    body = api["body"]
    assert body["model"] == "claude-opus-5-6"
    assert body["stream"] is True and body["fallbacks"] == "default"
    assert [part["type"] for part in body["messages"][0]["content"]] == ["image", "text", "text"]
    headers = {key.lower(): value for key, value in api["headers"].items()}
    assert "server-side-fallback-2026-07-01" in headers["anthropic-beta"]


def test_text_only_request_has_no_image(api):
    api["provider"].answer(Request("Explique", "x = 1"), lambda _: None, threading.Event())
    assert "image" not in json.dumps(api["body"]["messages"])


@pytest.mark.parametrize(
    ("status", "message"),
    [(401, "credencial"), (404, "não foi encontrado"), (429, "limite"), (500, "instável"), (400, "falhou")],
)
def test_api_errors_are_explained(api, status, message):
    api["status"] = status
    with pytest.raises(ProviderError, match=message):
        api["provider"].answer(Request("Explique"), print, threading.Event())


def test_refusal_is_reported(api):
    api["stop"] = "refusal"
    with pytest.raises(ProviderError, match="não pôde responder"):
        api["provider"].answer(Request("Explique"), lambda _: None, threading.Event())


def test_missing_credentials(monkeypatch, tmp_path):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    for name in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setattr("keyring.get_password", lambda *_: None)
    with pytest.raises(ProviderError, match="Nenhuma credencial"):
        ClaudeProvider(Settings()).answer(Request("Explique"), print, threading.Event())


def test_cancel_before_first_text_returns_quickly(api):
    api["delay"] = 5
    cancelled = threading.Event()
    threading.Timer(0.5, cancelled.set).start()
    received = []
    start = time.monotonic()
    api["provider"].answer(Request("Explique"), received.append, cancelled)
    assert time.monotonic() - start < 2
    assert received == []


@pytest.mark.parametrize("key", MODES)
def test_each_mode_sends_its_instruction_and_the_integrity_rules(api, key):
    api["provider"].answer(Request("Vai", "x = 1", mode=key), lambda _: None, threading.Event())
    system = api["body"]["system"]
    assert MODES[key].instruction in system and "Integridade acadêmica" in system
    assert sum(mode.instruction in system for mode in MODES.values()) == 1


def test_previous_turns_are_sent_once_with_the_screen_first(api):
    turns = (Turn("dica", "Primeira", "Olhe o x"), Turn("dica", "Próxima", "Divida"))
    request = Request("E agora?", "2x = 8", b"png", "resolucao", turns)
    api["provider"].answer(request, lambda _: None, threading.Event())
    messages = api["body"]["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant", "user"]
    assert [part["type"] for part in messages[0]["content"]] == ["image", "text", "text"]
    assert json.dumps(messages).count("2x = 8") == 1
    assert messages[-1]["content"] == [{"type": "text", "text": "E agora?"}]
