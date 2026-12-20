"""Backend: discovery, AES-key fetch, dashboard probing, and optional deploy.

No Qt here. The normal Connect path needs no password at all: SSH key auth
(ssh-copy-id) is set up once, so we read the robot's AES key over SSH silently
and open the Control UI. Deploy-over-SSH (updating the robot's firmware tools)
is a separate, optional action and is the only thing that may need a password,
fed through our AskpassServer so nothing prompts on a terminal.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from .askpass import AskpassServer

_HEX = set("0123456789abcdefABCDEF")


def reachable(host: str, port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


@dataclass
class ConnectSpec:
    robot_ip: str
    robot_sn: str = ""
    robot_user: str = "root"
    robot_dir: str = "/root/unitree_dev/uniretee_firmware_tools"
    firmware_tools_path: str = ""
    ssh_port: int = 22
    dashboard_ports: tuple = (8080, 8443)   # service default is 8080; probe both
    signaling_port: int = 9991
    rtsp_port: int = 8551                    # go2_videohub_rtsp_server
    camera_path: str = "/video"             # mount point the RTSP server exposes
    aes_key: str = ""

    @property
    def robot(self) -> str:
        return f"{self.robot_user}@{self.robot_ip}"

    @property
    def rtsp_url(self) -> str:
        """The robot's H.264 camera stream. QtWebEngine can't decode H.264, so
        the Control UI's in-page video stays blank; QtMultimedia's FFmpeg backend
        can, so RoboLegion plays this stream in a native overlay instead."""
        return f"rtsp://{self.robot_ip}:{self.rtsp_port}{self.camera_path}"


def _ssh_base(spec: ConnectSpec, batch: bool, timeout: int) -> List[str]:
    cmd = ["ssh"]
    if batch:
        cmd += ["-o", "BatchMode=yes"]
    cmd += ["-o", "StrictHostKeyChecking=accept-new",
            "-o", f"ConnectTimeout={timeout}",
            "-p", str(spec.ssh_port), spec.robot]
    return cmd


def valid_aes_key(key: str) -> bool:
    key = (key or "").strip()
    return len(key) == 32 and all(c in _HEX for c in key)


def fetch_aes_key(spec: ConnectSpec, timeout: int = 8) -> str:
    """Read the robot's WebRTC AES key (/unitree/etc/key/aes_key.bin) over SSH
    using key auth. Returns the 32-char hex key, or '' if it can't (e.g. key
    auth not set up) — in which case the Control UI falls back to prompting."""
    read = ("xxd -p -c 32 /unitree/etc/key/aes_key.bin 2>/dev/null "
            "|| od -An -tx1 /unitree/etc/key/aes_key.bin 2>/dev/null | tr -d ' \\n'")
    cmd = _ssh_base(spec, batch=True, timeout=timeout) + [read]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5)
    except (subprocess.SubprocessError, OSError):
        return ""
    key = (out.stdout or "").strip().replace("\n", "").replace("\r", "")
    return key.lower() if valid_aes_key(key) else ""


def fetch_sn(spec: ConnectSpec, timeout: int = 8) -> str:
    """Read the robot's serial number (/unitree/robot/basic/code) over SSH.

    The Control UI caches the AES key per SN and only looks it up when a SN is
    known (`sn ? getCachedAesKey(sn) : null`), so a correct SN is what makes the
    data2=3 handshake silent instead of prompting '(unknown SN)'. Returns '' if
    it can't read it (e.g. key auth not set up)."""
    read = ("cat /unitree/robot/basic/code 2>/dev/null "
            "|| sudo cat /unitree/robot/basic/code 2>/dev/null")
    cmd = _ssh_base(spec, batch=True, timeout=timeout) + [read]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5)
    except (subprocess.SubprocessError, OSError):
        return ""
    sn = (out.stdout or "").strip().split("\n")[0].strip()
    # SNs are short alphanumeric codes; guard against error text leaking through.
    if sn and len(sn) <= 32 and all(c.isalnum() for c in sn):
        return sn
    return ""


# Motion engage/release over SSH --------------------------------------------
#
# The robot ships configured to stand the moment its motion controller (mcf) is
# selected, and our robot-side `unitree-posture` service keeps it crouched at boot
# by holding motion_switcher in "silent" mode (no mode auto-selected) unless the
# allow-flag below is present. So to actually drive, the app engages motion on
# connect and releases it on disconnect.
# The session flag lives in /run (tmpfs, cleared on every boot) so a crash that
# skips release_motion can never leave a stale flag that survives a reboot.
_ALLOW_FLAG = "/run/unitree_allow_mcf"
_TSCLI = "/unitree/sbin/tscli"
# Robot-side DDS helper (installed by the unitree-posture feature). Used to send a
# StandDown so the robot CROUCHES before we release the motion mode — releasing
# straight from standing makes the motors go passive and the robot FALLS.
_DDS = "/usr/local/sbin/unitree-dds.py"
_SPORT_STANDDOWN = 1005


def _ssh_run(spec: ConnectSpec, remote_cmd: str, timeout: int = 12) -> bool:
    """Run a shell command on the robot over SSH (key auth). True on exit 0."""
    cmd = _ssh_base(spec, batch=True, timeout=timeout) + [remote_cmd]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5)
        return out.returncode == 0
    except (subprocess.SubprocessError, OSError):
        return False


def engage_motion(spec: ConnectSpec, timeout: int = 12) -> bool:
    """Make the robot drivable: drop the session allow-flag (so the posture service
    won't put it back down) and select the mcf motion mode. The robot STANDS UP as
    a result. Crucially this does NOT disable silent mode — an explicit `select`
    engages motion even with silent on — so if the app dies without releasing, the
    next power-on still stays crouched. Returns True if the SSH command succeeded."""
    cmd = f"touch {_ALLOW_FLAG}; {_TSCLI} select mcf"
    return _ssh_run(spec, cmd, timeout=timeout)


def release_motion(spec: ConnectSpec, timeout: int = 14) -> bool:
    """Put the robot back to the safe idle state GENTLY. The robot is usually standing
    when we get here, so order matters:

      1. StandDown (sport 1005) — mcf lowers the robot to a crouch while still engaged.
      2. wait for it to settle.
      3. stopservice mcf — motors relax from the crouch (a gentle rest on the ground).
      4. setsilent 1 + clear the session flag so the next power-on stays down.

    We deliberately do NOT use `tscli release 1`: motion_switcher's Release runs
    `basic_demarcate Start_Move_zero_position`, which splays the legs to a zero pose
    (the "played out on the ground" look). `stopservice mcf` from a crouch is the
    gentle path (the same one the robot-side posture service uses). Returns True on
    SSH success."""
    crouch = (f"[ -f {_DDS} ] && /usr/bin/python3 {_DDS} sport {_SPORT_STANDDOWN} 2>/dev/null; "
              f"sleep 3")
    cmd = (f"{crouch}; /unitree/sbin/mscli stopservice mcf; "
           f"{_TSCLI} setsilent 1; rm -f {_ALLOW_FLAG}")
    return _ssh_run(spec, cmd, timeout=timeout)


# VR control (Steam Frame headset) ------------------------------------------
#
# "VR control" drives the robot from the Valve Steam Frame: the robot's camera is
# streamed into the headset, head yaw steers, and the controller triggers drive.
# The headset app (go2-vr-drive) talks to a small UDP->DDS "drive bridge" running
# on the robot (systemd unit below, UDP :9000). Pressing the VR button engages
# motion, makes sure that bridge is up, and SSH-launches the headset app on the
# Frame pointed back at this robot. Everything goes through this app — the user
# never has to touch the headset's shell.
_DRIVE_BRIDGE_UNIT = "go2-drive-bridge.service"
_DRIVE_UDP_PORT = int(os.environ.get("GO2_DRIVE_PORT", "9000"))
# The Frame is a separate SteamOS device on the same WiFi. Host/user/launcher are
# env-overridable so a different headset or install path needs no code change.
# (Its stale ssh-config 'Host frame' points at an old subnet; default to mDNS.)
_FRAME_HOST = os.environ.get("GO2_FRAME_HOST", "frame.local")
_FRAME_USER = os.environ.get("GO2_FRAME_USER", "steamos")
# Launcher installed on the Frame by headset/deploy_frame.sh — it sets up the
# OpenXR/graphics environment and execs the exported Godot binary, passing through
# the --robot/--port args we hand it.
_FRAME_LAUNCHER = os.environ.get("GO2_FRAME_LAUNCHER", "~/go2-vr-drive/run_vr.sh")
# The app is registered on the Frame as a Non-Steam VR title so Steam/gamescope
# present it as the scene app (no dashboard overlay in the way). Launching through
# Steam is the clean path; this is the shortcut's rungameid (see headset/steam/).
# The robot IP/port are baked into the shortcut's launch options, so the URL path
# assumes the usual robot; the raw-launcher fallback passes the current IP.
_FRAME_RUNGAMEID = os.environ.get("GO2_FRAME_RUNGAMEID", "16866457113977683968")


def ensure_drive_bridge(spec: ConnectSpec, timeout: int = 12) -> bool:
    """Make sure the robot-side UDP drive bridge is running. It's a systemd unit
    (deployed with the VR feature), so this is a no-op restart if it's already up.
    Returns True on SSH success."""
    cmd = (f"systemctl is-active --quiet {_DRIVE_BRIDGE_UNIT} "
           f"|| systemctl restart {_DRIVE_BRIDGE_UNIT}")
    return _ssh_run(spec, cmd, timeout=timeout)


def push_drive_config(spec: ConnectSpec, cfg: dict) -> bool:
    """Send drive settings (speed limits + obstacle avoidance) to the robot's drive
    bridge over UDP, so they're applied before the VR drive starts. Best-effort
    (UDP, no ack). cfg keys: max_fwd, max_back, max_lat, max_yaw, avoid (bool)."""
    try:
        payload = dict(cfg)
        payload["cmd"] = "config"
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.sendto(json.dumps(payload).encode("utf-8"), (spec.robot_ip, _DRIVE_UDP_PORT))
        s.close()
        return True
    except OSError:
        return False


def _frame_ssh_base(timeout: int) -> List[str]:
    return ["ssh", "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"ConnectTimeout={timeout}", f"{_FRAME_USER}@{_FRAME_HOST}"]


def frame_reachable(timeout: float = 4.0) -> bool:
    """True if the headset's SSH port answers (so we can launch the app on it)."""
    return reachable(_FRAME_HOST, 22, timeout=timeout)


def launch_headset_app(spec: ConnectSpec, timeout: int = 25) -> bool:
    """Launch the VR app on the Frame through Steam — the same path that presents it
    cleanly when launched from the Steam library. Any prior instance is killed first
    so Steam does a FRESH launch instead of a "Resume game" that sits on "waiting".
    Detached. Returns True if the launch command was accepted over SSH."""
    # Kill only by exact process name (-x). Do NOT `pkill -f` a pattern that also
    # appears in this very command line — it matches the remote shell itself and
    # kills the ssh session (ssh then returns 255 -> "couldn't launch"). ffmpeg is
    # cleaned by run_vr.sh on the fresh start anyway. Killing go2vrdrive makes Steam
    # see the title as stopped, so rungameid does a FRESH launch (not "Resume").
    # End with `echo; exit 0`: a bare trailing `&` also makes ssh return 255.
    kill = "pkill -9 -x go2vrdrive 2>/dev/null; sleep 3"
    launch = (f'setsid steam "steam://rungameid/{_FRAME_RUNGAMEID}" '
              f">/tmp/go2_launch.log 2>&1 </dev/null &")
    remote = f"{kill}; {launch} echo launched; exit 0"
    cmd = _frame_ssh_base(timeout) + [remote]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 5)
        return out.returncode == 0
    except (subprocess.SubprocessError, OSError):
        return False


def control_ui_url(spec: ConnectSpec, timeout: float = 3.0) -> Optional[str]:
    """If the dashboard is already up, return the Control-UI URL to embed."""
    for port in spec.dashboard_ports:
        if reachable(spec.robot_ip, port, timeout=timeout):
            return f"http://{spec.robot_ip}:{port}/control-ui/"
    return None


def dashboard_url(spec: ConnectSpec, timeout: float = 3.0) -> Optional[str]:
    """The firmware-tools dashboard (full UI, needs login) if it is up."""
    for port in spec.dashboard_ports:
        if reachable(spec.robot_ip, port, timeout=timeout):
            return f"http://{spec.robot_ip}:{port}/"
    return None


class Deployer:
    """Runs deploy.sh --run over SSH (the optional 'Update robot' action).

    The password (if any) lives only here, in memory. With SSH key auth set up,
    no password is needed and this just works.
    """

    def __init__(self, spec: ConnectSpec,
                 log: Optional[Callable[[str], None]] = None,
                 state: Optional[Callable[[str], None]] = None):
        self.spec = spec
        self._log = log or (lambda s: None)
        self._state = state or (lambda s: None)
        self._password: Optional[str] = None
        self._askpass: Optional[AskpassServer] = None
        self._thread: Optional[threading.Thread] = None
        self.cancelled = False

    def set_password(self, pw: Optional[str]) -> None:
        self._password = pw or None

    def _get_password(self) -> Optional[str]:
        return None if self.cancelled else self._password

    def preflight(self) -> List[str]:
        out: List[str] = []
        fw = Path(self.spec.firmware_tools_path)
        if not (fw / "deploy.sh").exists():
            out.append(f"No deploy.sh under {fw}. Set the firmware-tools path to your "
                       f"unitree_firmware_tools checkout.")
        if not shutil.which("ssh"):
            out.append("ssh is not installed on this laptop.")
        if not reachable(self.spec.robot_ip, self.spec.ssh_port, timeout=4.0):
            out.append(f"Can't reach SSH on {self.spec.robot_ip}:{self.spec.ssh_port}.")
        return out

    def deploy_async(self, on_done: Callable[[bool, str], None]) -> None:
        self._thread = threading.Thread(
            target=self._deploy, args=(on_done,), daemon=True, name="unleash-deploy")
        self._thread.start()

    def _deploy(self, on_done: Callable[[bool, str], None]) -> None:
        try:
            self._state("deploying")
            self._askpass = AskpassServer(
                self._get_password,
                on_prompt=lambda p: self._log("[ssh] answering password prompt"))
            self._askpass.start()
            rc = self._run_deploy()
            if rc != 0:
                self._state("error")
                on_done(False, f"Deploy failed (exit {rc}). See the log above.")
                return
            self._state("ready")
            on_done(True, "Deploy complete.")
        except Exception as e:  # noqa: BLE001 - surface anything to the UI
            self._state("error")
            on_done(False, f"{type(e).__name__}: {e}")
        finally:
            if self._askpass:
                self._askpass.stop()
                self._askpass = None

    def _run_deploy(self) -> int:
        env = dict(os.environ)
        env.update(self._askpass.env())
        env["ROBOT"] = self.spec.robot
        env["ROBOT_DIR"] = self.spec.robot_dir
        env["SSH_PORT"] = str(self.spec.ssh_port)
        env["GIT_SSH_COMMAND"] = "ssh -o StrictHostKeyChecking=accept-new"
        deploy = str(Path(self.spec.firmware_tools_path) / "deploy.sh")
        cmd = ["setsid", "-w", "bash", deploy, "--run"]
        if not shutil.which("setsid"):
            cmd = ["bash", deploy, "--run"]
        self._log(f"$ ROBOT={self.spec.robot} ROBOT_DIR={self.spec.robot_dir} bash deploy.sh --run")
        proc = subprocess.Popen(
            cmd, cwd=self.spec.firmware_tools_path, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, text=True, bufsize=1)
        assert proc.stdout is not None
        for line in proc.stdout:
            if self.cancelled:
                proc.terminate()
                break
            self._log(line.rstrip("\n"))
        return proc.wait()

    def cancel(self) -> None:
        self.cancelled = True
