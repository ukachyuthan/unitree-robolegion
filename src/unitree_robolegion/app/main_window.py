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
from .camera_overlay import CameraOverlay


class MainWindow(QWidget):
    _log_sig = Signal(str)
    _status_sig = Signal(str)
    _ready_sig = Signal(str)        # control-ui URL to load
    _needdeploy_sig = Signal()      # dashboard not up -> offer/do deploy
    _fail_sig = Signal(str)
    _deploy_done_sig = Signal(bool, str)
    _vr_done_sig = Signal(bool, str)   # headset launch finished (ok, message)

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
        self._vr_done_sig.connect(self._on_vr_done)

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
        self.cam_b = QPushButton("Camera")
        self.cam_b.setObjectName("ghost")
        self.cam_b.setCheckable(True)
        self.cam_b.clicked.connect(self._toggle_camera)
        self.cam_b.setEnabled(False)
        self.dash_b = QPushButton("Full dashboard")
        self.dash_b.setObjectName("ghost")
        self.dash_b.clicked.connect(self._load_full_dashboard)
        self.dash_b.setEnabled(False)
        self.vr_b = QPushButton("VR control")
        self.vr_b.setObjectName("ghost")
        self.vr_b.clicked.connect(self._start_vr)
        self.update_b = QPushButton("Update robot")
        self.update_b.setObjectName("ghost")
        self.update_b.clicked.connect(self._update_robot)
        for b in (self.controls_b, self.cam_b, self.dash_b, self.vr_b, self.update_b):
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
        self.web.loadFinished.connect(self._on_web_loaded)
        self.stack.addWidget(self.web)

        # Native camera overlay (H.264 RTSP) floated over the web view, since
        # QtWebEngine can't decode the robot's H.264 WebRTC video track.
        self.camera = CameraOverlay(self, self.spec.rtsp_url)
        self.camera.closed.connect(lambda: self.cam_b.setChecked(False))
        self._camera_shown_once = False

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
            self._status_sig.emit("Reading robot info over SSH…")
            # The Control UI caches the AES key per serial number and only looks
            # it up when a SN is known, so without the real SN the data2=3
            # handshake prompts '(unknown SN)' even with the key in hand. When
            # discovery didn't carry one (subnet-scan fallback), read it here.
            if not self.spec.robot_sn:
                sn = backend.fetch_sn(self.spec)
                if sn:
                    self.spec.robot_sn = sn
                    self._log_sig.emit(f"  ✓ Serial number: {sn}")
                else:
                    self._log_sig.emit("  • Couldn't read the serial number over SSH; "
                                       "the Control UI may ask for the key once.")

            self._status_sig.emit("Reading key over SSH…")
            self._log_sig.emit("Fetching the robot's AES key over SSH (key auth)…")
            key = backend.fetch_aes_key(self.spec)
            if key:
                self.spec.aes_key = key
                self._log_sig.emit("  ✓ AES key retrieved — WebRTC will connect without a prompt.")
            else:
                self._log_sig.emit("  • Couldn't read the key over SSH (key auth not set up?). "
                                   "The Control UI will ask for it once.")

            self._status_sig.emit("Engaging motion (robot will stand)…")
            self._log_sig.emit("Engaging the motion controller over SSH — the robot will stand up…")
            if backend.engage_motion(self.spec):
                self._log_sig.emit("  ✓ Motion engaged — the robot is drivable.")
            else:
                self._log_sig.emit("  • Couldn't engage motion over SSH (key auth not set up?). "
                                   "If the robot won't drive, it may still be in silent/down mode.")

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
        # Also hide the Control UI's in-page camera bubble: QtWebEngine can't
        # decode the H.264 track so it only ever shows noise here, and we supply
        # a working camera via the native overlay instead.
        src = (
            "window.__UNLEASH__ = %s;\n"
            "(function(){var css='.pip-camera{display:none !important;}';"
            "function add(){var s=document.createElement('style');"
            "s.textContent=css;(document.head||document.documentElement).appendChild(s);}"
            "if(document.head){add();}else{document.addEventListener('DOMContentLoaded',add);}})();"
        ) % json.dumps(cfg)
        s.setSourceCode(src)
        scripts.insert(s)

    def _load_control_ui(self, url: str) -> None:
        self._install_injection(auto_connect=True)
        self.web.setUrl(QUrl(url))
        self.stack.setCurrentIndex(1)
        self.status.setText("Connected")
        self.controls_b.setEnabled(True)
        self.cam_b.setEnabled(True)
        self.dash_b.setEnabled(True)
        self._control_ui_url = url
        # Bring the camera up automatically the first time, so video is there
        # without the user hunting for it (the web bubble can't show H.264).
        if not self._camera_shown_once:
            self._camera_shown_once = True
            self.cam_b.setChecked(True)
            self.camera.show_stream()

    def _toggle_camera(self, checked: bool) -> None:
        if checked:
            self.camera.show_stream()
        else:
            self.camera.hide_stream()

    def _on_web_loaded(self, _ok: bool) -> None:
        # The web view (re)creates its native surface on load; keep the camera
        # overlay stacked above it.
        if self.camera.isVisible():
            self.camera.raise_()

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
            # The settings UI isn't a driving view; put the camera away.
            self.cam_b.setChecked(False)
            self.camera.hide_stream()

    def resizeEvent(self, e):  # noqa: N802 - Qt signature
        super().resizeEvent(e)
        if self.camera.isVisible():
            self.camera._reposition()

    def _on_fail(self, detail: str) -> None:
        self._append_log(f"FAILED: {detail}")
        self.status.setText("Error")
        QMessageBox.critical(self, "Connect failed", detail)

    # --- VR control (Steam Frame headset) ----------------------------------
    def _start_vr(self) -> None:
        """Drive from the headset. Engages motion, makes sure the robot's UDP drive
        bridge is up, then SSH-launches the VR app on the Frame pointed at this
        robot. All the robot/headset plumbing happens here so the user just taps
        the button and puts the headset on."""
        self.vr_b.setEnabled(False)
        self.status.setText("Starting VR control…")
        self._append_log("VR control: engaging motion and launching the headset app…")
        threading.Thread(target=self._vr_worker, daemon=True,
                         name="unleash-vr").start()

    def _vr_worker(self) -> None:
        try:
            if not backend.engage_motion(self.spec):
                self._log_sig.emit("  • Couldn't engage motion over SSH; the robot may "
                                   "not drive. Check SSH key auth to the robot.")
            else:
                self._log_sig.emit("  ✓ Motion engaged.")

            if backend.ensure_drive_bridge(self.spec):
                self._log_sig.emit("  ✓ Drive bridge is running on the robot (UDP).")
            else:
                self._vr_done_sig.emit(
                    False, "Couldn't start the drive bridge on the robot.\n\n"
                    "Deploy the VR feature (go2-vr-drive robot/deploy.sh) first, "
                    "then try again.")
                return

            if not backend.frame_reachable():
                self._vr_done_sig.emit(
                    False, "Can't reach the headset over SSH (frame.local:22).\n\n"
                    "Make sure the Steam Frame is on and on the same WiFi, and that "
                    "SSH key auth to it is set up.")
                return

            self._log_sig.emit("  • Launching the VR app on the headset…")
            if backend.launch_headset_app(self.spec):
                self._vr_done_sig.emit(
                    True, "VR control started. Put the headset on — the robot's "
                    "camera should appear.\n\nLeft trigger accelerates, right trigger "
                    "reverses, turn your head to steer, and press B on the right "
                    "controller to engage.")
            else:
                self._vr_done_sig.emit(
                    False, "The headset app didn't launch. Check /tmp/go2vr.log on "
                    "the Frame.")
        except Exception as e:  # noqa: BLE001
            self._vr_done_sig.emit(False, f"{type(e).__name__}: {e}")

    def _on_vr_done(self, ok: bool, detail: str) -> None:
        self.vr_b.setEnabled(True)
        self._append_log(detail)
        if ok:
            self.status.setText("VR control active")
            QMessageBox.information(self, "VR control", detail)
        else:
            self.status.setText("VR control failed")
            QMessageBox.warning(self, "VR control", detail)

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
        self.cam_b.setChecked(False)
        self.camera.hide_stream()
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
        cam = getattr(self, "camera", None)
        if cam:
            cam.hide_stream()
        # Put the robot back to the safe idle state (sit + silent so it stays down
        # on the next power-on). Run it in a NON-daemon thread so the window closes
        # instantly while the process waits for this to finish before exiting —
        # rather than blocking the UI on SSH, or getting killed as a daemon.
        spec = getattr(self, "spec", None)
        if spec:
            threading.Thread(target=self._release_motion_quietly, args=(spec,),
                             daemon=False, name="unleash-release").start()
        super().closeEvent(event)

    @staticmethod
    def _release_motion_quietly(spec) -> None:
        try:
            # crouch-then-release needs a few seconds; give it room
            backend.release_motion(spec, timeout=14)
        except Exception:  # noqa: BLE001 - best-effort on shutdown
            pass
