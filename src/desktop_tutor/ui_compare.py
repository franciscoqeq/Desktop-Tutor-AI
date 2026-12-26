"""Aba Comparar: a mesma pergunta para várias IAs e, depois, um debate até o consenso."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable

from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .compare import ROUNDS, Entry, Round, report
from .free import SERVICES, Service
from .outbound import MAIN, Outbound, Request


class CompareTab(QWidget):
    def __init__(
        self,
        outbound: Outbound,
        selected: Iterable[str],
        *,
        build_request: Callable[[], Request | None],
        confirm: Callable[[Request, list[str]], bool],
        run: Callable,
        say: Callable[[str], None],
        selection_changed: Callable[[tuple[str, ...]], None],
        configure_key: Callable[[Service], None],
        remember: Callable[[Round], None],
    ) -> None:
        super().__init__()
        self._outbound = outbound
        self._build_request = build_request
        self._confirm = confirm
        self._run = run
        self._say = say
        self._remember = remember
        self._round: Round | None = None
        self._pending = 0
        self._debating: Request | None = None  # pedido cuja autorização ainda tem rodadas
        self._rounds_left = 0
        self._cancelled = threading.Event()

        layout = QVBoxLayout(self)
        intro = QLabel("Envia a tela e a pergunta acima às IAs marcadas.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.boxes: dict[str, QCheckBox] = {}
        grid = QGridLayout()  # o Claude na primeira linha e as grátis em duas colunas
        for i, (key, provider) in enumerate(outbound.providers.items()):
            box = QCheckBox(f"{provider.name}, pago" if key == MAIN else provider.name)
            box.setToolTip(provider.notice)
            box.setChecked(key in set(selected))
            box.toggled.connect(lambda _checked: selection_changed(tuple(self.selected())))
            grid.addWidget(box, (i + 1) // 2, (i + 1) % 2 if i else 0, 1, 1 if i else 2)
            self.boxes[key] = box
        layout.addLayout(grid)

        self.compare_button = QPushButton("Comparar")
        self.debate_button = QPushButton("Debater")
        self.debate_button.setToolTip("Elas analisam as respostas passo a passo até chegarem a um consenso.")
        self.stop_button = QPushButton("Parar")
        self.keys_button = QPushButton("Chaves")
        self._menu = QMenu(self)
        for service in SERVICES.values():
            self._menu.addAction(service.name, lambda service=service: configure_key(service))
        self.keys_button.setMenu(self._menu)
        row = QHBoxLayout()
        for button in (self.compare_button, self.debate_button, self.stop_button, self.keys_button):
            row.addWidget(button)
        layout.addLayout(row)
        self.result = QTextBrowser()
        self.result.setOpenLinks(False)
        layout.addWidget(self.result, 1)

        self.compare_button.clicked.connect(self.compare)
        self.debate_button.clicked.connect(self.debate)
        self.stop_button.clicked.connect(self.cancel)
        self._update_buttons()

    def selected(self) -> list[str]:
        return [key for key, box in self.boxes.items() if box.isChecked()]

    @property
    def busy(self) -> bool:
        return self._pending > 0

    def open(self, comparison: Round) -> None:
        """Mostra uma comparação do histórico; o debate pode continuar se todas as IAs ainda existirem."""
        if not set(comparison.names) <= set(self._outbound.providers):
            comparison.request = None
        self._round = comparison
        self._update_buttons()
        self._render()
        self.result.verticalScrollBar().setValue(0)

    def _update_buttons(self) -> None:
        busy = self.busy
        self.compare_button.setEnabled(not busy)
        self.debate_button.setEnabled(not busy and self._round is not None and self._round.can_debate())
        self.stop_button.setEnabled(busy and not self._cancelled.is_set())

    def compare(self) -> None:
        keys = self.selected()
        if len(keys) < 2:
            self._say("Marque pelo menos duas IAs para comparar.")
            return
        request = self._build_request()
        if request is None:
            self._say("Leia uma janela ou escreva uma pergunta.")
            return
        if self._authorize(request, keys):
            names = {key: self._outbound.providers[key].name for key in keys}
            self._round = Round.start(request, names)
            self._send(request, self._round.answers)

    def debate(self) -> None:
        """Uma autorização cobre até ROUNDS rodadas com a mesma pergunta e a mesma tela."""
        current = self._round
        if self._pending or current is None or not current.can_debate():
            return
        request = current.debate_request()
        if self._authorize(request, current.participants(), ROUNDS):
            self._debating, self._rounds_left = request, ROUNDS
            self._next_round()

    def _next_round(self) -> None:
        current = self._round
        self._rounds_left -= 1
        request = current.debate_request()
        stage = {key: Entry() for key in current.participants()}
        current.debate.append(stage)
        self._send(request, stage)

    def _step_finished(self) -> None:
        if self._debating is None:
            return
        current = self._round
        replied = sum(bool(entry.text.strip()) for entry in current.debate[-1].values())
        if self._rounds_left and replied >= 2 and not self._cancelled.is_set() and current.can_debate():
            self._next_round()
        else:
            self._end_debate()

    def _end_debate(self) -> None:
        """O que sobrou da autorização deixa de valer."""
        if self._debating is not None:
            self._outbound.revoke(self._debating)
            self._debating = None

    def _authorize(self, request: Request, keys: list[str], rounds: int = 1) -> bool:
        if not self._confirm(request, keys):
            self._say("Envio cancelado. Nada saiu do computador.")
            return False
        self._outbound.approve(request, keys, rounds)
        return True

    def _send(self, request: Request, entries: dict[str, Entry]) -> None:
        self._cancelled = cancelled = threading.Event()
        self._pending = len(entries)
        for key, entry in entries.items():
            self._send_one(request, key, entry, cancelled)
        self._update_buttons()
        self._render()

    def _send_one(self, request: Request, key: str, entry: Entry, cancelled: threading.Event) -> None:
        current = self._round

        def add(text: str) -> None:
            entry.text += text

        def finish(error: str = "") -> None:
            entry.done = True
            if cancelled.is_set():
                entry.error = "Interrompida."
                if entry.text.strip():
                    entry.text += "\n\n*(resposta interrompida)*"
            elif error:
                entry.error = error
                if entry.text.strip():
                    entry.text += f"\n\n*({error})*"
            self._pending -= 1
            if not self._pending:
                if any(entry.text.strip() for entry in current.answers.values()):
                    self._remember(current)
                self._step_finished()
            self._update_buttons()
            self._render()

        self._run(
            lambda signals: self._outbound.send(request, signals.text.emit, cancelled, key),
            lambda _result: finish(),
            finish,
            add,
        )

    def _render(self) -> None:
        bar = self.result.verticalScrollBar()
        position = bar.value()
        self.result.setMarkdown(report(self._round))
        bar.setValue(position)

    def cancel(self) -> None:
        self._cancelled.set()
        self._end_debate()
        self._update_buttons()

    def forget_capture(self) -> None:
        """A tela descartada não pode sair em outra rodada nem em uma nova tentativa, que o plano grátis às
        vezes exige; as respostas continuam visíveis."""
        self.cancel()
        if self._round is not None:
            self._round.request = None
        self._update_buttons()
