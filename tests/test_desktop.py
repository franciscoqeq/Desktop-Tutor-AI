import ctypes
import subprocess
import threading
import time
from pathlib import Path

import pytest
import win32api
import win32con
import win32gui
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFormLayout, QLabel, QLineEdit, QWidget

from desktop_tutor import capture, ocr, single_instance
from desktop_tutor.capture import CaptureError, capture_region, capture_window, list_windows
from desktop_tutor.history import History
from desktop_tutor.hotkey import GlobalHotkey, HotkeyError
from desktop_tutor.modes import DEBATE, MODES
from desktop_tutor.outbound import Outbound, ProviderError, Request
from desktop_tutor.protection import ProtectionError, password_rects
from desktop_tutor.settings import Settings
from desktop_tutor.ui import ConsentDialog, MainWindow

pytestmark = pytest.mark.desktop
# Atalho diferente do padrão, para não disputar com o aplicativo aberto pelo usuário.
HOTKEY = "Ctrl+Alt+Shift+F9"
SETTINGS = Settings(hotkey=HOTKEY)
SECRET = "SEGREDO4729"


def label(text="Questão 3: 180 km em 2 horas", color="white"):
    widget = QLabel(text)
    widget.setStyleSheet(f"background:{color};color:#111;font:14pt 'Segoe UI';padding:20px")
    widget.setFixedSize(520, 140)
    return widget


def login():
    widget = QWidget()
    widget.setStyleSheet("background:white;color:#111;font:14pt 'Segoe UI'")
    form = QFormLayout(widget)
    form.addRow("Usuário", QLineEdit("aluno"))
    # Texto claro no campo marcado como senha: se a máscara falhar, o OCR lê o segredo.
    secret = QLineEdit(SECRET)
    secret.setEchoMode(QLineEdit.Password)
    form.addRow("Senha", secret)
    widget.setFixedSize(420, 140)
    return widget


def in_thread(work):
    """Como no aplicativo: a captura roda fora da thread da interface, que segue respondendo."""
    box = {}

    def run():
        try:
            box["value"] = work()
        except Exception as exc:
            box["error"] = exc

    thread = threading.Thread(target=run)
    thread.start()
    return thread, box


@pytest.fixture
def background(pump):
    def run(work, timeout=15):
        thread, box = in_thread(work)
        assert pump(lambda: not thread.is_alive(), timeout), "a tarefa não terminou"
        if "error" in box:
            raise box["error"]
        return box["value"]

    return run


def client_rect(hwnd):
    left, top = win32gui.ClientToScreen(hwnd, (0, 0))
    _, _, width, height = win32gui.GetClientRect(hwnd)
    return left, top, left + width, top + height


def test_window_is_read_even_when_covered(show, background):
    target = show(label(), "DTA alvo")
    show(label("COBERTURA", "red"), "DTA cobertura")
    result = background(lambda: capture_window(target, SETTINGS))
    assert "180 km" in ocr.read(result.image)


def test_region_is_read(show, background):
    hwnd = show(label(), "DTA região")
    result = background(lambda: capture_region(client_rect(hwnd), SETTINGS))
    assert result.image.size == (520, 140)
    assert "180 km" in ocr.read(result.image)


def assert_password_masked(result, hwnd, origin, background):
    """`origin` é None para captura de janela, cuja posição pode mudar até aqui."""
    assert result.masked == 1
    for _ in range(5):
        base = origin or win32gui.GetWindowRect(hwnd)[:2]
        (left, top, right, bottom) = background(lambda: password_rects(hwnd))[0]
        if origin or base == win32gui.GetWindowRect(hwnd)[:2]:
            break
    box = (left - base[0], top - base[1], right - base[0], bottom - base[1])
    assert all(high == 0 for _, high in result.image.crop(box).getextrema())


def test_password_is_masked_in_window_and_region(show, background):
    hwnd = show(login(), "DTA login")
    window = background(lambda: capture_window(hwnd, SETTINGS))
    assert_password_masked(window, hwnd, None, background)
    region = client_rect(hwnd)
    assert_password_masked(background(lambda: capture_region(region, SETTINGS)), hwnd, region[:2], background)


def test_unverifiable_window_is_not_captured(show, background, monkeypatch):
    hwnd = show(label(), "DTA sem verificação")

    def broken(_hwnd):
        raise ProtectionError("falhou")

    monkeypatch.setattr(capture, "password_rects", broken)
    monkeypatch.setattr(capture, "_print_window", lambda _: pytest.fail("capturou sem verificar"))
    with pytest.raises(ProtectionError):
        background(lambda: capture_window(hwnd, SETTINGS))


def test_moving_content_is_retried_then_refused():
    positions = iter([1, 2, 3, 3])
    shots = iter("abc")
    assert capture._grab_when_still(lambda: next(positions), lambda: next(shots)) == ("c", 3)
    moving = iter(range(100))
    with pytest.raises(ProtectionError, match="se movendo"):
        capture._grab_when_still(lambda: next(moving), lambda: "imagem")


def test_blocked_window(show, background):
    hwnd = show(label(), "Nubank - DTA fictício")
    assert hwnd not in [w.hwnd for w in list_windows(SETTINGS)]
    with pytest.raises(ProtectionError, match="bloqueados"):
        background(lambda: capture_window(hwnd, SETTINGS))
    with pytest.raises(ProtectionError, match="bloqueados"):
        background(lambda: capture_region(client_rect(hwnd), SETTINGS))


def test_blocked_window_fully_covered_does_not_block_region(show, background):
    show(label("NUBANK"), "Nubank - DTA fictício")
    front = show(label(), "DTA frente")
    result = background(lambda: capture_region(client_rect(front), SETTINGS))
    assert "180 km" in ocr.read(result.image)


def test_capture_protection_is_respected(show, background):
    hwnd = show(label(), "DTA protegida")
    assert ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, 1)
    with pytest.raises(CaptureError, match="bloqueia capturas"):
        background(lambda: capture_window(hwnd, SETTINGS))


def test_graphics_capture_fallback(show, background):
    hwnd = show(label(color="#00aa00"), "DTA reserva")
    image, _ = background(lambda: capture._graphics_capture(hwnd))
    assert image.getpixel((image.width - 30, image.height - 20)) == (0, 170, 0)


class FakeProvider:
    notice = "não guarda nada"

    def __init__(self, name="falso", sees_images=True):
        self.name = name
        self.sees_images = sees_images
        self.sent = []
        self.error = None

    def answer(self, request, on_text, cancelled):
        self.sent.append(request)
        if self.error:
            raise ProviderError(self.error)
        on_text("**Certo** ")
        on_text(f"{request.mode} {len(self.sent)}")


@pytest.fixture
def panel(app, pump, tmp_path):
    provider = FakeProvider()
    history = History(tmp_path / "historico.db")
    window = MainWindow(SETTINGS, Outbound(provider), history, tmp_path / "config.json")
    window.setAttribute(Qt.WA_ShowWithoutActivating)
    window.move(900, 60)
    window.show()
    pump()
    yield window, provider
    window._hotkey.close()
    window._tray.hide()
    window.hide()
    window.deleteLater()


def test_panel_reads_asks_and_stops(show, panel, pump, monkeypatch):
    window, provider = panel
    main_thread = threading.get_ident()
    threads = set()
    original = window._finish
    monkeypatch.setattr(window, "_finish", lambda *a: (threads.add(threading.get_ident()), original(*a)))
    target = show(label(), "DTA painel")
    window.windows.addItem("alvo", target)
    window.windows.setCurrentIndex(window.windows.count() - 1)
    window.read_window()
    assert pump(lambda: "180 km" in window.content.toPlainText(), 20), window.status.text()
    assert threads == {main_thread}

    window.question.setText("Como calculo?")
    monkeypatch.setattr(window, "confirm", lambda _: False)
    window.ask()
    pump()
    assert provider.sent == []

    monkeypatch.setattr(window, "confirm", lambda _: True)
    window.ask()
    assert pump(lambda: "Certo professor 1" in window.answer.toPlainText(), 5)
    assert len(provider.sent) == 1 and provider.sent[0].image_png is None

    window.include_image.setChecked(True)
    assert window.build_request().image_png.startswith(b"\x89PNG")

    window.stop_capture()
    assert window._capture is None and window.content.toPlainText() == ""
    window.question.setText("E agora?")
    assert window.build_request().image_png is None


def test_stop_during_reading_discards_the_result(show, panel, pump, monkeypatch):
    window, _ = panel
    release = threading.Event()
    monkeypatch.setattr(ocr, "read", lambda _: release.wait(5) and "NÃO DEVE APARECER")
    window.windows.addItem("alvo", show(label(), "DTA encerrar"))
    window.windows.setCurrentIndex(window.windows.count() - 1)
    window.read_window()
    assert pump(lambda: window.status.text().startswith("Lendo"), 10)
    window.stop_capture()
    release.set()
    assert pump(lambda: not window._tasks, 5)
    assert window.content.toPlainText() == ""


@pytest.mark.browser
def test_password_in_real_browser(tmp_path, background, pump):
    edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    if not edge.exists():
        pytest.skip("Edge não encontrado")
    page = tmp_path / "login.html"
    page.write_text(
        "<meta charset=utf-8><title>DTA navegador</title><body style='font:24px Arial'>"
        f"<p>Questão 3: 180 km em 2 horas</p><input type=password value='{SECRET}'>",
        encoding="utf-8",
    )
    process = subprocess.Popen(
        [
            edge,
            f"--app={page.as_uri()}",
            f"--user-data-dir={tmp_path / 'perfil'}",
            "--no-first-run",
            "--disable-sync",
            "--no-default-browser-check",
            "--window-size=700,400",
        ]
    )
    hwnd = 0
    try:
        for _ in range(100):
            hwnd = win32gui.FindWindow(None, "DTA navegador")
            if hwnd:
                break
            time.sleep(0.1)
        assert hwnd, "a janela do Edge não abriu"
        pump(timeout=1.5)
        result = background(lambda: capture_window(hwnd, SETTINGS))
        assert_password_masked(result, hwnd, None, background)
        assert "180 km" in ocr.read(result.image)
    finally:
        if hwnd:
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        try:
            process.wait(10)
        except subprocess.TimeoutExpired:
            process.terminate()


def test_region_selection_flow(show, panel, pump, monkeypatch):
    window, _ = panel
    left, top, right, bottom = client_rect(show(label(), "DTA seleção"))
    corners = iter([(right, bottom), (left, top)])  # arrastando de baixo para cima
    monkeypatch.setattr("desktop_tutor.ui.win32api.GetCursorPos", lambda: next(corners))
    window.select_region()
    pump()
    assert window._overlays and not window.isVisible()
    overlay = window._overlays[0]
    QTest.mousePress(overlay, Qt.LeftButton, pos=QPoint(50, 50))
    QTest.mouseRelease(overlay, Qt.LeftButton, pos=QPoint(20, 20))
    assert not window._overlays
    assert pump(lambda: "180 km" in window.content.toPlainText(), 20), window.status.text()
    assert window.isVisible()


def test_escape_cancels_region_selection(panel, pump):
    window, _ = panel
    window.select_region()
    pump()
    QTest.keyClick(window._overlays[0], Qt.Key_Escape)
    assert not window._overlays and window.isVisible() and window._capture is None


def choose(window, title, hwnd):
    window.windows.addItem(title, hwnd)
    window.windows.setCurrentIndex(window.windows.count() - 1)


def test_history_is_saved_reopened_and_deleted(show, panel, pump, monkeypatch):
    window, _ = panel
    monkeypatch.setattr(window, "confirm", lambda _: True)
    choose(window, "alvo", show(label(), "DTA histórico"))
    window.read_window()
    assert pump(lambda: "180 km" in window.content.toPlainText(), 20), window.status.text()
    window.question.setText("Como calculo?")
    window.ask()
    assert pump(lambda: window.history_list.count() == 1, 5)

    window.save_history.setChecked(False)
    window.question.setText("Não guardar")
    window.ask()
    assert pump(lambda: window.ask_button.isEnabled(), 5)
    assert window.history_list.count() == 1

    window.history_list.setCurrentRow(0)
    window.open_entry()
    assert window.question.text() == ""
    assert "Como calculo?" in window.answer.toPlainText()
    assert "180 km" in window.content.toPlainText()
    assert "Certo professor 1" in window.answer.toPlainText()
    assert "Não guardar" not in window.answer.toPlainText()
    assert window._capture is None and not window.include_image.isEnabled()

    monkeypatch.setattr(window, "confirm_deletion", lambda _: False)
    window.delete_entry()
    assert window.history_list.count() == 1
    monkeypatch.setattr(window, "confirm_deletion", lambda _: True)
    window.delete_entry()
    assert window.history_list.count() == 0 and not window.clear_history_button.isEnabled()


def press_hotkey(window):
    """O mesmo aviso que o Windows envia, sem mexer no teclado do usuário."""
    win32api.PostThreadMessage(win32api.GetCurrentThreadId(), 0x0312, window._hotkey._id, 0)


def test_hotkey_reads_active_window_without_stealing_focus(show, panel, pump, monkeypatch):
    window, _ = panel
    target = show(label(), "DTA atalho")
    window.hide_panel()
    assert not window.isVisible()
    monkeypatch.setattr("desktop_tutor.ui.win32process.GetWindowThreadProcessId", lambda _: (0, 0))
    real_foreground = win32gui.GetForegroundWindow
    monkeypatch.setattr("desktop_tutor.ui.win32gui.GetForegroundWindow", lambda: target)
    press_hotkey(window)
    assert pump(window.isVisible, 3)
    assert real_foreground() != int(window.winId())
    monkeypatch.undo()
    assert pump(lambda: "180 km" in window.content.toPlainText(), 20), window.status.text()


def test_panel_stays_narrow_and_on_screen(panel, pump):
    window, _ = panel
    choose(window, "Título muito longo de página da internet " * 6, 0)
    window._dock()
    pump()
    area = window.screen().availableGeometry()
    assert window.frameGeometry().width() <= 460
    assert area.contains(window.frameGeometry())


def test_changing_hotkey(panel, pump):
    window, _ = panel
    assert window._hotkey.current == HOTKEY
    window.change_hotkey("Ctrl+C")
    assert window._hotkey.current == HOTKEY
    window.change_hotkey("Ctrl+Alt+Shift+F11")
    assert window.hotkey_button.text().endswith("Ctrl+Alt+Shift+F11")
    assert Settings.load(window._config_path).hotkey == "Ctrl+Alt+Shift+F11"

    other = GlobalHotkey(lambda: None)
    with pytest.raises(HotkeyError, match="em uso"):
        other.set("Ctrl+Alt+Shift+F11")
    other.set(HOTKEY)  # o anterior foi liberado
    other.close()


def test_hidden_panel_stays_hidden_after_capture_and_closes(show, panel, pump, monkeypatch):
    window, _ = panel
    choose(window, "alvo", show(label(), "DTA ocultar"))
    window.read_window()
    window.hide_button.click()
    assert pump(lambda: "180 km" in window.content.toPlainText(), 20), window.status.text()
    assert not window.isVisible()
    window.show_panel()
    assert window.isVisible()
    window.hide_panel()
    quits = []
    monkeypatch.setattr("desktop_tutor.ui.QApplication.quit", lambda: quits.append(1))
    window.close()  # "Encerrar" na bandeja, com o painel oculto
    assert quits and window._hotkey.current is None


def test_opening_again_shows_the_hidden_panel(app, panel, pump):
    window, _ = panel
    name = "Local\\DesktopTutorAI-teste"
    mutex = single_instance.acquire(name)
    assert mutex and single_instance.acquire(name) is None
    listener = single_instance.ShowListener(window.show_panel)
    window.hide_panel()
    win32gui.PostMessage(int(window.winId()), single_instance.SHOW_MESSAGE, 0, 0)
    assert pump(window.isVisible, 3)
    app.removeNativeEventFilter(listener)
    mutex.Close()


def ask(window, pump, mode, question=""):
    window.mode.setCurrentIndex(window.mode.findData(mode))
    window.question.setText(question)
    window.ask()
    assert pump(lambda: window.ask_button.isEnabled(), 5)


def test_every_mode_reaches_the_provider(panel, pump, monkeypatch):
    window, provider = panel
    monkeypatch.setattr(window, "confirm", lambda _: True)
    assert [window.mode.itemData(i) for i in range(window.mode.count())] == list(MODES)
    window.ask()
    assert provider.sent == []  # sem tela, pergunta nem conversa não há o que enviar
    window.content.setPlainText("Resolva: 2x = 8")
    for key, mode in MODES.items():
        window.new_conversation()
        ask(window, pump, key)
        assert (provider.sent[-1].mode, provider.sent[-1].question) == (key, mode.first_question)
        assert window.question.placeholderText() == mode.placeholder
        assert f"Você ({mode.name})" in window.answer.toPlainText()
    assert window.history_list.count() == 6


def test_hints_are_progressive_and_survive_the_history(panel, pump, monkeypatch):
    window, provider = panel
    monkeypatch.setattr(window, "confirm", lambda _: True)
    window.content.setPlainText("Resolva: 2x = 8")
    ask(window, pump, "dica")
    ask(window, pump, "dica")
    second = provider.sent[-1]
    assert second.question == MODES["dica"].next_question
    assert [t.answer for t in second.turns] == ["**Certo** dica 1"]
    ask(window, pump, "resolucao")
    assert provider.sent[-1].question == MODES["resolucao"].first_question
    assert [t.mode for t in provider.sent[-1].turns] == ["dica", "dica"]

    assert window.history_list.count() == 1  # uma conversa, não três dúvidas soltas
    window.new_conversation()
    window.history_list.setCurrentRow(0)
    window.open_entry()
    assert window.mode.currentData() == "resolucao"
    ask(window, pump, "dica", "E agora?")
    assert len(provider.sent[-1].turns) == 3
    assert window.history_list.count() == 1


def test_failure_keeps_the_question_out_of_the_conversation(panel, pump, monkeypatch):
    window, provider = panel
    monkeypatch.setattr(window, "confirm", lambda _: True)
    provider.error = "sem conexão"
    ask(window, pump, "professor", "O que é *ponteiro*?")
    assert "sem conexão" in window.answer.toPlainText()
    assert "O que é *ponteiro*?" in window.answer.toPlainText()  # símbolos do usuário intactos
    assert window.question.text() == "O que é *ponteiro*?"
    assert window._conversation.turns == [] and window.history_list.count() == 0


def test_new_capture_starts_another_conversation(show, panel, pump, monkeypatch):
    window, provider = panel
    monkeypatch.setattr(window, "confirm", lambda _: True)
    ask(window, pump, "professor", "Primeira")
    choose(window, "alvo", show(label(), "DTA conversa"))
    window.read_window()
    assert "Certo" in window.answer.toPlainText()  # a resposta anterior continua legível
    assert pump(lambda: "180 km" in window.content.toPlainText(), 20), window.status.text()
    ask(window, pump, "professor", "Segunda")
    assert provider.sent[-1].turns == ()


def test_consent_shows_mode_and_previous_answers(panel, pump, monkeypatch):
    window, provider = panel
    monkeypatch.setattr(window, "confirm", lambda _: True)
    ask(window, pump, "revisao", "x = 4")
    window.question.setText("E assim?")
    dialog = ConsentDialog(window.build_request(), [provider])
    text = dialog.preview.toPlainText()
    assert all(part in text for part in ("Revisão", "E assim?", "Você: x = 4", "Claude: **Certo** revisao 1"))


def test_enter_sends_and_shift_enter_breaks_the_line(panel):
    window, _ = panel
    sent = []
    window.question.submitted.connect(lambda: sent.append(window.question.text()))
    window.ask_button.setEnabled(False)
    QTest.keyClicks(window.question, "a")
    QTest.keyClick(window.question, Qt.Key_Return, Qt.ShiftModifier)
    QTest.keyClicks(window.question, "b")
    assert sent == []
    QTest.keyClick(window.question, Qt.Key_Return)
    assert len(sent) == 1 and sent[0].splitlines() == ["a", "b"]


class Rival(FakeProvider):
    """`finals` são as respostas finais de cada rodada do debate; a última se repete."""

    finals = ("alternativa A",)
    gate = None

    def answer(self, request, on_text, cancelled):
        self.sent.append(request)
        if self.gate:
            self.gate.wait(5)
        if self.error:
            raise ProviderError(self.error)
        if request.mode != DEBATE.key:
            on_text(f"Resposta de {self.name}")
            return
        rounds = sum(sent.mode == DEBATE.key for sent in self.sent)
        final = self.finals[min(rounds, len(self.finals)) - 1]
        on_text(f"Análise.\nRESPOSTA FINAL: {final}\nMESMA CONCLUSÃO: NÃO")


@pytest.fixture
def rivals(app, pump, tmp_path):
    providers = {key: Rival(f"IA {key}", key != "tres") for key in ("um", "dois", "tres")}
    settings = Settings(hotkey=HOTKEY, compare=("um", "dois", "tres"))
    history = History(tmp_path / "historico.db")
    window = MainWindow(settings, Outbound(FakeProvider(), providers), history, tmp_path / "config.json")
    window.setAttribute(Qt.WA_ShowWithoutActivating)
    window.move(900, 60)
    window.show()
    window.tabs.setCurrentWidget(window.compare)
    window.content.setPlainText("Resolva: 2x = 8")
    pump()
    yield window, providers
    window._hotkey.close()
    window._tray.hide()
    window.hide()
    window.deleteLater()


def compared(window, pump, monkeypatch):
    """Comparação pronta, com todos os envios autorizados; devolve os pedidos de autorização."""
    asked = []
    monkeypatch.setattr(window, "confirm", lambda request, to: asked.append((request, to)) or True)
    window.compare.compare()
    assert pump(window.compare.compare_button.isEnabled, 5)
    return asked


def test_comparison_and_debate_need_approval(rivals, pump, monkeypatch):
    window, providers = rivals
    tab = window.compare
    monkeypatch.setattr(window, "confirm", lambda request, to: False)
    tab.compare()
    pump()
    assert all(p.sent == [] for p in providers.values()) and not tab.debate_button.isEnabled()

    providers["tres"].error = "limite atingido"
    asked = compared(window, pump, monkeypatch)
    text = tab.result.toPlainText()
    assert "Resposta de IA um" in text and "Resposta de IA dois" in text and "limite atingido" in text
    assert asked[-1][1] == ["um", "dois", "tres"]
    assert all(len(p.sent) == 1 for p in providers.values())

    monkeypatch.setattr(window, "confirm", lambda request, to: False)
    tab.debate()
    pump()
    assert all(len(p.sent) == 1 for p in providers.values())


def test_debate_stops_at_the_consensus(rivals, pump, monkeypatch):
    window, providers = rivals
    tab = window.compare
    providers["tres"].error = "limite atingido"
    providers["dois"].finals = ("alternativa B", "alternativa A")
    asked = compared(window, pump, monkeypatch)
    tab.debate()
    assert pump(tab.compare_button.isEnabled, 5)
    assert len(asked) == 2 and sorted(asked[-1][1]) == ["dois", "um"]  # um só pedido para as rodadas
    debate = providers["um"].sent[1:]
    assert len(debate) == 2 and all(r.mode == DEBATE.key for r in debate)
    assert "Resposta de IA dois" in debate[0].analyses and "alternativa B" in debate[1].analyses
    assert len(providers["tres"].sent) == 1  # quem não respondeu não debate
    text = tab.result.toPlainText()
    assert "Consenso na rodada 2" in text and "alternativa B → alternativa A" in text
    assert not tab.debate_button.isEnabled() and not +window._outbound._approved
    assert window._conversation.turns == [] and window.history_list.count() == 1


def test_debate_without_consensus_stops_and_can_continue(rivals, pump, monkeypatch):
    window, providers = rivals
    tab = window.compare
    providers["dois"].finals = ("alternativa B",)
    asked = compared(window, pump, monkeypatch)
    tab.debate()
    assert pump(tab.compare_button.isEnabled, 5)
    assert len(providers["um"].sent) == 4 and "Sem consenso após 3 rodadas" in tab.result.toPlainText()
    assert tab.debate_button.isEnabled()
    providers["dois"].finals = ("alternativa A",)
    tab.debate()
    assert pump(tab.compare_button.isEnabled, 5)
    assert len(asked) == 3 and "Consenso na rodada 4" in tab.result.toPlainText()


def test_saved_debate_is_reopened_and_continued(rivals, pump, monkeypatch):
    window, providers = rivals
    tab = window.compare
    providers["dois"].finals = ("alternativa B",)
    window.question.setText("Qual é a certa?")
    asked = compared(window, pump, monkeypatch)
    assert window.history_list.item(0).text().endswith("Comparação: Qual é a certa? Resolva: 2x = 8")
    tab.debate()
    window.history_list.setCurrentRow(0)
    window.open_entry()  # durante o debate, não abre nem interrompe
    assert "Espere" in window.status.text() and tab.busy
    assert pump(tab.compare_button.isEnabled, 5)
    assert window.history_list.count() == 1 and "Debate:" in window.history_list.item(0).text()

    window.stop_capture()
    window.question.setText("")
    window.tabs.setCurrentIndex(2)
    window.history_list.setCurrentRow(0)
    window.open_entry()
    assert window.tabs.currentWidget() is tab
    assert (window.content.toPlainText(), window.question.text()) == ("Resolva: 2x = 8", "Qual é a certa?")
    assert "Sem consenso após 3 rodadas" in tab.result.toPlainText()

    providers["dois"].finals = ("alternativa A",)
    tab.debate()
    assert pump(tab.compare_button.isEnabled, 5)
    assert len(asked) == 3 and "Consenso na rodada 4" in tab.result.toPlainText()
    assert window.history_list.count() == 1


def test_comparison_is_not_saved_when_the_history_is_off(rivals, pump, monkeypatch):
    window, _ = rivals
    window.save_history.setChecked(False)
    compared(window, pump, monkeypatch)
    assert window.history_list.count() == 0 and window._history.entries() == []


@pytest.mark.parametrize("stop", ["cancel", "stop_capture"])
def test_stopping_the_debate_sends_no_other_round(rivals, pump, monkeypatch, stop):
    window, providers = rivals
    tab = window.compare
    providers["dois"].finals = ("alternativa B",)
    compared(window, pump, monkeypatch)
    gate = threading.Event()
    for provider in providers.values():
        provider.gate = gate
    tab.debate()
    assert pump(lambda: all(len(p.sent) == 2 for p in providers.values()), 5)
    tab.cancel() if stop == "cancel" else window.stop_capture()
    gate.set()
    assert pump(tab.compare_button.isEnabled, 5)
    pump()
    assert all(len(p.sent) == 2 for p in providers.values()) and not +window._outbound._approved
    assert tab.debate_button.isEnabled() == (stop == "cancel")
    assert "Resposta de IA um" in tab.result.toPlainText()


def test_debate_consent_explains_the_rounds(rivals):
    _, providers = rivals
    request = Request("a", "b", mode=DEBATE.key, analyses="posição de uma IA")
    dialog = ConsentDialog(request, providers.values())
    text = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert "até 3 rodadas" in text and "posição de uma IA" in dialog.preview.toPlainText()


def test_comparison_selection_is_saved_and_needs_two(rivals, pump, monkeypatch, tmp_path):
    window, providers = rivals
    monkeypatch.setattr(window, "confirm", lambda request, to: pytest.fail("não deveria pedir envio"))
    window.compare.boxes["dois"].setChecked(False)
    window.compare.boxes["tres"].setChecked(False)
    window.compare.compare()
    assert "pelo menos duas" in window.status.text()
    assert Settings.load(tmp_path / "config.json").compare == ("um",)


def test_consent_lists_every_destination_and_who_gets_no_image(rivals):
    window, providers = rivals
    dialog = ConsentDialog(Request("a", "b", b"png"), providers.values())
    text = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert all(p.name in text for p in providers.values())
    assert text.count("não guarda nada") == 3 and text.count("Recebe só o texto") == 1


def test_comparison_tab_fits_the_panel(rivals, pump):
    window, _ = rivals
    window._dock()
    pump()
    assert window.width() <= 440
