import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from desktop_tutor.compare import Entry, Round, final_answer, find_consensus, report
from desktop_tutor.free import FREE_MODELS, FreeProvider
from desktop_tutor.modes import DEBATE, MODES, Turn
from desktop_tutor.outbound import ProviderError, Request
from desktop_tutor.plain_math import plain_math
from desktop_tutor.settings import Settings


@pytest.fixture
def server():
    """Servidor local que imita as IAs grátis."""
    state = {"status": 200, "headers": {}, "delay": 0}
    state["reply"] = {"choices": [{"message": {"content": "Olá"}, "finish_reason": "stop"}]}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            state["auth"] = self.headers["Authorization"]
            state["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            time.sleep(state["delay"])
            body = json.dumps(state["reply"]).encode()
            try:
                self.send_response(state["status"])
                for name, value in state["headers"].items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}/"

    def ask(key, request, cancelled=None, settings=None, find_key=lambda _service: "chave-teste"):
        received = []
        provider = FreeProvider(FREE_MODELS[key], settings or Settings(), url, find_key)
        provider.answer(request, received.append, cancelled or threading.Event())
        return "".join(received)

    state["ask"] = ask
    yield state
    httpd.shutdown()


@pytest.mark.parametrize("key", FREE_MODELS)
def test_free_provider_sends_the_same_rules_and_only_what_it_can_read(server, key):
    info = FREE_MODELS[key]
    turns = (Turn("dica", "Antes", "Pista"),)
    assert server["ask"](key, Request("Explique", "x = 1", b"png", "dica", turns)) == "Olá"
    body, messages = server["body"], server["body"]["messages"]
    assert server["auth"] == "Bearer chave-teste" and body["model"] == info.model
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert "Integridade acadêmica" in messages[0]["content"]
    assert MODES["dica"].instruction in messages[0]["content"]
    sent = json.dumps(messages[-1], ensure_ascii=False)
    assert "x = 1" in sent and "Explique" in sent
    assert ("image_url" in sent) == info.sees_images


def test_debate_round_reaches_the_provider_with_the_analyses(server):
    server["ask"]("gpt-oss", Request("a"))
    answer = server["body"]["max_completion_tokens"]
    server["ask"]("gpt-oss", Request("a", mode=DEBATE.key, analyses="posições"))
    assert server["body"]["max_completion_tokens"] < answer  # sobra espaço para as análises
    assert DEBATE.instruction in server["body"]["messages"][0]["content"]
    assert "posições" in server["body"]["messages"][-1]["content"]


def test_limit_per_minute_is_waited_out(server, monkeypatch):
    server.update(status=429, headers={"retry-after": "0.2"})
    threading.Timer(0.4, lambda: server.update(status=200, headers={})).start()
    assert server["ask"]("qwen", Request("a")) == "Olá"

    monkeypatch.setattr("desktop_tutor.free._DEFAULT_WAIT", 0.2)
    server.update(status=429, headers={})  # sem dizer quanto esperar
    threading.Timer(0.4, lambda: server.update(status=200)).start()
    assert server["ask"]("qwen", Request("a")) == "Olá"

    server.update(status=429, headers={"retry-after": "60"})
    cancelled = threading.Event()
    threading.Timer(0.5, cancelled.set).start()
    start = time.monotonic()
    assert server["ask"]("qwen", Request("a"), cancelled) == ""
    assert time.monotonic() - start < 3


@pytest.mark.parametrize(
    ("status", "reply", "headers", "message"),
    [
        (401, {"error": {"message": "bad"}}, {}, "recusou a chave"),
        (400, [{"error": {"message": "API key not valid"}}], {}, "recusou a chave"),
        (403, [{"error": {"message": "must be verified"}}], {}, "must be verified"),
        (404, {"error": {"message": "x"}}, {}, "não está disponível"),
        (413, {"error": {"message": "x"}}, {}, "Reduza o texto"),
        (429, {"error": {"message": "x"}}, {"retry-after": "900"}, "em 15 minutos"),
        (503, "fora do ar", {}, "instável"),
        (200, {"error": {"message": "provedor caiu"}}, {}, "provedor caiu"),
        (200, {"choices": []}, {}, "não entendeu"),
        (
            200,
            {"choices": [{"message": {"content": None}, "finish_reason": "stop"}]},
            {},
            "não devolveu texto",
        ),
    ],
)
def test_free_provider_errors_are_explained(server, status, reply, headers, message):
    server.update(status=status, reply=reply, headers=headers)
    with pytest.raises(ProviderError, match=message) as caught:
        server["ask"]("gemini", Request("Explique"))
    assert "chave-teste" not in str(caught.value)


def test_missing_key_sends_nothing(server):
    with pytest.raises(ProviderError, match="Falta a chave do OpenRouter"):
        server["ask"]("glm", Request("Explique"), find_key=lambda _service: None)
    assert "body" not in server


def test_cut_answer_is_marked(server):
    server["reply"]["choices"][0]["finish_reason"] = "length"
    assert "cortada" in server["ask"]("qwen", Request("Explique"))


def test_cancel_closes_the_connection(server):
    server["delay"] = 4
    cancelled = threading.Event()
    threading.Timer(0.3, cancelled.set).start()
    start = time.monotonic()
    assert server["ask"]("qwen", Request("Explique"), cancelled) == ""
    assert time.monotonic() - start < 2


def test_model_can_be_changed_but_not_to_a_paid_one(server, tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"free_models": {"glm": "outro/modelo:free"}, "compare": ["glm"]}', encoding="utf-8")
    settings = Settings.load(path)
    assert settings.compare == ("glm",)
    server["ask"]("glm", Request("a"), settings=settings)
    assert server["body"]["model"] == "outro/modelo:free"
    assert "outro/modelo:free" in FreeProvider(FREE_MODELS["glm"], settings).name
    for bad in ('{"free_models": {"glm": "outro/modelo"}}', '{"free_models": []}', '{"compare": "glm"}'):
        path.write_text(bad, encoding="utf-8")
        with pytest.raises(ValueError):
            Settings.load(path)


def stage(*replies):
    """Cada item é a resposta final e, se houver, o que a IA disse sobre MESMA CONCLUSÃO."""
    made = {}
    for i, (final, same) in enumerate(replies):
        text = f"Análise.\n**RESPOSTA FINAL:** {final}\nMESMA CONCLUSÃO: {same}"
        made[f"ia{i}"] = Entry(text, done=True)
    return made


@pytest.mark.parametrize(
    ("replies", "agreed"),
    [
        ([("alternativa A", "NÃO"), ("Letra a) 4 N", "NÃO")], True),
        ([("A", "SIM"), ("(a)", "SIM")], True),
        ([("alternativa A", "SIM"), ("alternativa B", "SIM")], False),
        ([("x = 4", "NÃO"), ("**x=4**.", "NÃO")], True),
        ([("x = 3", "NÃO"), ("x = -3", "NÃO")], False),
        ([("cresce com o log de n", "SIM"), ("O(log n)", "SIM")], True),
        ([("cresce com o log de n", "SIM"), ("O(log n)", "NÃO")], False),
        ([("a soma é 4", "NÃO"), ("alternativa A", "NÃO")], False),
        ([("alternativa A", "SIM")], False),
    ],
)
def test_consensus(replies, agreed):
    assert bool(find_consensus(stage(*replies))) == agreed


def test_no_consensus_when_someone_gives_no_final_answer():
    replies = stage(("alternativa A", "SIM"), ("alternativa A", "SIM"))
    replies["ia1"].text = "Acho que é a alternativa A."
    assert find_consensus(replies) is None


@pytest.mark.parametrize(
    ("line", "answer"),
    [
        ("RESPOSTA FINAL:\u202fF = A; B6\u2081\u2086  ", "F = A; B6₁₆"),  # escrito assim pelo GPT-OSS
        ('RESPOSTA FINAL: imprime "false" e depois "true"', 'imprime "false" e depois "true"'),
        ("**RESPOSTA FINAL: “alternativa A”**", "alternativa A"),
        ("RESPOSTA FINAL: \\(x = -3\\)", "x = -3"),
    ],
)
def test_final_answer_as_the_models_write_it(line, answer):
    assert final_answer(f"Análise.\n{line}\nMESMA CONCLUSÃO:\u202fSIM") == answer


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (r"\(F = (A\cdot B) + (A\cdot \lnot B)\)", "F = (A·B) + (A·¬B)"),
        (r"\text{Revocação} = \frac{40}{40 + 20} \approx 0{,}6667", "Revocação = 40/(40 + 20) ≈ 0,6667"),
        (r"$$T(n) = \frac{n(n+1)}{2}$$", "T(n) = (n(n+1))/2"),
        (r"\(10110110_2 = B6_{16}\), \(2^{10}\), \(\sqrt{x+1}\)", "10110110₂ = B6₁₆, 2¹⁰, √(x+1)"),
        (r'`printf("%d\n", x);` imprime', r'`printf("%d\n", x);` imprime'),
        (r"   \]", "   "),
        (r"Custa $5 e C:\temp fica igual", r"Custa $5 e C:\temp fica igual"),
    ],
)
def test_latex_becomes_text_outside_code(line, expected):
    assert plain_math(line) == expected


def finished_round():
    names = {"x": "IA X", "y": "IA Y", "z": "IA Z"}
    current = Round.start(Request("Quanto é 2x = 8?", "2x = 8", b"png", "resolucao"), names)
    assert sorted(current.numbers.values()) == [1, 2, 3]
    current.answers["x"] = Entry("## Passos\n```python\n# conta\nx = 4", done=True)
    current.answers["y"] = Entry("x = 5", done=True)
    current.answers["z"] = Entry(error="sem conexão", done=True)
    return current


def test_debate_hides_the_authors_and_leaves_out_who_failed():
    current = finished_round()
    assert current.can_debate() and current.participants() == [k for k in current.answers if k != "z"]
    request = current.debate_request()
    assert (request.question, request.screen_text, request.image_png) == (
        "Quanto é 2x = 8?",
        "2x = 8",
        b"png",
    )
    assert request.mode == DEBATE.key and "x = 4" in request.analyses and "x = 5" in request.analyses
    assert not any(name in request.analyses for name in ("IA X", "IA Y", "IA Z"))
    assert f'numero="{current.numbers["z"]}"' not in request.analyses
    current.request = None
    assert not current.can_debate()


def test_later_rounds_carry_the_history_and_a_failed_round_is_skipped():
    current = finished_round()
    first = stage(("alternativa A", "NÃO"), ("alternativa B", "NÃO"))
    current.debate.append({"x": first["ia0"], "y": first["ia1"]})
    current.debate.append({"x": Entry(error="limite", done=True), "y": Entry(error="limite", done=True)})
    text = current.debate_request().analyses
    assert (
        f"{current.numbers['x']} = alternativa A" in text
        and f"{current.numbers['y']} = alternativa B" in text
    )
    assert "ninguém respondeu" in text and "Análise." in text
    assert "Sem consenso após 2 rodadas" in report(current)


def test_long_answers_are_shortened_in_the_middle():
    current = finished_round()
    current.answers["x"].text = "INICIO" + "a" * 50_000 + "FIM"
    text = current.debate_request().analyses
    assert len(text) < 11_000 and "INICIO" in text and "FIM" in text and "trecho cortado" in text


def test_report_shows_who_changed_and_isolates_open_code():
    current = finished_round()
    for finals in (("alternativa A", "alternativa B"), ("alternativa A", "alternativa A")):
        made = stage(*((final, "NÃO") for final in finals))
        current.debate.append({"x": made["ia0"], "y": made["ia1"]})
    assert current.consensus() and not current.can_debate()
    text = report(current)
    assert "Consenso na rodada 2" in text and "não é prova" in text
    assert "**IA Y**: alternativa B → alternativa A" in text
    assert "\n#### Passos" in text and "\n# conta" in text
    assert text.count("```") == 2 and "sem conexão" in text
