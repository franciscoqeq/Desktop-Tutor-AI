import json
import sqlite3
from contextlib import closing

import pytest

from desktop_tutor.compare import Entry, Round
from desktop_tutor.history import History, HistoryError
from desktop_tutor.hotkey import HotkeyError, parse
from desktop_tutor.modes import Turn
from desktop_tutor.outbound import Request
from desktop_tutor.settings import Settings, save


def test_conversations_are_grouped_and_ordered(tmp_path):
    history = History(tmp_path / "sub" / "h.db")
    assert history.conversations() == []
    assert not (tmp_path / "sub").exists()  # consultar não cria nada em disco
    history.add("a", "x = 1", Turn("dica", "Primeira?", "Olhe o x"))
    history.add("b", "", Turn("resumo", "Outra?", "Resumo"))
    history.add("a", "x = 1", Turn("resolucao", "Segunda?", "x vale 1"))
    first, second = history.conversations()
    assert (first.id, second.id) == ("a", "b")
    assert [t.question for t in first.turns] == ["Primeira?", "Segunda?"]
    assert first.screen_text == "x = 1"
    history.delete("a")
    assert [c.id for c in history.conversations()] == ["b"]
    history.clear()
    assert history.conversations() == []


def test_file_has_no_readable_text(tmp_path):
    path = tmp_path / "h.db"
    History(path).add("a", "MARCADOR-TELA", Turn("dica", "MARCADOR-PERGUNTA", "MARCADOR-RESPOSTA"))
    assert b"MARCADOR" not in path.read_bytes()
    assert [p.name for p in tmp_path.iterdir()] == ["h.db"]


def test_cards_and_cpfs_are_not_stored(tmp_path):
    history = History(tmp_path / "h.db")
    history.add("a", "4111 1111 1111 1111", Turn("dica", "CPF 529.982.247-25", "ok"))
    (conversation,) = history.conversations()
    assert conversation.screen_text == "[cartão oculto]"
    assert conversation.turns[0].question == "CPF [CPF oculto]"


def test_unreadable_rows_are_counted_and_do_not_hide_the_rest(tmp_path):
    path = tmp_path / "h.db"
    history = History(path)
    history.add("a", "", Turn("dica", "Boa", "ok"))
    history.add("b", "", Turn("dica", "Ruim", "ok"))
    with closing(sqlite3.connect(path, autocommit=True)) as db:
        db.execute("UPDATE turnos SET dados = X'00112233' WHERE conversa = 'b'")
    assert [c.id for c in history.conversations()] == ["a"]
    assert history.unreadable == 1


def test_plain_text_from_the_first_version_is_encrypted(tmp_path):
    path = tmp_path / "h.db"
    with closing(sqlite3.connect(path, autocommit=True)) as db:
        db.execute(
            "CREATE TABLE duvidas (id INTEGER PRIMARY KEY AUTOINCREMENT, criada TEXT NOT NULL,"
            " pergunta TEXT NOT NULL, tela TEXT NOT NULL, resposta TEXT NOT NULL)"
        )
        row = ("2026-12-25T18:00:00", "MARCADOR-P", "MARCADOR-T " * 900, "MARCADOR-R")
        db.execute("INSERT INTO duvidas (criada, pergunta, tela, resposta) VALUES (?, ?, ?, ?)", row)
    assert b"MARCADOR" in path.read_bytes()
    (conversation,) = History(path).conversations()
    assert conversation.turns == [Turn("professor", "MARCADOR-P", "MARCADOR-R")]
    assert conversation.updated.hour == 18
    assert b"MARCADOR" not in path.read_bytes()


def test_corrupted_file_is_reported(tmp_path):
    path = tmp_path / "h.db"
    path.write_bytes(b"isto nao e um banco" * 100)
    with pytest.raises(HistoryError) as error:
        History(path).conversations()
    assert isinstance(error.value.__cause__, sqlite3.Error)


def test_save_preserves_other_settings(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"blocked_titles": ["meu banco"], "extra": 1}), encoding="utf-8")
    save(path, hotkey="Ctrl+Alt+K", save_history=False)
    loaded = Settings.load(path)
    assert (loaded.hotkey, loaded.save_history) == ("Ctrl+Alt+K", False)
    assert loaded.blocked_titles == ("meu banco",)
    assert json.loads(path.read_text(encoding="utf-8"))["extra"] == 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Ctrl+Shift+F9", (6, 0x78)),
        ("Ctrl+Alt+K", (3, 0x4B)),
        ("Alt+Shift+Space", (5, 0x20)),
        ("Ctrl+F1", (2, 0x70)),
    ],
)
def test_parse_hotkey(text, expected):
    assert parse(text) == expected


@pytest.mark.parametrize(
    "text", ["", "K", "F5", "Ctrl+C", "Shift+F5", "Alt+F4", "Ctrl+Alt+Esc", "Ctrl+Ctrl+K", "Meta+Shift+S"]
)
def test_hotkeys_that_would_steal_common_keys_are_refused(text):
    with pytest.raises(HotkeyError):
        parse(text)


def comparison(question="Quanto é x?", screen="2x = 8", image=None):
    made = Round.start(Request(question, screen, image, "dica"), {"a": "IA A", "b": "IA B"})
    made.answers["a"] = Entry("x = 4", done=True)
    made.answers["b"] = Entry("x = 5", done=True)
    return made


def test_comparison_and_debate_come_back_as_they_were(tmp_path):
    history = History(tmp_path / "h.db")
    made = comparison()
    history.save_comparison(made)
    made.debate.append({"a": Entry("RESPOSTA FINAL: 4", done=True), "b": Entry(error="limite", done=True)})
    history.save_comparison(made)
    (saved,) = history.entries()  # a segunda gravação substitui a primeira
    assert (saved.id, saved.names, saved.numbers) == (made.id, made.names, made.numbers)
    assert (saved.answers, saved.debate, saved.original) == (made.answers, made.debate, made.original)
    assert list(saved.answers) == list(made.answers) and saved.can_debate()
    history.delete(made.id)
    assert history.entries() == []


def test_comparison_is_encrypted_redacted_and_has_no_image(tmp_path):
    path = tmp_path / "h.db"
    history = History(path)
    made = comparison("MARCADOR 529.982.247-25", "MARCADOR 4111 1111 1111 1111", b"MARCADOR-IMAGEM")
    made.answers["a"].text = "MARCADOR 529.982.247-25"
    history.save_comparison(made)
    assert b"MARCADOR" not in path.read_bytes()
    (saved,) = history.entries()
    assert saved.original.question == saved.answers["a"].text == "MARCADOR [CPF oculto]"
    assert saved.original.screen_text == "MARCADOR [cartão oculto]"
    assert saved.had_image and saved.original.image_png is None and not saved.can_debate()


def test_history_mixes_both_kinds_by_date_and_counts_unreadable(tmp_path):
    path = tmp_path / "h.db"
    history = History(path)
    broken, made = comparison(), comparison()
    history.add("conversa", "", Turn("dica", "a", "b"))
    history.save_comparison(broken)
    history.save_comparison(made)
    with closing(sqlite3.connect(path, autocommit=True)) as db:
        db.execute("UPDATE turnos SET criada = '2026-01-02T10:00:00'")
        db.execute("UPDATE comparacoes SET criada = '2026-01-01T10:00:00.000' WHERE id = ?", (made.id,))
        db.execute("UPDATE comparacoes SET dados = X'0011' WHERE id = ?", (broken.id,))
    assert [entry.id for entry in history.entries()] == ["conversa", made.id]
    assert history.unreadable == 1
    history.clear()
    assert history.entries() == []
