"""First-run checks and setup helpers.

The app aims to be one-click, but "one-click" assumes a few things are in place:
a Python with the right Qt pieces, a reachable robot, SSH key auth so nothing
prompts, the firmware-tools dashboard up, and the camera stream reachable. This
module runs those checks (headless-testable, no Qt widgets) and can perform the
one genuinely fiddly first-time step for the user: installing an SSH key on the
robot with `ssh-copy-id`.

Nothing here writes a password to disk — `setup_ssh_key` feeds it to ssh through
the in-memory AskpassServer, exactly like the deploy path.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

from . import backend
from .askpass import AskpassServer
from .backend import ConnectSpec


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    fix: str = ""            # human-readable hint when not ok
    action: str = ""         # machine-actionable id: "ssh-key" | "deploy" | ""


@dataclass
class Report:
    checks: List[Check] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(c.ok for c in self.checks)

    @property
    def ready_to_drive(self) -> bool:
        """Enough is in place to connect and see controls + camera."""
        need = {"Robot reachable", "SSH key auth", "Control UI dashboard"}
        by_name = {c.name: c for c in self.checks}
        return all(by_name.get(n) and by_name[n].ok for n in need)


# --- individual checks ------------------------------------------------------

def _check_qt() -> List[Check]:
    out: List[Check] = []
    try:
        import PySide6  # noqa: F401
        from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
        out.append(Check("PySide6 + QtWebEngine", True, "Control UI can be embedded."))
    except Exception as e:  # noqa: BLE001
        out.append(Check("PySide6 + QtWebEngine", False, str(e),
                         fix="pip install 'PySide6>=6.6' (QtWebEngine ships in pyside6-addons)."))
    try:
        from PySide6.QtMultimediaWidgets import QVideoWidget  # noqa: F401
        from PySide6.QtMultimedia import QMediaPlayer  # noqa: F401
        has_ffmpeg = _ffmpeg_plugin_present()
        out.append(Check(
            "QtMultimedia (H.264 camera)", has_ffmpeg,
            "FFmpeg backend present — RTSP H.264 camera will decode."
            if has_ffmpeg else "FFmpeg multimedia plugin not found.",
            fix="" if has_ffmpeg else "Install pyside6-addons so the FFmpeg media plugin is present."))
    except Exception as e:  # noqa: BLE001
        out.append(Check("QtMultimedia (H.264 camera)", False, str(e),
                         fix="pip install pyside6-addons (provides QtMultimedia + the FFmpeg plugin)."))
    return out


def _ffmpeg_plugin_present() -> bool:
    try:
        import PySide6
        base = Path(PySide6.__file__).parent / "Qt" / "plugins" / "multimedia"
        return base.exists() and any("ffmpeg" in p.name for p in base.iterdir())
    except Exception:  # noqa: BLE001
        return False


def _check_tools() -> List[Check]:
    out: List[Check] = []
    has_ssh = bool(shutil.which("ssh"))
    out.append(Check("ssh client", has_ssh,
                     "ssh found." if has_ssh else "ssh is not installed.",
                     fix="" if has_ssh else "Install OpenSSH client (e.g. apt install openssh-client)."))
    has_copy = bool(shutil.which("ssh-copy-id"))
    out.append(Check("ssh-copy-id", has_copy,
                     "Available — one-click key setup works."
                     if has_copy else "Not found; key setup falls back to manual.",
                     fix="" if has_copy else "Install openssh-client; or copy your key manually."))
    return out


def ssh_key_auth_ok(spec: ConnectSpec, timeout: int = 6) -> bool:
    cmd = (["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"ConnectTimeout={timeout}", "-p", str(spec.ssh_port), spec.robot, "echo ok"])
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 4)
        return r.returncode == 0 and "ok" in (r.stdout or "")
    except (subprocess.SubprocessError, OSError):
        return False


def local_pubkey() -> Optional[Path]:
    ssh_dir = Path.home() / ".ssh"
    for name in ("id_ed25519.pub", "id_rsa.pub", "id_ecdsa.pub"):
        p = ssh_dir / name
        if p.exists():
            return p
    return None


def _check_robot(spec: ConnectSpec, include_camera: bool = True) -> List[Check]:
    out: List[Check] = []

    ssh_up = backend.reachable(spec.robot_ip, spec.ssh_port, timeout=4.0)
    out.append(Check("Robot reachable", ssh_up,
                     f"{spec.robot_ip}:{spec.ssh_port} answered."
                     if ssh_up else f"No TCP answer on {spec.robot_ip}:{spec.ssh_port}.",
                     fix="" if ssh_up else "Power the robot on, and put this laptop on the same "
                         "network (home WiFi, or the robot's Go2_* hotspot). Then re-scan."))
    if not ssh_up:
        return out

    key_ok = ssh_key_auth_ok(spec)
    out.append(Check("SSH key auth", key_ok,
                     "Passwordless SSH works — no key/password prompts."
                     if key_ok else "Not set up; the app would prompt for the key/password.",
                     fix="" if key_ok else f"Install your SSH key on the robot "
                         f"(ssh-copy-id {spec.robot}).",
                     action="" if key_ok else "ssh-key"))

    dash = backend.control_ui_url(spec, timeout=3.0)
    out.append(Check("Control UI dashboard", bool(dash),
                     f"Up at {dash}" if dash else "firmware-tools dashboard isn't answering on :8080/:8443.",
                     fix="" if dash else "Deploy the firmware tools to the robot (Update robot / deploy.sh).",
                     action="" if dash else "deploy"))

    if key_ok:
        key = backend.fetch_aes_key(spec)
        out.append(Check("WebRTC AES key", bool(key),
                         "Read over SSH — handshake won't prompt."
                         if key else "Couldn't read /unitree/etc/key/aes_key.bin.",
                         fix="" if key else "The Control UI will ask for the key once; or check the file exists."))
        sn = backend.fetch_sn(spec)
        out.append(Check("Serial number", bool(sn),
                         f"{sn}" if sn else "Couldn't read /unitree/robot/basic/code.",
                         fix="" if sn else "Without it the key cache can't match; the UI may prompt once."))

    if include_camera:
        cam = backend.reachable(spec.robot_ip, spec.rtsp_port, timeout=3.0)
        out.append(Check("Camera stream (RTSP)", cam,
                         f"{spec.rtsp_url} reachable — native camera will play."
                         if cam else f"No answer on {spec.robot_ip}:{spec.rtsp_port} (go2_videohub_rtsp_server).",
                         fix="" if cam else "Check the video_hub RTSP server is running on the robot."))
    return out


def run_checks(spec: ConnectSpec, include_camera: bool = True) -> Report:
    """Full first-run report: environment, tools, then the live robot."""
    rep = Report()
    rep.checks += _check_qt()
    rep.checks += _check_tools()
    rep.checks += _check_robot(spec, include_camera=include_camera)
    return rep


# --- the one automated setup action: install an SSH key ---------------------

def ensure_local_key(log: Callable[[str], None] = lambda s: None) -> Optional[Path]:
    """Return a local public key, generating an ed25519 keypair if none exists."""
    pub = local_pubkey()
    if pub:
        return pub
    if not shutil.which("ssh-keygen"):
        return None
    ssh_dir = Path.home() / ".ssh"
    ssh_dir.mkdir(mode=0o700, exist_ok=True)
    target = ssh_dir / "id_ed25519"
    log(f"No SSH key found — generating {target} …")
    try:
        subprocess.run(["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(target)],
                       capture_output=True, text=True, timeout=30, check=True)
    except (subprocess.SubprocessError, OSError) as e:
        log(f"ssh-keygen failed: {e}")
        return None
    return target.with_suffix(".pub")


def setup_ssh_key(spec: ConnectSpec, password: str,
                  log: Callable[[str], None] = lambda s: None,
                  timeout: int = 40) -> tuple[bool, str]:
    """Install this laptop's SSH key on the robot via ssh-copy-id, feeding the
    password through the in-memory AskpassServer (never on disk or a cmdline).
    Returns (ok, message). After this, key auth makes the app promptless."""
    if ssh_key_auth_ok(spec):
        return True, "SSH key auth already works."
    if not password:
        return False, "Enter the robot's root password once to install the key."
    if not shutil.which("ssh-copy-id"):
        return False, "ssh-copy-id isn't installed on this laptop."

    pub = ensure_local_key(log)
    if not pub:
        return False, "No SSH key and couldn't generate one (ssh-keygen missing?)."

    askpass = AskpassServer(lambda: password,
                            on_prompt=lambda p: log("[ssh] answering password prompt"))
    askpass.start()
    try:
        env = dict(os.environ)
        env.update(askpass.env())
        cmd = ["setsid", "-w", "ssh-copy-id", "-i", str(pub),
               "-o", "StrictHostKeyChecking=accept-new",
               "-p", str(spec.ssh_port), spec.robot]
        if not shutil.which("setsid"):
            cmd = cmd[2:]
        log(f"$ ssh-copy-id -i {pub.name} {spec.robot}")
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env,
                              stdin=subprocess.DEVNULL, timeout=timeout)
        for line in (proc.stdout or "").splitlines() + (proc.stderr or "").splitlines():
            if line.strip():
                log(line.rstrip())
    except (subprocess.SubprocessError, OSError) as e:
        return False, f"ssh-copy-id failed: {e}"
    finally:
        askpass.stop()

    if ssh_key_auth_ok(spec):
        return True, "SSH key installed — passwordless SSH now works."
    return False, "Key copy ran but passwordless SSH still fails (wrong password?)."
