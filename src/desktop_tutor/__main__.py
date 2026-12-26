from __future__ import annotations

import sys

from . import single_instance


def main() -> int:
    mutex = single_instance.acquire()
    if mutex is None:
        single_instance.show_existing()
        return 0

    # Importações demoradas só depois de saber que esta é a única cópia.
    from PySide6.QtWidgets import QApplication, QMessageBox

    from .claude import ClaudeProvider
    from .free import FREE_MODELS, FreeProvider
    from .outbound import Outbound
    from .settings import Settings
    from .ui import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("Desktop Tutor AI")
    # O painel some durante a seleção de região; isso não pode encerrar o aplicativo.
    app.setQuitOnLastWindowClosed(False)
    try:
        settings = Settings.load()
    except ValueError as exc:
        QMessageBox.critical(None, "Desktop Tutor AI", str(exc))
        return 1
    free = {key: FreeProvider(info, settings) for key, info in FREE_MODELS.items()}
    window = MainWindow(settings, Outbound(ClaudeProvider(settings), free))
    window.show()
    listener = single_instance.ShowListener(window.show_panel)
    code = app.exec()
    app.removeNativeEventFilter(listener)
    mutex.Close()
    return code


if __name__ == "__main__":
    sys.exit(main())
