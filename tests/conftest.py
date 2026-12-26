import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def app():
    instance = QApplication.instance() or QApplication([])
    instance.setQuitOnLastWindowClosed(False)
    return instance


@pytest.fixture
def pump(app):
    """Processa eventos até a condição valer ou o tempo acabar."""

    def run(condition=lambda: False, timeout=0.4):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            app.processEvents()
            if condition():
                return True
            time.sleep(0.01)
        return False

    return run


@pytest.fixture
def show(app, pump):
    opened = []

    def run(widget, title, x=120, y=120):
        widget.setWindowTitle(title)
        widget.setAttribute(Qt.WA_ShowWithoutActivating)
        widget.setWindowFlag(Qt.WindowStaysOnTopHint)
        widget.move(x, y)
        widget.show()
        widget.raise_()
        opened.append(widget)
        pump()
        return int(widget.winId())

    yield run
    for widget in opened:
        widget.close()
    pump(timeout=0.1)
