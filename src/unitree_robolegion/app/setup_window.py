"""First-run setup / diagnostics window.

Runs the diagnostics checks against a robot and shows a green/red checklist with
one-line fixes. The one fiddly first-time step — installing an SSH key so the
app never prompts — has a button that does it for you (asks for the robot's root
password once; never saved). From here you go straight to Connect.

Shown automatically the first time (no saved config yet); also reachable from the
connect screen's "Setup" button or `unitree-robolegion setup`.
"""
from __future__ import annotations

import threading
from typing import List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QProgressBar, QPushButton,
                               QPlainTextEdit, QVBoxLayout, QWidget)

from .. import config
from ..backend import ConnectSpec
from .. import diagnostics
from ..diagnostics import Check, Report
from ..discover import discover_robots


class SetupWindow(QWidget):
    # Emitted when the user chooses to proceed to the connect screen.
    proceed = Signal()
    _report_sig = Signal(object)        # Report
    _log_sig = Signal(str)
    _scan_sig = Signal(str)             # first discovered IP, or ""
    _setup_done_sig = Signal(bool, str)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Unitree RoboLegion — Setup")
        self.setMinimumWidth(680)
        self._settings = config.load_settings()
        self._report: Optional[Report] = None
        self._report_sig.connect(self._show_report)
        self._log_sig.connect(self._append_log)
        self._scan_sig.connect(self._on_scan)
        self._setup_done_sig.connect(self._on_setup_done)
        self._build()
        # Kick off a scan so the IP is prefilled, then run checks.
        self._scan_then_check()

    # --- UI ----------------------------------------------------------------
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 28, 28, 28)
        root.setSpacing(14)

        title = QLabel("First-time setup")
        title.setObjectName("title")
        sub = QLabel("A quick check that everything's in place for one-click driving. "
                     "Fix anything red, then Continue.")
        sub.setObjectName("muted")
        sub.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(sub)

        # Robot row
        row = QFrame()
        row.setObjectName("panel")
        rl = QHBoxLayout(row)
        rl.setContentsMargins(16, 12, 16, 12)
        rl.addWidget(QLabel("Robot IP"))
        self.ip = QLineEdit(self._settings.get("robot_ip", ""))
        rl.addWidget(self.ip, 1)
        self.rescan_b = QPushButton("Re-scan")
        self.rescan_b.clicked.connect(self._scan_then_check)
        self.recheck_b = QPushButton("Re-check")
        self.recheck_b.clicked.connect(self._run_checks)
        rl.addWidget(self.rescan_b)
        rl.addWidget(self.recheck_b)
        root.addWidget(row)

        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setVisible(False)
        root.addWidget(self.bar)

        # Checklist
        self.checks_panel = QFrame()
        self.checks_panel.setObjectName("panel")
        self.checks_grid = QGridLayout(self.checks_panel)
        self.checks_grid.setContentsMargins(18, 16, 18, 16)
        self.checks_grid.setHorizontalSpacing(12)
        self.checks_grid.setVerticalSpacing(10)
        root.addWidget(self.checks_panel)

        # Log (collapsed-ish)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setFixedHeight(96)
        self.log.setObjectName("muted")
        root.addWidget(self.log)

        # Buttons
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.skip_b = QPushButton("Skip")
        self.skip_b.setObjectName("ghost")
        self.skip_b.clicked.connect(self.proceed.emit)
        self.go_b = QPushButton("Continue to Connect")
        self.go_b.setDefault(True)
        self.go_b.clicked.connect(self.proceed.emit)
        btns.addWidget(self.skip_b)
        btns.addWidget(self.go_b)
        root.addLayout(btns)

    def _append_log(self, line: str) -> None:
        self.log.appendPlainText(line)

    def _spec(self) -> ConnectSpec:
        s = self._settings
        return ConnectSpec(robot_ip=self.ip.text().strip(),
                           robot_user=s.get("robot_user", "root"),
                           robot_dir=s.get("robot_dir", ""),
                           firmware_tools_path=s.get("firmware_tools_path", ""),
                           ssh_port=int(s.get("ssh_port", 22) or 22))

    # --- scan + checks (worker threads) ------------------------------------
    def _scan_then_check(self) -> None:
        self.bar.setVisible(True)
        self._append_log("Scanning the network for the robot…")
        hint = (self.ip.text().strip() or self._settings.get("robot_ip", "")).strip()

        def worker():
            try:
                robots = discover_robots(timeout=3.0, hint_ip=hint)
            except Exception:
                robots = []
            self._scan_sig.emit(robots[0].ip if robots else "")

        threading.Thread(target=worker, daemon=True, name="setup-scan").start()

    def _on_scan(self, ip: str) -> None:
        if ip:
            self.ip.setText(ip)
            self._append_log(f"Found robot at {ip}.")
        else:
            self._append_log("No robot found by scan — using the IP above.")
        self._run_checks()

    def _run_checks(self) -> None:
        self.bar.setVisible(True)
        spec = self._spec()
        if not spec.robot_ip:
            self._append_log("Enter the robot's IP first.")
            self.bar.setVisible(False)
            return

        def worker():
            rep = diagnostics.run_checks(spec)
            self._report_sig.emit(rep)

        threading.Thread(target=worker, daemon=True, name="setup-checks").start()

    def _show_report(self, rep: Report) -> None:
        self.bar.setVisible(False)
        self._report = rep
        # Clear grid
        while self.checks_grid.count():
            item = self.checks_grid.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
        for r, c in enumerate(rep.checks):
            dot = QLabel("●")
            dot.setStyleSheet(f"color: {'#2f8a46' if c.ok else '#c62f2f'}; font-size: 15px;")
            name = QLabel(c.name)
            name.setStyleSheet("font-weight: 600;")
            detail = QLabel(c.detail if c.ok else (c.fix or c.detail))
            detail.setObjectName("muted")
            detail.setWordWrap(True)
            self.checks_grid.addWidget(dot, r, 0, Qt.AlignTop)
            self.checks_grid.addWidget(name, r, 1, Qt.AlignTop)
            self.checks_grid.addWidget(detail, r, 2)
            if not c.ok and c.action == "ssh-key":
                fix_b = QPushButton("Set up SSH key…")
                fix_b.clicked.connect(self._fix_ssh_key)
                self.checks_grid.addWidget(fix_b, r, 3)
            elif not c.ok and c.action == "deploy":
                hint = QLabel("use “Update robot” after Connect")
                hint.setObjectName("muted")
                self.checks_grid.addWidget(hint, r, 3)

        if rep.ready_to_drive:
            self.go_b.setText("Continue to Connect  ✓")
            self._append_log("Ready to drive — Continue to Connect.")
        else:
            self.go_b.setText("Continue to Connect")

    # --- the one automated fix: install an SSH key -------------------------
    def _fix_ssh_key(self) -> None:
        spec = self._spec()
        pw, ok = QInputDialog.getText(
            self, "Install SSH key",
            f"Enter the robot's root password once to set up passwordless SSH to "
            f"{spec.robot}.\nIt is used only now and never saved.",
            QLineEdit.Password)
        if not ok or not pw:
            return
        self.bar.setVisible(True)
        self._append_log("Installing SSH key on the robot…")

        def worker():
            ok2, msg = diagnostics.setup_ssh_key(spec, pw, log=self._log_sig.emit)
            self._setup_done_sig.emit(ok2, msg)

        threading.Thread(target=worker, daemon=True, name="setup-sshkey").start()

    def _on_setup_done(self, ok: bool, msg: str) -> None:
        self.bar.setVisible(False)
        self._append_log(("✓ " if ok else "✗ ") + msg)
        if ok:
            self._run_checks()
