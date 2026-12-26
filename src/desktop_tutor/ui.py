"""Janela do aplicativo. Trabalho demorado roda em threads e volta por sinais do Qt."""

from __future__ import annotations

import dataclasses
import io
import re
import threading
from collections.abc import Callable, Iterable
from html import escape
from pathlib import Path

import win32api
import win32gui
import win32process
from PySide6.QtCore import QObject, QPoint, QRect, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QInputDialog,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSystemTrayIcon,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from . import claude, free, ocr, settings
from .capture import Capture, CaptureError, capture_region, capture_window, list_windows
from .compare import ROUNDS, Round
from .history import Conversation, History, HistoryError
from .hotkey import GlobalHotkey, HotkeyError
from .modes import DEBATE, MODES, Turn, default_question, find_mode
from .outbound import MAIN, NotAuthorized, Outbound, Provider, ProviderError, Request
from .protection import ProtectionError
from .settings import CONFIG_PATH, Settings
from .ui_compare import CompareTab

_EXPECTED = (CaptureError, ProtectionError, ProviderError, NotAuthorized)


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(str)
    text = Signal(str)


class _Task(QRunnable):
    def __init__(self, work: Callable[[_Signals], object]) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.signals = _Signals()
        self._work = work

    def run(self) -> None:
        try:
            result = self._work(self.signals)
        except _EXPECTED as exc:
            self.signals.failed.emit(str(exc))
        except Exception as exc:
            self.signals.failed.emit(f"Erro inesperado: {type(exc).__name__}: {exc}")
        else:
            self.signals.done.emit(result)


class RegionOverlay(QWidget):
    """Cobre um monitor enquanto o usuário arrasta a seleção. Esc cancela."""

    selected = Signal(tuple)
    cancelled = Signal()

    def __init__(self, screen) -> None:
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setCursor(Qt.CrossCursor)
        self.setGeometry(screen.geometry())
        self._start: QPoint | None = None
        self._end = QPoint()
        self._origin = (0, 0)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._start = self._end = event.position().toPoint()
            self._origin = win32api.GetCursorPos()  # pixels físicos, em qualquer escala de tela

    def mouseMoveEvent(self, event) -> None:
        self._end = event.position().toPoint()
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if self._start is None or event.button() != Qt.LeftButton:
            return
        (x1, y1), (x2, y2) = self._origin, win32api.GetCursorPos()
        self.selected.emit((min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)))

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.cancelled.emit()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 90))
        if self._start is not None:
            area = QRect(self._start, self._end).normalized()
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            painter.fillRect(area, QColor(0, 0, 0, 1))
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
            painter.setPen(QColor("#4aa3ff"))
            painter.drawRect(area)


class QuestionEdit(QPlainTextEdit):
    """Várias linhas, para caber uma solução colada. Enter envia; Shift+Enter quebra a linha."""

    submitted = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setTabChangesFocus(True)
        self.setFixedHeight(72)

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, text: str) -> None:
        self.setPlainText(text)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ShiftModifier:
            self.submitted.emit()
        else:
            super().keyPressEvent(event)


def _quote(text: str) -> str:
    """Texto do usuário como citação em Markdown, sem interpretar símbolos dele."""
    lines = []
    for line in text.splitlines() or [""]:
        body = line.lstrip(" ")
        escaped = re.sub(r"([!-/:-@\[-`{-~])", r"\\\1", body)
        lines.append("> " + "\u00a0" * (len(line) - len(body)) + escaped)
    return "  \n".join(lines)


def transcript(turns: list[Turn], pending: Turn | None = None) -> str:
    items = [*turns, pending] if pending else turns
    blocks = [
        f"**Você ({MODES[t.mode].name}):**\n\n{_quote(t.question)}\n\n{t.answer or '*Pensando…*'}"
        for t in items
    ]
    return "\n\n---\n\n".join(blocks)


class ConsentDialog(QDialog):
    """Mostra exatamente o que sairá da máquina."""

    def __init__(
        self, request: Request, destinations: Iterable[Provider], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Autorizar envio")
        self.resize(560, 520)
        layout = QVBoxLayout(self)
        items = []
        for provider in destinations:
            only_text = " Recebe só o texto." if request.image_png and not provider.sees_images else ""
            items.append(f"<li><b>{escape(provider.name)}</b>: {escape(provider.notice)}.{only_text}</li>")
        scope = "A autorização vale só para este envio."
        if request.mode == DEBATE.key:
            scope = (
                f"A autorização vale para até {ROUNDS} rodadas com esta mesma pergunta e tela. Nas rodadas "
                "seguintes muda só a última parte, com o que as próprias IAs escreverem. "
                "O debate para antes se houver consenso ou se você clicar em Parar."
            )
        intro = QLabel(f"Isto será enviado pela internet para:<ul>{''.join(items)}</ul>{scope}")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        screen = request.screen_text or "(nenhum texto da tela)"
        text = (
            f"MODO\n{find_mode(request.mode).name}\n\nPERGUNTA\n{request.question}\n\nTEXTO DA TELA\n{screen}"
        )
        if request.turns:
            text += "\n\nCONVERSA ANTERIOR"
            for turn in request.turns:
                text += f"\n\nVocê: {turn.question}\n\nClaude: {turn.answer}"
        if request.analyses:
            text += f"\n\nRESPOSTAS DAS IAs\n{request.analyses}"
        self.preview.setPlainText(text)
        layout.addWidget(self.preview)
        if request.image_png:
            layout.addWidget(QLabel("Imagem:"))
            pixmap = QPixmap()
            pixmap.loadFromData(request.image_png)
            picture = QLabel()
            picture.setPixmap(pixmap.scaled(520, 260, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            layout.addWidget(picture)
        buttons = QDialogButtonBox()
        send = buttons.addButton("Autorizar e enviar", QDialogButtonBox.AcceptRole)
        cancel = buttons.addButton("Não enviar", QDialogButtonBox.RejectRole)
        send.setAutoDefault(False)
        cancel.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class HotkeyDialog(QDialog):
    def __init__(self, current: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Atalho")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Pressione a combinação que lê a janela em uso e mostra o painel:"))
        self.edit = QKeySequenceEdit(QKeySequence(current))
        self.edit.setMaximumSequenceLength(1)
        layout.addWidget(self.edit)
        buttons = QDialogButtonBox()
        buttons.addButton("Salvar", QDialogButtonBox.AcceptRole)
        buttons.addButton("Cancelar", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def value(self) -> str:
        return self.edit.keySequence().toString(QKeySequence.PortableText)


def _app_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor("#2f6fdb"))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(2, 2, 60, 60, 14, 14)
    painter.setPen(QColor("white"))
    painter.setFont(QFont("Segoe UI", 30, QFont.Bold))
    painter.drawText(pixmap.rect(), Qt.AlignCenter, "T")
    painter.end()
    return QIcon(pixmap)


class MainWindow(QWidget):
    def __init__(
        self,
        settings: Settings,
        outbound: Outbound,
        history: History | None = None,
        config_path: Path = CONFIG_PATH,
    ) -> None:
        super().__init__(None, Qt.Window | Qt.WindowStaysOnTopHint)
        self._settings = settings
        self._outbound = outbound
        self._history = history or History()
        self._config_path = config_path
        self._pool = QThreadPool(self)
        self._tasks: set[_Task] = set()
        self._capture: Capture | None = None
        self._generation = 0  # muda a cada captura ou encerramento; resultados antigos são descartados
        self._overlays: list[RegionOverlay] = []
        self._selecting_region = False  # o painel some só durante a seleção e a captura da região
        self._cancel_answer = threading.Event()
        self._answer_text = ""
        self._conversation = Conversation()

        self.setWindowTitle("Desktop Tutor AI")
        self.setWindowIcon(_app_icon())
        self._dock()
        layout = QVBoxLayout(self)

        self.hide_button = QPushButton("Ocultar")
        self.hotkey_button = QPushButton()
        self.key_button = QPushButton("Chave do Claude")
        row = QHBoxLayout()
        for button in (self.hide_button, self.hotkey_button, self.key_button):
            row.addWidget(button)
        layout.addLayout(row)

        self.windows = QComboBox()
        # Sem isto, um título longo alargaria o painel inteiro.
        self.windows.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.windows.setMinimumContentsLength(12)
        self.refresh_button = QPushButton("Atualizar")
        row = QHBoxLayout()
        row.addWidget(self.windows, 1)
        row.addWidget(self.refresh_button)
        layout.addLayout(row)

        self.window_button = QPushButton("Ler janela")
        self.region_button = QPushButton("Ler região")
        self.stop_button = QPushButton("Encerrar captura")
        row = QHBoxLayout()
        for button in (self.window_button, self.region_button, self.stop_button):
            row.addWidget(button)
        layout.addLayout(row)

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)

        layout.addWidget(QLabel("Conteúdo identificado (corrija se precisar):"))
        self.content = QPlainTextEdit()
        self.content.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.content.setStyleSheet("font-family: Consolas")
        layout.addWidget(self.content, 1)

        self.mode = QComboBox()
        for mode in MODES.values():
            self.mode.addItem(mode.name, mode.key)
        self.new_button = QPushButton("Nova conversa")
        row = QHBoxLayout()
        row.addWidget(QLabel("Modo:"))
        row.addWidget(self.mode, 1)
        row.addWidget(self.new_button)
        layout.addLayout(row)

        self.question = QuestionEdit()
        layout.addWidget(self.question)
        self.include_image = QCheckBox("Enviar também a imagem (gráficos, diagramas, fórmulas)")
        layout.addWidget(self.include_image)

        self.ask_button = QPushButton("Perguntar ao Claude")
        self.stop_answer_button = QPushButton("Parar resposta")
        row = QHBoxLayout()
        for button in (self.ask_button, self.stop_answer_button):
            row.addWidget(button)
        layout.addLayout(row)

        self.answer = QTextBrowser()
        self.answer.setOpenLinks(False)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.answer, "Resposta")
        self.compare = CompareTab(
            outbound,
            settings.compare,
            build_request=lambda: self.build_request(turns=[]),
            confirm=lambda request, to: self.confirm(request, to),
            run=self._run,
            say=lambda message: self.status.setText(message),
            selection_changed=lambda keys: self._save_setting(compare=keys),
            configure_key=self.configure_free_key,
            remember=self._remember_comparison,
        )
        self.tabs.addTab(self.compare, "Comparar")
        self.tabs.addTab(self._build_history_tab(), "Histórico")
        layout.addWidget(self.tabs, 3)  # as respostas precisam de mais espaço que a leitura

        self.refresh_button.clicked.connect(self.refresh_windows)
        self.window_button.clicked.connect(self.read_window)
        self.region_button.clicked.connect(self.select_region)
        self.stop_button.clicked.connect(self.stop_capture)
        self.ask_button.clicked.connect(self.ask)
        self.question.submitted.connect(self.ask)
        self.mode.currentIndexChanged.connect(self._show_mode)
        self.new_button.clicked.connect(self.new_conversation)
        self.stop_answer_button.clicked.connect(self._cancel_answer_now)
        self.key_button.clicked.connect(self.configure_key)
        self.hide_button.clicked.connect(self.hide_panel)
        self.hotkey_button.clicked.connect(self.configure_hotkey)

        self.stop_answer_button.setEnabled(False)
        self._reset_capture("Nenhuma captura ativa.")
        self.refresh_windows()
        self._show_mode()
        self._load_history()
        self._build_tray()
        self._hotkey = GlobalHotkey(self.help_requested)
        try:
            self._hotkey.set(settings.hotkey)
        except HotkeyError as exc:
            self.status.setText(f"{exc} Clique em Atalho para escolher outro.")
        self._show_hotkey()

    # --- painel, bandeja e atalho --------------------------------------------

    def _dock(self) -> None:
        """Encosta o painel na lateral direita da tela principal."""
        area = QGuiApplication.primaryScreen().availableGeometry()
        height = min(area.height() - 48, 900)
        self.resize(420, height)
        self.move(area.right() - 420 - 12, area.top() + 8)

    def _build_tray(self) -> None:
        self._tray = QSystemTrayIcon(self.windowIcon(), self)
        self._tray.setToolTip("Desktop Tutor AI")
        self._tray_menu = QMenu()
        self._tray_menu.addAction("Mostrar painel", self.show_panel)
        self._tray_menu.addAction("Encerrar", self.close)
        self._tray.setContextMenu(self._tray_menu)
        self._tray.activated.connect(
            lambda reason: self.show_panel() if reason == QSystemTrayIcon.Trigger else None
        )
        self._tray.show()

    def show_panel(self, activate: bool = True) -> None:
        """Sem `activate`, o programa em uso continua recebendo o teclado."""
        if self._overlays or self._selecting_region:
            return
        self.setAttribute(Qt.WA_ShowWithoutActivating, not activate)
        self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.show()
        if activate:
            self.raise_()
            self.activateWindow()

    def hide_panel(self) -> None:
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.hide()
        else:
            self.showMinimized()

    def help_requested(self) -> None:
        """Atalho global: lê a janela em uso e mostra o painel ao lado."""
        if self._overlays or self._selecting_region or QApplication.activeModalWidget():
            return
        hwnd = win32gui.GetForegroundWindow()
        own = bool(hwnd) and win32process.GetWindowThreadProcessId(hwnd)[0] == win32api.GetCurrentThreadId()
        self.show_panel(activate=own)
        if hwnd and not own:
            self._start_capture(lambda: capture_window(hwnd, self._settings))

    def _show_hotkey(self) -> None:
        self.hotkey_button.setText(f"Atalho: {self._hotkey.current or 'nenhum'}")

    def configure_hotkey(self) -> None:
        dialog = HotkeyDialog(self._hotkey.current or "", self)
        if dialog.exec() == QDialog.Accepted:
            self.change_hotkey(dialog.value())

    def change_hotkey(self, text: str) -> None:
        try:
            self._hotkey.set(text)
        except HotkeyError as exc:
            self.status.setText(str(exc))
            return
        self._show_hotkey()
        if self._save_setting(hotkey=text):
            self.status.setText(f"Atalho alterado para {text}.")

    def _save_setting(self, **changes) -> bool:
        self._settings = dataclasses.replace(self._settings, **changes)
        try:
            settings.save(self._config_path, **changes)
        except (OSError, ValueError) as exc:
            self.status.setText(f"Não foi possível gravar; a mudança vale só até fechar o app: {exc}")
            return False
        return True

    # --- histórico -----------------------------------------------------------

    def _build_history_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.save_history = QCheckBox("Guardar minhas dúvidas neste computador (só texto, cifrado)")
        self.save_history.setChecked(self._settings.save_history)
        layout.addWidget(self.save_history)
        self.history_list = QListWidget()
        layout.addWidget(self.history_list)
        self.open_entry_button = QPushButton("Abrir")
        self.delete_entry_button = QPushButton("Excluir")
        self.clear_history_button = QPushButton("Apagar tudo")
        row = QHBoxLayout()
        for button in (self.open_entry_button, self.delete_entry_button, self.clear_history_button):
            row.addWidget(button)
        layout.addLayout(row)
        self.save_history.toggled.connect(lambda checked: self._save_setting(save_history=checked))
        self.history_list.itemDoubleClicked.connect(lambda _item: self.open_entry())
        self.history_list.currentItemChanged.connect(lambda *_: self._update_history_buttons())
        self.open_entry_button.clicked.connect(self.open_entry)
        self.delete_entry_button.clicked.connect(self.delete_entry)
        self.clear_history_button.clicked.connect(self.clear_history)
        return page

    def _update_history_buttons(self) -> None:
        selected = self.history_list.currentItem() is not None
        self.open_entry_button.setEnabled(selected)
        self.delete_entry_button.setEnabled(selected)
        self.clear_history_button.setEnabled(self.history_list.count() > 0)

    def _load_history(self) -> None:
        self.history_list.clear()
        try:
            for entry in self._history.entries():
                if isinstance(entry, Round):
                    kind = "Debate" if entry.debate else "Comparação"
                    # A pergunta padrão se repete; o começo da tela distingue uma comparação da outra.
                    subject = f"{entry.original.question} {entry.original.screen_text[:120]}"
                else:
                    kind, subject = MODES[entry.turns[0].mode].name, entry.turns[0].question
                title = f"{kind}: {' '.join(subject.split())}"
                item = QListWidgetItem(f"{entry.updated:%d/%m/%Y %H:%M}  {title}")
                item.setData(Qt.UserRole, entry)
                item.setToolTip(title)
                self.history_list.addItem(item)
        except HistoryError as exc:
            self.status.setText(str(exc))
        if self._history.unreadable:
            self.status.setText(
                f"Esta conta não conseguiu decifrar {self._history.unreadable} registro(s) do histórico."
            )
        self._update_history_buttons()

    def _selected_entry(self) -> Conversation | Round | None:
        item = self.history_list.currentItem()
        return item.data(Qt.UserRole) if item else None

    def open_entry(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            return
        if not self.ask_button.isEnabled() or self.compare.busy:
            self.status.setText("Espere as respostas atuais terminarem ou clique em Parar.")
            return
        if isinstance(entry, Round):
            self._open_comparison(entry)
            return
        # A imagem em memória é de outra dúvida, por isso a captura atual é encerrada.
        self._reset_capture(f"Conversa de {entry.updated:%d/%m/%Y %H:%M}, aberta do histórico.")
        self._conversation = entry
        self.content.setPlainText(entry.screen_text)
        self.question.setText("")
        self.mode.setCurrentIndex(self.mode.findData(entry.turns[-1].mode))
        self.answer.setMarkdown(transcript(entry.turns))
        self.tabs.setCurrentIndex(0)

    def _open_comparison(self, entry: Round) -> None:
        message = f"Comparação de {entry.updated:%d/%m/%Y %H:%M}, aberta do histórico."
        if entry.had_image:
            message += " A imagem não é guardada, então o debate não pode continuar."
        self._reset_capture(message)
        self.content.setPlainText(entry.original.screen_text)
        self.question.setText(entry.original.question)
        self.mode.setCurrentIndex(self.mode.findData(entry.original.mode))
        self.compare.open(entry)
        self.tabs.setCurrentWidget(self.compare)

    def confirm_deletion(self, text: str) -> bool:
        answer = QMessageBox.question(self, "Histórico", f"{text} Não é possível desfazer.")
        return answer == QMessageBox.Yes

    def _change_history(self, change: Callable[[], None]) -> None:
        try:
            change()
        except HistoryError as exc:
            self.status.setText(str(exc))
        self._load_history()

    def delete_entry(self) -> None:
        entry = self._selected_entry()
        if entry and self.confirm_deletion("Excluir este item?"):
            self._change_history(lambda: self._history.delete(entry.id))

    def clear_history(self) -> None:
        if self.confirm_deletion("Apagar todas as conversas e comparações?"):
            self._change_history(self._history.clear)

    def _remember(self, conversation: Conversation, request: Request, interrupted: bool) -> None:
        if not self._answer_text.strip():
            return
        answer = self._answer_text + ("\n\n*(resposta interrompida)*" if interrupted else "")
        turn = Turn(request.mode, request.question, answer)
        conversation.turns.append(turn)
        if self._settings.save_history:
            self._change_history(lambda: self._history.add(conversation.id, request.screen_text, turn))

    def _remember_comparison(self, comparison: Round) -> None:
        if self._settings.save_history:
            self._change_history(lambda: self._history.save_comparison(comparison))

    # --- tarefas -------------------------------------------------------------

    def _run(self, work, done, failed, on_text=None) -> None:
        task = _Task(work)
        self._tasks.add(task)
        # Conexões enfileiradas: os métodos rodam na thread da interface.
        task.signals.done.connect(lambda result: self._finish(task, done, result), Qt.QueuedConnection)
        task.signals.failed.connect(lambda message: self._finish(task, failed, message), Qt.QueuedConnection)
        if on_text:
            task.signals.text.connect(on_text, Qt.QueuedConnection)
        self._pool.start(task)

    def _finish(self, task: _Task, callback, value) -> None:
        self._tasks.discard(task)
        callback(value)

    # --- captura -------------------------------------------------------------

    def refresh_windows(self) -> None:
        current = self.windows.currentData()
        self.windows.clear()
        for info in list_windows(self._settings):
            self.windows.addItem(f"{info.title} — {info.process}" if info.process else info.title, info.hwnd)
        index = self.windows.findData(current)
        if index >= 0:
            self.windows.setCurrentIndex(index)

    def _reset_capture(self, message: str) -> None:
        self._generation += 1
        self._capture = None
        self._conversation = Conversation()  # outra tela, outra conversa; a resposta exibida permanece
        self.compare.forget_capture()
        self.content.clear()
        self.include_image.setChecked(False)
        self.include_image.setEnabled(False)
        self.stop_button.setEnabled(False)
        self.status.setText(message)

    def stop_capture(self) -> None:
        self._close_overlays()
        self._reset_capture("Captura encerrada. Imagem e texto descartados.")
        self._return_from_region()

    def _return_from_region(self) -> None:
        if self._selecting_region:
            self._selecting_region = False
            self.show_panel(activate=False)

    def read_window(self) -> None:
        hwnd = self.windows.currentData()
        if hwnd is None:
            self.status.setText("Escolha uma janela.")
            return
        self._start_capture(lambda: capture_window(hwnd, self._settings))

    def select_region(self) -> None:
        # O painel sai da frente para não aparecer na captura nem cobrir a área desejada.
        self._reset_capture("Selecione a região. Esc cancela.")
        self._selecting_region = True
        self.hide()
        for screen in QGuiApplication.screens():
            overlay = RegionOverlay(screen)
            overlay.selected.connect(self._region_selected)
            overlay.cancelled.connect(self.stop_capture)
            self._overlays.append(overlay)
            overlay.show()
        self._overlays[0].activateWindow()

    def _close_overlays(self) -> None:
        for overlay in self._overlays:
            overlay.close()
            overlay.deleteLater()
        self._overlays.clear()

    def _region_selected(self, region: tuple) -> None:
        self._close_overlays()
        # Dá tempo ao Windows de redesenhar a tela sem a camada de seleção.
        QTimer.singleShot(200, lambda: self._start_capture(lambda: capture_region(region, self._settings)))

    def _start_capture(self, grab: Callable[[], Capture]) -> None:
        self._reset_capture("Capturando…")
        generation = self._generation
        self.stop_button.setEnabled(True)
        self._run(
            lambda _signals: grab(),
            lambda capture: self._captured(generation, capture),
            lambda message: self._capture_failed(generation, message),
        )

    def _captured(self, generation: int, capture: Capture) -> None:
        self._return_from_region()
        if generation != self._generation:
            return
        self.status.setText(f"Lendo: {capture.source}…")
        self._run(
            lambda _signals: ocr.read(capture.image),
            lambda text: self._read(generation, capture, text),
            lambda message: self._capture_failed(generation, message),
        )

    def _read(self, generation: int, capture: Capture, text: str) -> None:
        if generation != self._generation:
            return
        self._capture = capture
        self.content.setPlainText(text)
        self.include_image.setEnabled(True)
        message = f"Lido: {capture.source}. A imagem está só na memória."
        if capture.masked:
            message += f" Campos de senha ocultados: {capture.masked}."
        if not text:
            message += " Nenhum texto encontrado."
        self.status.setText(message)

    def _capture_failed(self, generation: int, message: str) -> None:
        self._return_from_region()
        if generation == self._generation:
            self._reset_capture(message)

    # --- pergunta ------------------------------------------------------------

    def _show_mode(self) -> None:
        self.question.setPlaceholderText(MODES[self.mode.currentData()].placeholder)

    def new_conversation(self) -> None:
        """Esquece as respostas anteriores e mantém a tela lida."""
        self._conversation = Conversation()
        self.answer.clear()

    def build_request(self, turns: list[Turn] | None = None) -> Request | None:
        """Sem `turns`, leva as respostas anteriores da conversa."""
        mode = self.mode.currentData()
        turns = self._conversation.turns if turns is None else turns
        question = self.question.text().strip()
        screen_text = self.content.toPlainText().strip()
        image = None
        if self._capture and self.include_image.isChecked():
            buffer = io.BytesIO()
            self._capture.image.save(buffer, "PNG")
            image = buffer.getvalue()
        if not question:
            if not (screen_text or image or turns):
                return None
            question = default_question(mode, turns)
        return Request(question, screen_text, image, mode, tuple(turns))

    def confirm(self, request: Request, to: Iterable[str] = (MAIN,)) -> bool:
        destinations = [self._outbound.providers[key] for key in to]
        return ConsentDialog(request, destinations, self).exec() == QDialog.Accepted

    def ask(self) -> None:
        if not self.ask_button.isEnabled():
            return
        request = self.build_request()
        if request is None:
            self.status.setText("Leia uma janela ou escreva uma pergunta.")
            return
        if not self.confirm(request):
            self.status.setText("Envio cancelado. Nada saiu do computador.")
            return
        self._outbound.approve(request)
        self._cancel_answer = cancelled = threading.Event()
        # Uma nova captura troca self._conversation; esta resposta continua na conversa em que nasceu.
        conversation = self._conversation
        self._answer_text = ""
        self.question.setText("")
        self._render(conversation, request)
        self.tabs.setCurrentIndex(0)
        self._set_busy(True)
        self._run(
            lambda signals: self._outbound.send(request, signals.text.emit, cancelled),
            lambda _result: self._answer_finished(conversation, request, cancelled),
            lambda message: self._answer_failed(conversation, request, cancelled, message),
            lambda text: self._append_answer(conversation, request, cancelled, text),
        )

    def _render(self, conversation: Conversation, request: Request) -> None:
        pending = Turn(request.mode, request.question, self._answer_text)
        self.answer.setMarkdown(transcript(conversation.turns, pending))
        bar = self.answer.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _append_answer(self, conversation, request: Request, cancelled: threading.Event, text: str) -> None:
        if not cancelled.is_set():
            self._answer_text += text
            self._render(conversation, request)

    def _set_busy(self, busy: bool) -> None:
        self.ask_button.setEnabled(not busy)
        self.new_button.setEnabled(not busy)
        self.stop_answer_button.setEnabled(busy)

    def _answer_finished(self, conversation, request: Request, cancelled: threading.Event) -> None:
        self._set_busy(False)
        if self._answer_text.strip():
            self._remember(conversation, request, interrupted=cancelled.is_set())
            self.answer.setMarkdown(transcript(conversation.turns))
            bar = self.answer.verticalScrollBar()
            bar.setValue(bar.maximum())
        else:
            message = "Resposta interrompida." if cancelled.is_set() else "O Claude não devolveu texto."
            self._show_failure(conversation, request, message)

    def _answer_failed(
        self, conversation, request: Request, cancelled: threading.Event, message: str
    ) -> None:
        self._set_busy(False)
        self._show_failure(conversation, request, "Resposta interrompida." if cancelled.is_set() else message)

    def _show_failure(self, conversation: Conversation, request: Request, message: str) -> None:
        """A tentativa não entra na conversa; a pergunta volta ao campo para tentar de novo."""
        failed = Turn(request.mode, request.question, _quote(message)[2:])
        self.answer.setMarkdown(transcript(conversation.turns, failed))
        if not self.question.text() and conversation is self._conversation:
            self.question.setText(request.question)

    def _cancel_answer_now(self) -> None:
        self._cancel_answer.set()
        self.stop_answer_button.setEnabled(False)

    def configure_key(self) -> None:
        self._ask_key(
            "Chave do Claude",
            "Cole a chave de API do Claude Console.",
            claude.save_api_key,
            claude.delete_api_key,
        )

    def configure_free_key(self, service: free.Service) -> None:
        self._ask_key(
            f"Chave do {service.name}",
            f"Crie a chave em {service.key_page} e cole aqui.",
            lambda key: free.save_key(service, key),
            lambda: free.delete_key(service),
        )

    def _ask_key(
        self, title: str, text: str, save: Callable[[str], None], delete: Callable[[], None]
    ) -> None:
        text += "\nEla fica no Gerenciador de Credenciais do Windows. Deixe vazio para apagar a chave salva."
        key, accepted = QInputDialog.getText(self, title, text, QLineEdit.Password)
        if not accepted:
            return
        try:
            if key.strip():
                save(key.strip())
                self.status.setText(f"{title}: salva.")
            else:
                delete()
                self.status.setText(f"{title}: apagada.")
        except Exception as exc:
            self.status.setText(
                f"Não foi possível acessar o Gerenciador de Credenciais: {type(exc).__name__}."
            )

    def closeEvent(self, event) -> None:
        self._generation += 1
        self._cancel_answer.set()
        self.compare.cancel()
        self._close_overlays()
        self._hotkey.close()
        self._tray.hide()
        event.accept()
        QApplication.quit()
