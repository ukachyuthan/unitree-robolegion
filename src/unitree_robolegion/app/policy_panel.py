"""'r24 policy' panel: drive the robot with our own walking policy instead of Unitree's.

The policy runs ON THE ROBOT (the `go2-policy` service from the unitree-locomotion repo); this panel is only its
remote control + dashboard, over UDP :9100. Flow:

    Start service -> Take over (robot lies down, Unitree's mcf stops) -> Stand (our stand-up) -> Walk
    -> drive with WASD (move/sideways) + Left/Right arrows (turn) -> Sit / Stand -> E-STOP (Space) -> Give back to Unitree

Safety lives in the service (faults -> damping, torque bound, slew limit, speed caps). Here:
  * drive packets go out only while a drive key is held; release = the service ramps the command to 0 and stands,
    and a dropped link does the same (the service's 0.3 s dead-man);
  * drive keys only while the panel has keyboard focus (click it); focus elsewhere = no driving;
  * Space is E-STOP whenever the panel is open and we own the robot (application shortcut);
  * closing the window while we own the robot: E-STOP, then the service is stopped (it damps the motors on exit).

Test without a robot: run the service in simulation (unitree-locomotion: deploy/robot/go2_policy_service.py --sim
--view) and start the app with ROBOLEGION_POLICY_HOST=127.0.0.1 (the panel then skips SSH start/stop).
"""
from __future__ import annotations

import json
import os
import socket
import threading
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QFrame, QGridLayout, QLabel, QPushButton, QSlider,
                               QVBoxLayout)

from .. import backend

DRIVE_KEYS = {Qt.Key_W: (1, 0, 0), Qt.Key_S: (-1, 0, 0), Qt.Key_A: (0, 1, 0), Qt.Key_D: (0, -1, 0),
              Qt.Key_Left: (0, 0, 1), Qt.Key_Right: (0, 0, -1)}


class PolicyPanel(QFrame):
    _status_sig = Signal(dict)
    _note_sig = Signal(str)

    def __init__(self, parent, spec):
        super().__init__(parent)
        self.setObjectName("panel")
        self.setFixedWidth(300)
        self.spec = spec
        self.sim_host = os.environ.get("ROBOLEGION_POLICY_HOST", "")
        self.host = self.sim_host or spec.robot_ip
        self.status: dict = {}
        self.t_status = 0.0
        self.held: set = set()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.settimeout(0.5)
        self._status_sig.connect(self._on_status)
        self._note_sig.connect(lambda s: self.note.setText(s))
        self._build()
        threading.Thread(target=self._rx, daemon=True, name="policy-rx").start()
        self.hello = QTimer(self, interval=1000, timeout=lambda: self._send(cmd="hello"))
        self.drive_timer = QTimer(self, interval=33, timeout=self._drive_tick)  # ~30 Hz while a key is held
        self.ui_timer = QTimer(self, interval=250, timeout=self._refresh)
        self.ui_timer.start()
        # Keyboard: the panel itself takes focus (an application-wide Python event filter segfaults inside
        # QtWebEngine). Drive keys work while the panel has focus; clicking elsewhere stops driving (safe side).
        # Space = E-STOP from anywhere in the window via an application shortcut.
        self.setFocusPolicy(Qt.StrongFocus)
        for b in self.findChildren(QPushButton) + self.findChildren(QSlider):
            b.setFocusPolicy(Qt.NoFocus)  # Space must never 'click' a focused button such as Walk
        self.estop_sc = QShortcut(QKeySequence(Qt.Key_Space), parent, context=Qt.ApplicationShortcut,
                                  activated=lambda: self._ours() and self.isVisible() and self.estop())

    # --- UI ----------------------------------------------------------------
    def _build(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 14, 12)
        t = QLabel("r24 policy")
        t.setObjectName("title")
        v.addWidget(t)
        self.where = QLabel(f"{'SIMULATION ' + self.host if self.sim_host else 'on the robot ' + self.host}")
        self.where.setObjectName("muted")
        v.addWidget(self.where)

        self.svc_b = QPushButton("Start service")
        self.svc_b.clicked.connect(self._toggle_service)
        v.addWidget(self.svc_b)

        self.state = QLabel("service: not connected")
        self.state.setWordWrap(True)
        self.state.setStyleSheet("font-size: 15px; font-weight: 600;")
        v.addWidget(self.state)
        self.info = QLabel("")
        self.info.setObjectName("muted")
        self.info.setWordWrap(True)
        v.addWidget(self.info)

        g = QGridLayout()
        self.take_b = QPushButton("Take over")
        self.stand_b = QPushButton("Stand")
        self.walk_b = QPushButton("Walk")
        self.sit_b = QPushButton("Sit")
        self.give_b = QPushButton("Give back to Unitree")
        self.give_b.setObjectName("ghost")
        self.take_b.clicked.connect(lambda: self._send(cmd="takeover"))
        self.stand_b.clicked.connect(lambda: self._send(cmd="stand"))
        self.walk_b.clicked.connect(lambda: self._send(cmd="walk"))
        self.sit_b.clicked.connect(lambda: self._send(cmd="sit"))
        self.give_b.clicked.connect(lambda: self._send(cmd="giveback"))
        g.addWidget(self.take_b, 0, 0, 1, 2)
        g.addWidget(self.stand_b, 1, 0)
        g.addWidget(self.walk_b, 1, 1)
        g.addWidget(self.sit_b, 2, 0, 1, 2)
        g.addWidget(self.give_b, 3, 0, 1, 2)
        v.addLayout(g)

        self.estop_b = QPushButton("E-STOP  (Space)")
        self.estop_b.setMinimumHeight(64)
        self.estop_b.setStyleSheet("QPushButton { background: #d64545; color: white; font-size: 18px; font-weight: 800; }")
        self.estop_b.clicked.connect(self.estop)
        v.addWidget(self.estop_b)

        v.addWidget(QLabel("Speed cap"))
        self.speed = QSlider(Qt.Horizontal)
        self.speed.setRange(1, 10)  # x 0.1 m/s forward; strafe and turn scale with it
        self.speed.setValue(3)
        self.speed.valueChanged.connect(self._send_limits)
        v.addWidget(self.speed)
        self.speed_l = QLabel("")
        self.speed_l.setObjectName("muted")
        v.addWidget(self.speed_l)
        keys = QLabel("Drive: W/S forward/back, A/D step sideways, ←/→ turn.\nClick the panel first. Let go = stops. Space = E-STOP.")
        keys.setObjectName("muted")
        keys.setWordWrap(True)
        v.addWidget(keys)
        self.kbd = QLabel("")
        self.kbd.setObjectName("muted")
        v.addWidget(self.kbd)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        v.addWidget(self.note)
        v.addStretch(1)
        self._send_limits()

    # --- service lifecycle (SSH, robot only) -------------------------------
    def _toggle_service(self):
        if self.sim_host:
            self._note_sig.emit("simulation: start/stop the service yourself (--sim)")
            return
        running = self._alive()
        self.svc_b.setEnabled(False)

        def work():
            if running:
                if self.status.get("owner") == "ours":
                    self._send(cmd="estop")
                    time.sleep(3.0)
                ok = backend.policy_stop(self.spec)
                self._note_sig.emit("service stopped" if ok else "couldn't stop the service over SSH")
            else:
                if not backend.policy_installed(self.spec):
                    self._note_sig.emit("go2-policy is not installed on the robot: run "
                                        "deploy/robot/deploy_robot.sh in unitree-locomotion")
                else:
                    ok = backend.policy_start(self.spec)
                    self._note_sig.emit("service started" if ok else "couldn't start the service over SSH")
        threading.Thread(target=work, daemon=True).start()
        QTimer.singleShot(2500, lambda: self.svc_b.setEnabled(True))

    def start(self):
        self.hello.start()
        self._send(cmd="hello")

    # --- UDP ---------------------------------------------------------------
    def _send(self, **m):
        try:
            self.sock.sendto(json.dumps(m).encode(), (self.host, backend.POLICY_PORT))
        except OSError as e:
            self._note_sig.emit(f"send failed: {e}")

    def _rx(self):
        while True:
            try:
                d, _ = self.sock.recvfrom(4096)
                m = json.loads(d)
            except (socket.timeout, ValueError, OSError):
                continue
            if m.get("type") == "status":
                self._status_sig.emit(m)

    def _on_status(self, m):
        self.status, self.t_status = m, time.time()

    def _alive(self):
        return time.time() - self.t_status < 1.5

    def _send_limits(self):
        vx = self.speed.value() / 10.0
        self.caps = (vx, min(0.5, 0.7 * vx), min(1.0, 2.0 * vx))  # sideways and turn scale with the slider
        self.speed_l.setText(f"forward {self.caps[0]:.2f} m/s · sideways {self.caps[1]:.2f} · turn {self.caps[2]:.1f} rad/s")
        self._send(cmd="limits", vx=self.caps[0], vy=self.caps[1], wz=self.caps[2])

    def estop(self):
        for _ in range(3):  # UDP: say it a few times
            self._send(cmd="estop")

    # --- driving -----------------------------------------------------------
    def _drive_tick(self):
        if not self.held:
            self.drive_timer.stop()
            return
        vx = sum(DRIVE_KEYS[k][0] for k in self.held) * self.caps[0]
        vy = sum(DRIVE_KEYS[k][1] for k in self.held) * self.caps[1]
        wz = sum(DRIVE_KEYS[k][2] for k in self.held) * self.caps[2]
        self._send(cmd="drive", vx=vx, vy=vy, wz=wz)

    def _ours(self):
        return self._alive() and self.status.get("owner") == "ours"

    def keyPressEvent(self, e):  # noqa: N802 - Qt signature
        k = e.key()
        if k in DRIVE_KEYS and self._ours() and self.status.get("mode") == "WALK":
            if not e.isAutoRepeat():
                self.held.add(k)
                if not self.drive_timer.isActive():
                    self.drive_timer.start()
                    self._drive_tick()
            return
        super().keyPressEvent(e)

    def keyReleaseEvent(self, e):  # noqa: N802 - Qt signature
        if e.key() in DRIVE_KEYS:
            if not e.isAutoRepeat():
                self.held.discard(e.key())
            return
        super().keyReleaseEvent(e)

    def focusOutEvent(self, e):  # noqa: N802 - Qt signature
        self.held.clear()  # focus lost while a key is down: stop driving (the service then stands)
        super().focusOutEvent(e)

    def mousePressEvent(self, e):  # noqa: N802 - Qt signature
        self.setFocus()
        super().mousePressEvent(e)

    # --- status display ----------------------------------------------------
    def _refresh(self):
        alive = self._alive()
        s = self.status
        owner, mode = s.get("owner"), s.get("mode")
        if not self.sim_host:
            self.svc_b.setText("Stop service" if alive else "Start service")
        if not alive:
            self.state.setText("service: not connected" + ("" if self.sim_host else " (Start service)"))
            self.info.setText("")
        else:
            who = {"unitree": "Unitree controls the robot", "ours": "OUR POLICY controls the robot",
                   "busy": "handing over…"}.get(owner, owner)
            fault = s.get("fault")
            self.state.setText(f"{who}\nmode: {mode or '—'}" + (f"\nFAULT: {fault}" if fault else ""))
            self.state.setStyleSheet("font-size: 15px; font-weight: 600; color: %s;" %
                                     ("#ff6b6b" if fault else "#5ad1c4" if owner == "ours" else "#e7edf2"))
            bits = [s.get("msg", "")]
            if "tilt_deg" in s:
                bits.append(f"tilt {s['tilt_deg']}°  battery {s.get('soc')}%  motors max {s.get('temp_max')}°C"
                            f"{'  lying' if s.get('lying') else ''}")
            if s.get("cmd") and owner == "ours":
                bits.append(f"command vx {s['cmd'][0]:+.2f} vy {s['cmd'][1]:+.2f} wz {s['cmd'][2]:+.2f}")
            self.info.setText("\n".join(b for b in bits if b))
        self.kbd.setText("keyboard: DRIVING KEYS ACTIVE" if self.hasFocus() else "keyboard: click this panel to drive")
        ours = alive and owner == "ours"
        self.take_b.setEnabled(alive and owner == "unitree")
        self.stand_b.setEnabled(ours and mode in ("PASSIVE", "DAMPING", "SIT"))
        self.walk_b.setEnabled(ours and mode in ("STAND_UP", "WALK"))  # in WALK: resume after a stop
        self.sit_b.setEnabled(ours and mode in ("STAND_UP", "WALK"))
        self.give_b.setEnabled(ours and mode in ("PASSIVE", "DAMPING", "SIT") and bool(s.get("lying")))
        self.estop_b.setEnabled(ours)

    # --- window closing ------------------------------------------------------
    def shutdown(self):
        """Window closing: if our policy owns the robot, E-STOP and stop the service (it damps, then hands back to Unitree)."""
        if self._ours():
            self.estop()
            if not self.sim_host:
                time.sleep(3.0)
                backend.policy_stop(self.spec)
