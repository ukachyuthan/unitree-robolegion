"""Qt entry point: show the connect window, then the main window on connect."""
from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from .theme import STYLESHEET
from .connect_window import ConnectWindow
from .main_window import MainWindow


def run() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Unitree RoboLegion")
    app.setStyleSheet(STYLESHEET)

    holder: dict = {}

    connect = ConnectWindow()

    def on_connected(spec, password):
        win = MainWindow(spec, password)
        holder["main"] = win  # keep a reference
        win.show()
        connect.close()

    connect.connected.connect(on_connected)
    connect.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(run())
