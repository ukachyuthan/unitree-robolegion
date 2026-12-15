"""Main window: brings up the robot and embeds its Control UI.

The normal path is zero-friction: read the AES key over SSH (key auth), inject
it plus the robot IP into the Control UI so the WebRTC handshake never prompts,
and auto-connect. Deploy (updating the robot's firmware tools) is an optional
toolbar action. Backend work runs on a worker thread; we hop back to the Qt
thread with signals before touching widgets.
"""
from __future__ import annotations

import json
import threading

from PySide6.QtCore import QUrl, Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit,
                               QPushButton, QStackedWidget, QVBoxLayout, QWidget)
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineScript
from PySide6.QtWebEngineWidgets import QWebEngineView

from .. import backend
from ..backend import ConnectSpec, Deployer


class MainWindow(QWidget):
    _log_sig = Signal(str)
    _status_sig = Signal(str)
    _ready_sig = Signal(str)        # control-ui URL to load
    _needdeploy_sig = Signal()      # dashboard not up -> offer/do deploy
    _fail_sig = Signal(str)
    _deploy_done_sig = Signal(bool, str)

    def __init__(self, spec: ConnectSpec, password: str):
        super().__init__()
        self.setWindowTitle(f"Unitree RoboLegion — {spec.robot_ip}")
        self.resize(1200, 820)
        self.spec = spec
        self._password = password or ""

        self._log_sig.connect(self._append_log)
        self._status_sig.connect(lambda s: self.status.setText(s))
        self._ready_sig.connect(self._load_control_ui)
        self._needdeploy_sig.connect(self._on_need_deploy)
        self._fail_sig.connect(self._on_fail)
        self._deploy_done_sig.connect(self._on_deploy_done)

        self._build()
        self._bringup()

    # --- UI ----------------------------------------------------------------
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        bar = QFrame()
        bar.setObjectName("panel")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(14, 8, 14, 8)
        bl.addWidget(QLabel("Unitree RoboLegion"))
        bl.addStretch(1)
        self.status = QLabel("Connecting…")
        self.status.setObjectName("muted")
        bl.addWidget(self.status)

        self.controls_b = QPushButton("Controls")
        self.controls_b.setObjectName("ghost")
        self.controls_b.clicked.connect(self._load_control_ui_current)
        self.controls_b.setEnabled(False)
        self.dash_b = QPushButton("Full dashboard")
        self.dash_b.setObjectName("ghost")
        self.dash_b.clicked.connect(self._load_full_dashboard)
        self.dash_b.setEnabled(False)
        self.update_b = QPushButton("Update robot")
        self.update_b.setObjectName("ghost")
        self.update_b.clicked.connect(self._update_robot)
        for b in (self.controls_b, self.dash_b, self.update_b):
            bl.addWidget(b)
        root.addWidget(bar)

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        # Page 0: progress + log
        prog = QWidget()
        pl = QVBoxLayout(prog)
        pl.setContentsMargins(24, 24, 24, 24)
        head = QLabel(f"Connecting to {self.spec.robot_ip}")
        head.setObjectName("title")
        pl.addWidget(head)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        pl.addWidget(self.log, 1)
        self.stack.addWidget(prog)

        # Page 1: embedded web view (control UI / dashboard)
        self.web = QWebEngineView()
        self.web.page().featurePermissionRequested.connect(self._grant_feature)
        self.stack.addWidget(self.web)

    def _grant_feature(self, origin, feature) -> None:
        # The robot's video/audio arrive as remote WebRTC tracks, but the UI may
        # also ask for mic (push-to-talk). Grant media so nothing silently fails.
        self.web.page().setFeaturePermission(
            origin, feature, QWebEnginePage.PermissionPolicy.PermissionGrantedByUser)

    # --- bring-up (worker thread) ------------------------------------------
    def _bringup(self) -> None:
        threading.Thread(target=self._bringup_worker, daemon=True,
                         name="unleash-bringup").start()

    def _bringup_worker(self) -> None:
        try:
            self._status_sig.emit("Reading key over SSH…")
            self._log_sig.emit("Fetching the robot's AES key over SSH (key auth)…")
            key = backend.fetch_aes_key(self.spec)
            if key:
                self.spec.aes_key = key
                self._log_sig.emit("  ✓ AES key retrieved — WebRTC will connect without a prompt.")
            else:
                self._log_sig.emit("  • Couldn't read the key over SSH (key auth not set up?). "
                                   "The Control UI will ask for it once.")

            self._status_sig.emit("Checking the dashboard…")
            url = backend.control_ui_url(self.spec, timeout=3.0)
            if url:
                self._ready_sig.emit(url)
            else:
                self._needdeploy_sig.emit()
        except Exception as e:  # noqa: BLE001
            self._fail_sig.emit(f"{type(e).__name__}: {e}")

    # --- Qt-thread slots ---------------------------------------------------
    def _append_log(self, line: str) -> None:
        self.log.appendPlainText(line)

    def _install_injection(self, auto_connect: bool) -> None:
        """(Re)install the window.__UNLEASH__ bootstrap so the Control UI picks
        up the IP + AES key and auto-connects. Runs at document creation, before
        the bundle's own scripts."""
        scripts = self.web.page().scripts()
        for existing in list(scripts.find("robolegion-inject")):
            scripts.remove(existing)
        cfg = {
            "ip": self.spec.robot_ip,
            "sn": self.spec.robot_sn or "",
            "aesKey": self.spec.aes_key or "",
            "autoConnect": bool(auto_connect),
        }
        s = QWebEngineScript()
        s.setName("robolegion-inject")
        s.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        s.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        s.setRunsOnSubFrames(True)
        s.setSourceCode("window.__UNLEASH__ = %s;" % json.dumps(cfg))
        scripts.insert(s)

    def _load_control_ui(self, url: str) -> None:
        self._install_injection(auto_connect=True)
        self.web.setUrl(QUrl(url))
        self.stack.setCurrentIndex(1)
        self.status.setText("Connected")
        self.controls_b.setEnabled(True)
        self.dash_b.setEnabled(True)
        self._control_ui_url = url

    def _load_control_ui_current(self) -> None:
        url = getattr(self, "_control_ui_url", None) or backend.control_ui_url(self.spec)
        if url:
            self._load_control_ui(url)

    def _load_full_dashboard(self) -> None:
        url = backend.dashboard_url(self.spec)
        if url:
            # No auto-connect on the full dashboard (it's the settings/admin UI).
            self._install_injection(auto_connect=False)
            self.web.setUrl(QUrl(url))
            self.stack.setCurrentIndex(1)

    def _on_fail(self, detail: str) -> None:
        self._append_log(f"FAILED: {detail}")
        self.status.setText("Error")
        QMessageBox.critical(self, "Connect failed", detail)

    # --- deploy (optional) -------------------------------------------------
    def _on_need_deploy(self) -> None:
        self.status.setText("Dashboard not up")
        self._append_log("The dashboard isn't answering on :8080. It may still be "
                         "booting, or the firmware tools need deploying.")
        choice = QMessageBox.question(
            self, "Dashboard not up",
            "The robot's dashboard isn't responding yet.\n\n"
            "If the robot just powered on, give it a minute and press Controls.\n"
            "Otherwise, deploy the firmware tools to the robot now?",
            QMessageBox.Yes | QMessageBox.No)
        if choice == QMessageBox.Yes:
            self._update_robot()

    def _update_robot(self) -> None:
        self.stack.setCurrentIndex(0)
        self.status.setText("Updating robot…")
        self.update_b.setEnabled(False)
        self._deployer = Deployer(self.spec, log=self._log_sig.emit,
                                  state=self._status_sig.emit)
        self._deployer.set_password(self._password)
        blockers = self._deployer.preflight()
        if blockers:
            for b in blockers:
                self._append_log(f"  • {b}")
            self.update_b.setEnabled(True)
            QMessageBox.warning(self, "Can't update", "\n\n".join(blockers))
            return
        self._deployer.deploy_async(self._deploy_done_sig.emit)

    def _on_deploy_done(self, ok: bool, detail: str) -> None:
        self.update_b.setEnabled(True)
        self._append_log(detail)
        if not ok:
            self.status.setText("Update failed")
            QMessageBox.critical(self, "Update failed", detail)
            return
        self.status.setText("Updated — connecting…")
        # Re-run bring-up: read key, load control UI.
        self._bringup()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt signature
        dep = getattr(self, "_deployer", None)
        if dep:
            dep.cancel()
        super().closeEvent(event)
