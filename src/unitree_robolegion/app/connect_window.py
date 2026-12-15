"""The connect window: find the robot on the network, then press Connect.

On open it scans the LAN for your robot (the same announce the official app
uses), so you normally just pick it and go — no IP to type, no DHCP reservation
needed. SSH key auth means no password in the normal flow; the password (only
needed for the optional "Update robot") is never persisted.
"""
from __future__ import annotations

import threading
from typing import List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QProgressBar, QPushButton, QToolButton,
                               QVBoxLayout, QWidget)

from .. import config
from ..backend import ConnectSpec
from ..discover import Robot, discover_robots


class ConnectWindow(QWidget):
    connected = Signal(object, str)      # (ConnectSpec, password)
    setup_requested = Signal()           # open the first-run setup / doctor
    _scan_done = Signal(list)            # List[Robot]

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Unitree RoboLegion — Connect")
        self.setMinimumWidth(600)
        self._settings = config.load_settings()
        self._robots: List[Robot] = []
        self._scan_done.connect(self._on_scan_done)
        self._build()
        self._scan()  # auto-scan on open

    # --- UI ----------------------------------------------------------------
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 28, 28, 28)
        root.setSpacing(14)

        title = QLabel("Unitree RoboLegion")
        title.setObjectName("title")
        sub = QLabel("Find your Unitree Go2 and connect — everything else runs in the background.")
        sub.setObjectName("muted")
        root.addWidget(title)
        root.addWidget(sub)

        panel = QFrame()
        panel.setObjectName("panel")
        grid = QGridLayout(panel)
        grid.setContentsMargins(20, 20, 20, 20)
        grid.setVerticalSpacing(10)
        grid.setHorizontalSpacing(12)
        s = self._settings

        # Discovered robots
        grid.addWidget(QLabel("Robot"), 0, 0, Qt.AlignRight)
        self.robot_combo = QComboBox()
        self.robot_combo.setMinimumWidth(320)
        self.robot_combo.currentIndexChanged.connect(self._on_pick_robot)
        grid.addWidget(self.robot_combo, 0, 1)
        self.scan_b = QPushButton("Scan")
        self.scan_b.clicked.connect(self._scan)
        grid.addWidget(self.scan_b, 0, 2)

        self.scanbar = QProgressBar()
        self.scanbar.setRange(0, 0)   # indeterminate
        self.scanbar.setVisible(False)
        grid.addWidget(self.scanbar, 1, 1, 1, 2)

        # IP (auto-filled by a pick; editable for manual entry)
        grid.addWidget(QLabel("Robot IP"), 2, 0, Qt.AlignRight)
        self.ip = QLineEdit(s["robot_ip"])
        grid.addWidget(self.ip, 2, 1, 1, 2)
        hint = QLabel("Picked automatically from a scan; or type it if you know it "
                      "(home WiFi = DHCP address, own hotspot = 192.168.12.1).")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        grid.addWidget(hint, 3, 1, 1, 2)

        root.addWidget(panel)

        # Advanced (collapsed): user, password (optional), firmware-tools path
        self.adv_toggle = QToolButton()
        self.adv_toggle.setText("Advanced  ▸")
        self.adv_toggle.setObjectName("ghost")
        self.adv_toggle.setCheckable(True)
        self.adv_toggle.toggled.connect(self._toggle_adv)
        root.addWidget(self.adv_toggle, 0, Qt.AlignLeft)

        self.adv = QFrame()
        self.adv.setObjectName("panel")
        self.adv.setVisible(False)
        ag = QGridLayout(self.adv)
        ag.setContentsMargins(20, 16, 20, 16)
        ag.setVerticalSpacing(10)
        ag.setHorizontalSpacing(12)
        self.user = QLineEdit(s["robot_user"])
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText("only needed for 'Update robot' if SSH keys aren't set up; never saved")
        self.fw_path = QLineEdit(s["firmware_tools_path"])
        adv_rows = [
            ("User", self.user, None),
            ("Root password", self.password, "Optional. Used only this session for 'Update robot'; never written to disk."),
            ("Firmware tools path", self.fw_path, "Your unitree_firmware_tools checkout on this laptop (for 'Update robot')."),
        ]
        r = 0
        for label, field, h in adv_rows:
            ag.addWidget(QLabel(label), r, 0, Qt.AlignRight)
            ag.addWidget(field, r, 1)
            r += 1
            if h:
                hl = QLabel(h)
                hl.setObjectName("muted")
                hl.setWordWrap(True)
                ag.addWidget(hl, r, 1)
                r += 1
        root.addWidget(self.adv)

        # Buttons
        btns = QHBoxLayout()
        setup_b = QPushButton("Setup / check")
        setup_b.setObjectName("ghost")
        setup_b.clicked.connect(self.setup_requested.emit)
        btns.addWidget(setup_b)
        btns.addStretch(1)
        quit_b = QPushButton("Quit")
        quit_b.setObjectName("ghost")
        quit_b.clicked.connect(self.close)
        self.connect_b = QPushButton("Connect")
        self.connect_b.setDefault(True)
        self.connect_b.clicked.connect(self._on_connect)
        btns.addWidget(quit_b)
        btns.addWidget(self.connect_b)
        root.addLayout(btns)

    def _toggle_adv(self, on: bool) -> None:
        self.adv.setVisible(on)
        self.adv_toggle.setText("Advanced  ▾" if on else "Advanced  ▸")

    # --- scanning ----------------------------------------------------------
    def _scan(self) -> None:
        self.scan_b.setEnabled(False)
        self.scanbar.setVisible(True)
        hint = (self.ip.text().strip() or self._settings.get("robot_ip", "")).strip()

        def worker():
            try:
                robots = discover_robots(timeout=3.0, hint_ip=hint)
            except Exception:
                robots = []
            self._scan_done.emit(robots)

        threading.Thread(target=worker, daemon=True, name="unleash-scan").start()

    def _on_scan_done(self, robots: List[Robot]) -> None:
        self._robots = robots
        self.scanbar.setVisible(False)
        self.scan_b.setEnabled(True)
        self.robot_combo.blockSignals(True)
        self.robot_combo.clear()
        if robots:
            for rb in robots:
                self.robot_combo.addItem(rb.label, rb)
            self.robot_combo.addItem("Enter IP manually…", None)
            self.robot_combo.setCurrentIndex(0)
            self.ip.setText(robots[0].ip)
        else:
            self.robot_combo.addItem("No robot found — enter IP manually", None)
        self.robot_combo.blockSignals(False)

    def _on_pick_robot(self, _idx: int) -> None:
        rb = self.robot_combo.currentData()
        if isinstance(rb, Robot):
            self.ip.setText(rb.ip)

    # --- connect -----------------------------------------------------------
    def _selected_sn(self) -> str:
        rb = self.robot_combo.currentData()
        return rb.sn if isinstance(rb, Robot) else ""

    def _on_connect(self) -> None:
        ip = self.ip.text().strip()
        if not ip:
            return
        s = self._settings
        spec = ConnectSpec(
            robot_ip=ip,
            robot_sn=self._selected_sn(),
            robot_user=self.user.text().strip() or "root",
            robot_dir=s["robot_dir"],
            firmware_tools_path=self.fw_path.text().strip(),
            ssh_port=int(s.get("ssh_port", 22) or 22),
        )
        # Persist only the allow-listed, non-secret fields for next time.
        s.update({"robot_ip": ip, "robot_user": spec.robot_user,
                  "firmware_tools_path": spec.firmware_tools_path})
        try:
            config.save_settings(s)
        except Exception:
            pass
        self.connected.emit(spec, self.password.text())
