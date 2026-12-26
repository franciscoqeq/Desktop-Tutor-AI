import difflib
import re

import pytest
from PIL import Image, ImageDraw, ImageFont
from questoes import QUESTOES

from desktop_tutor import ocr
from desktop_tutor.ocr import Fragment, layout

CODE = """def fatorial(n):
    if n <= 1:
        return 1
    return n * fatorial(n - 1)

print(fatorial(5))"""
SQL = """SELECT c.nome, COUNT(p.id) AS total
FROM clientes c
LEFT JOIN pedidos p ON p.cliente_id = c.id
WHERE c.ativo = 1
GROUP BY c.nome
HAVING COUNT(p.id) > 3;"""
TEXT = """Questão 3. Um automóvel percorre 180 km em 2 horas.
Qual é a velocidade média, em km/h? Justifique a sua
resolução e apresente o raciocínio passo a passo."""
MATH = """Resolva: x² - 5x + 6 = 0
√(16) + 2³ ≤ 12"""


def render(text, font="segoeui.ttf", dark=False, size=(760, 240)):
    image = Image.new("RGB", size, "#1e1e1e" if dark else "white")
    fill = "#d4d4d4" if dark else "#111111"
    ImageDraw.Draw(image).multiline_text((16, 16), text, fill, ImageFont.truetype(font, 16), spacing=6)
    return image


def similarity(a, b):
    a, b = (re.sub(r"\s+", " ", t).strip() for t in (a, b))
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


@pytest.mark.parametrize(
    ("text", "font", "dark"),
    [(TEXT, "segoeui.ttf", False), (SQL, "consola.ttf", True), (MATH, "segoeui.ttf", False)],
    ids=["portugues", "sql", "matematica"],
)
def test_reads_study_content(text, font, dark):
    assert similarity(ocr.read(render(text, font, dark)), text) >= 0.95


def test_python_keeps_indentation_and_blank_line():
    assert ocr.read(render(CODE, "consola.ttf", True)) == CODE


@pytest.mark.parametrize("dark", [False, True], ids=["claro", "escuro"])
@pytest.mark.parametrize("questao", QUESTOES, ids=lambda q: q.id)
def test_reads_computing_questions(questao, dark):
    lines = questao.enunciado.split("\n")
    image = Image.new("RGB", (860, 300), "#1e1e1e" if dark else "white")
    draw = ImageDraw.Draw(image)
    fonts = {False: ImageFont.truetype("segoeui.ttf", 17), True: ImageFont.truetype("consola.ttf", 16)}
    for index, line in enumerate(lines):
        code = line.startswith("|")
        fill = "#d4d4d4" if dark else "#111111"
        draw.text((16, 16 + 25 * index), line.removeprefix("|"), fill, fonts[code])
    expected = [line.removeprefix("|") for line in lines]
    result = ocr.read(image).split("\n")
    joined = ("".join("".join(text).split()) for text in (expected, result))
    assert difflib.SequenceMatcher(None, *joined, autojunk=False).ratio() >= 0.95
    assert [len(x) - len(x.lstrip()) for x in result] == [len(x) - len(x.lstrip()) for x in expected]


def test_card_leaves_text_and_image():
    image = render("Pagamento\n4111 1111 1111 1111\nQuestão 3")
    first = ocr.read(image)
    assert "4111" not in first and "Questão 3" in first
    assert "1111" not in ocr.read(image)


def test_blank_image():
    assert ocr.read(Image.new("RGB", (300, 200), "white")) == ""


def test_proportional_text_is_not_indented():
    rows = [Fragment("iiiiiiii", 40, 0, 72, 10), Fragment("MMMMMMMM", 0, 20, 120, 30)]
    assert layout(rows) == "iiiiiiii\nMMMMMMMM"
