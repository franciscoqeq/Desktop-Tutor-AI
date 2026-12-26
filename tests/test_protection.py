import json

import pytest
from PIL import Image

from desktop_tutor.protection import mask, redact, tree_ready
from desktop_tutor.settings import Settings


def test_mask_covers_only_the_rect():
    image = Image.new("RGB", (100, 100), "white")
    assert mask(image, (1000, 500), [(1020, 520, 1040, 540)]) == 1
    assert image.getpixel((30, 30)) == (0, 0, 0)
    assert image.getpixel((16, 16)) == (0, 0, 0)
    assert image.getpixel((50, 50)) == (255, 255, 255)


def test_mask_ignores_rect_outside_the_image():
    image = Image.new("RGB", (50, 50), "white")
    assert mask(image, (0, 0), [(200, 200, 220, 220), (-90, 0, -20, 10)]) == 0
    assert image.getextrema() == ((255, 255),) * 3


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Cartão 4111 1111 1111 1111 val", "Cartão [cartão oculto] val"),
        ("CPF 529.982.247-25", "CPF [CPF oculto]"),
        ("CPF 529.982.247-26", "CPF 529.982.247-26"),
        ("n = 1234567890123456", "n = 1234567890123456"),
        ("x² - 5x + 6 = 0; 180 km em 2 horas", "x² - 5x + 6 = 0; 180 km em 2 horas"),
        ("0000000000000000", "0000000000000000"),
    ],
)
def test_redact(text, expected):
    assert redact(text) == (expected, text != expected)


def test_settings_file(tmp_path):
    path = tmp_path / "config.json"
    assert Settings.load(path) == Settings()
    path.write_text(json.dumps({"blocked_titles": ["Meu Diário"]}), encoding="utf-8")
    assert Settings.load(path).blocked_titles == ("meu diário",)


@pytest.mark.parametrize("content", ["{", "[]", '{"blocked_titles": "x"}', '{"model": 1}'])
def test_invalid_settings_are_not_ignored(tmp_path, content):
    path = tmp_path / "config.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match="Configuração inválida"):
        Settings.load(path)


@pytest.mark.parametrize(
    ("previous", "current", "ready"),
    [
        ([], [173], False),
        ([173], [173], True),
        ([0], [0], False),
        ([0], [0, 453], False),
        ([0, 453], [0, 460], True),
        ([20], [453], False),
    ],
)
def test_browser_tree_ready(previous, current, ready):
    assert tree_ready(previous, current) is ready
