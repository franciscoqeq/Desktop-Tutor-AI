"""Comparação entre IAs, sem interface: respostas independentes, debate em rodadas e busca de consenso."""

from __future__ import annotations

import random
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime

from .modes import DEBATE, DEFAULT, MODES
from .outbound import Request
from .plain_math import plain_math

ROUNDS = 3  # rodadas por autorização
# Somadas, as respostas precisam caber no limite por minuto do Groq grátis.
_ANALYSES_CHARS = 10_000

_MARKS = r"[ \t*_#>-]*"
_FINAL = re.compile(
    rf"^{_MARKS}RESPOSTA FINAL[ \t*_]*:[ \t*_]*(\S.*?)[ \t*_]*$", re.IGNORECASE | re.MULTILINE
)
_SAME = re.compile(
    rf"^{_MARKS}MESMA CONCLUS[ÃA]O[ \t*_]*:[ \t*_]*(SIM|N[ÃA]O)\b", re.IGNORECASE | re.MULTILINE
)
_OPTION = re.compile(
    r"^(?:a\s+)?(?:alternativa|letra|op[çc][ãa]o|item)\s*[:(]?\s*([a-e])\b|^\(?([a-e])\)?[.:)]?(?:$|(?<=[.:)])\s)",
    re.IGNORECASE,
)


@dataclass
class Entry:
    """O que uma IA devolveu em uma etapa."""

    text: str = ""
    error: str = ""
    done: bool = False


Stage = dict[str, Entry]  # chave da IA -> o que ela devolveu


@dataclass
class Round:
    request: Request | None  # None depois que a captura é encerrada
    names: dict[str, str]  # chave da IA -> nome exibido
    # Números, e não letras: “resposta B” se confundia com a alternativa B da questão.
    numbers: dict[str, int]
    answers: Stage = field(default_factory=dict)
    debate: list[Stage] = field(default_factory=list)
    original: Request | None = None  # o pedido sem a imagem, para o histórico
    had_image: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    updated: datetime | None = None  # só nas que vêm do histórico

    @classmethod
    def start(cls, request: Request, names: Mapping[str, str]) -> Round:
        order = random.sample(list(names), len(names))  # a ordem não pode revelar a autoria
        numbers = {key: i for i, key in enumerate(order, 1)}
        answers = {key: Entry() for key in order}
        original = replace(request, image_png=None)
        return cls(request, dict(names), numbers, answers, [], original, bool(request.image_png))

    def dump(self) -> dict:
        """Conteúdo para o histórico, só com texto."""

        def pack(stage: Stage) -> dict:
            return {key: {"texto": entry.text, "erro": entry.error} for key, entry in stage.items()}

        return {
            "modo": self.original.mode,
            "pergunta": self.original.question,
            "tela": self.original.screen_text,
            "imagem": self.had_image,
            "nomes": self.names,
            "numeros": self.numbers,
            "respostas": pack(self.answers),
            "debate": [pack(stage) for stage in self.debate],
        }

    @classmethod
    def load(cls, data: dict, round_id: str, updated: datetime) -> Round:
        """Se havia imagem, ela não foi guardada, e o debate não pode continuar sem ela."""

        def unpack(stage: dict) -> Stage:
            return {key: Entry(str(e["texto"]), str(e["erro"]), done=True) for key, e in stage.items()}

        mode = data["modo"] if data["modo"] in MODES else DEFAULT
        original = Request(data["pergunta"], data["tela"], mode=mode)
        answers, debate = unpack(data["respostas"]), [unpack(stage) for stage in data["debate"]]
        names = {key: str(data["nomes"][key]) for key in answers}
        numbers = {key: int(data["numeros"][key]) for key in answers}
        had_image = bool(data["imagem"])
        request = None if had_image else original
        return cls(request, names, numbers, answers, debate, original, had_image, round_id, updated)

    def _positions(self) -> Stage:
        """A última etapa em que pelo menos duas IAs responderam."""
        for stage in [*reversed(self.debate), self.answers]:
            replied = {key: entry for key, entry in stage.items() if entry.text.strip()}
            if len(replied) >= 2:
                return replied
        return {}

    def participants(self) -> list[str]:
        return list(self._positions())

    def consensus(self) -> str | None:
        return find_consensus(self.debate[-1]) if self.debate else None

    def can_debate(self) -> bool:
        finished = all(entry.done for stage in [self.answers, *self.debate] for entry in stage.values())
        return self.request is not None and finished and bool(self._positions()) and not self.consensus()

    def debate_request(self) -> Request:
        """A mesma pergunta e tela, com as posições atuais identificadas só pelo número."""
        positions = self._positions()
        limit = _ANALYSES_CHARS // len(positions)
        parts = []
        if self.debate:
            parts.append("Conclusões até agora:")
            for i, stage in enumerate(self.debate, 1):
                found = [
                    f"{self.numbers[k]} = {final_answer(e.text) or '?'}" for k, e in stage.items() if e.text
                ]
                parts.append(f"Rodada {i}: {'; '.join(found) or 'ninguém respondeu'}")
        for key, entry in positions.items():
            parts.append(
                f'<resposta numero="{self.numbers[key]}">\n{_shorten(entry.text, limit)}\n</resposta>'
            )
        request = self.request
        return Request(
            request.question, request.screen_text, request.image_png, DEBATE.key, analyses="\n\n".join(parts)
        )


def _shorten(text: str, limit: int) -> str:
    """Corta o meio: o começo traz o raciocínio e o fim, a conclusão."""
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n[... trecho cortado ...]\n{text[-half:]}"


def _common_spaces(text: str) -> str:
    return re.sub("[\u00a0\u2007\u2009\u202f]", " ", text)  # algumas IAs usam espaços especiais


def final_answer(text: str) -> str | None:
    found = _FINAL.findall(_common_spaces(text))
    if not found:
        return None
    answer = plain_math(found[-1])
    quoted = re.fullmatch(r"[“\"]([^“”\"]+)[”\"]\.?", answer)
    return quoted[1] if quoted else answer


def _option(answer: str) -> str | None:
    match = _OPTION.search(answer)
    return (match[1] or match[2]).upper() if match else None


def _plain(answer: str) -> str:
    return re.sub(r"[\s*_`$]+", "", answer).rstrip(".").casefold()


def find_consensus(stage: Stage) -> str | None:
    """A resposta em comum, ou None. Na dúvida, não há consenso."""
    texts = [entry.text for entry in stage.values() if entry.text.strip()]
    finals = [final_answer(text) for text in texts]
    if len(texts) < 2 or None in finals:
        return None
    options = {_option(answer) for answer in finals}
    if len(options - {None}) > 1:
        return None
    if None not in options or len({_plain(answer) for answer in finals}) == 1:
        return finals[0]
    # Em resposta aberta o texto varia. Se cada conclusão é igual a todas as recebidas, são todas iguais.
    same = [_SAME.findall(_common_spaces(text)) for text in texts]
    return finals[0] if all(found and found[-1].upper() == "SIM" for found in same) else None


def _tidy(text: str) -> str:
    """Títulos menores que o nome da IA, fórmulas em texto e código cortado fechado."""
    lines, in_code = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_code = not in_code
        elif not in_code:
            line = plain_math(re.sub(r"^#{1,6} ", "#### ", line))
            if re.match(rf"{_MARKS}MESMA CONCLUS", line, re.IGNORECASE):
                line = "\n" + line  # em Markdown, linhas seguidas viram uma só
        lines.append(line)
    return "\n".join([*lines, "```"] if in_code else lines)


def _show(entry: Entry) -> str:
    if entry.text.strip():
        return _tidy(entry.text)
    return f"*{entry.error or 'Não respondeu.'}*" if entry.done else "*Pensando…*"


def _summary(current: Round) -> str:
    count = len(current.debate)
    running = not all(entry.done for entry in current.debate[-1].values())
    answer = current.consensus()
    if running:
        lines = [f"### Debate: rodada {count}\n", "*Os planos grátis podem exigir um minuto de espera.*\n"]
    elif answer:
        lines = [f"### Consenso na rodada {count}\n", f"**{answer}**\n"]
    else:
        lines = [f"### Sem consenso após {count} rodada{'s' if count > 1 else ''}\n"]
    for key, name in current.names.items():
        path = [final_answer(stage[key].text) or "?" for stage in current.debate if key in stage]
        if path:
            lines.append(f"- **{name}**: {' → '.join(path)}")
    if answer and not running:
        lines.append("\n*Consenso não é prova: as IAs podem errar juntas. Confira com o gabarito.*")
    elif not running:
        lines.append("\n*Compare o passo em que elas se separam ou clique em Debater para mais rodadas.*")
    return "\n".join(lines)


def report(current: Round) -> str:
    """Markdown exibido na aba Comparar, do mais recente para o mais antigo."""
    blocks = [_summary(current)] if current.debate else []
    for i in range(len(current.debate), 0, -1):
        for key, entry in current.debate[i - 1].items():
            blocks.append(f"### Rodada {i}: {current.names[key]}\n\n{_show(entry)}")
    for key, entry in current.answers.items():
        blocks.append(f"### Resposta {current.numbers[key]}: {current.names[key]}\n\n{_show(entry)}")
    return "\n\n---\n\n".join(blocks)
