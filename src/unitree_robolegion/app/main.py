"""Qt entry point: optional first-run setup → connect window → main window."""
from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from .. import config
from .theme import STYLESHEET
from .connect_window import ConnectWindow
from .main_window import MainWindow
from .setup_window import SetupWindow


def run(force_setup: bool = False) -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Unitree RoboLegion")
    app.setStyleSheet(STYLESHEET)

    holder: dict = {}

    def show_connect():
        connect = ConnectWindow()
        holder["connect"] = connect  # keep a reference

        def on_connected(spec, password):
            win = MainWindow(spec, password)
            holder["main"] = win
            win.show()
            connect.close()

        connect.connected.connect(on_connected)
        connect.setup_requested.connect(show_setup)
        connect.show()

    def show_setup():
        setup = SetupWindow()
        holder["setup"] = setup

        def on_proceed():
            show_connect()
            setup.close()

        setup.proceed.connect(on_proceed)
        setup.show()

    # First run (no saved config yet) or an explicit request → setup first.
    first_run = force_setup or not config.CONFIG_PATH.exists()
    if first_run:
        show_setup()
    else:
        show_connect()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(run())
