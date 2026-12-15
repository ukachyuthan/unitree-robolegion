"""Settings, kept in ~/.config/unitree-robolegion/config.yaml (readable only by you).

The robot PASSWORD is never written here. It lives only in memory for the life of
the process (see Orchestrator). We persist the address, user, install dir and the
last-used AES key hint only if the user opts in.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any, Dict

try:
    import yaml
except Exception:  # pragma: no cover - yaml is a dependency but degrade gracefully
    yaml = None

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "unitree-robolegion"
CONFIG_PATH = CONFIG_DIR / "config.yaml"

DEFAULTS: Dict[str, Any] = {
    # The Go2 Air is WiFi-only; on its own access point the robot is 192.168.12.1.
    # On a home network it gets a DHCP address; the wired default is 192.168.123.161.
    "robot_ip": "192.168.12.1",
    "robot_user": "root",
    # Where the firmware tools live ON the robot (install path varies; this is
    # the one in use on this robot). Only used by the optional "Update robot".
    "robot_dir": "/root/unitree_dev/uniretee_firmware_tools",
    "dashboard_port": 8443,  # firmware webapp default service port is 8080; we probe both
    "signaling_port": 9991,
    "ssh_port": 22,
    # Absolute path to the firmware-tools checkout on THIS laptop that we deploy.
    "firmware_tools_path": str(Path.home() / "unitree_firmware_tools"),
    "aes_key": "",            # per-device key for fw >= 1.1.15; not a secret password
    "remember_aes_key": False,
}

# Keys we are willing to persist. "password" is deliberately absent.
PERSIST_KEYS = {"robot_ip", "robot_user", "robot_dir", "firmware_tools_path",
                "remember_aes_key"}


def load_settings() -> Dict[str, Any]:
    s = dict(DEFAULTS)
    if yaml and CONFIG_PATH.exists():
        try:
            loaded = yaml.safe_load(CONFIG_PATH.read_text()) or {}
            s.update({k: v for k, v in loaded.items() if k in DEFAULTS})
        except Exception:
            pass
    if s.get("remember_aes_key") and yaml and CONFIG_PATH.exists():
        try:
            loaded = yaml.safe_load(CONFIG_PATH.read_text()) or {}
            s["aes_key"] = loaded.get("aes_key", "")
        except Exception:
            pass
    return s


def save_settings(s: Dict[str, Any]) -> None:
    """Persist only the allow-listed keys. Never the password."""
    if not yaml:
        return
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    out = {k: s[k] for k in PERSIST_KEYS if k in s}
    if s.get("remember_aes_key"):
        out["aes_key"] = s.get("aes_key", "")
    CONFIG_PATH.write_text(yaml.safe_dump(out, sort_keys=True))
    try:
        os.chmod(CONFIG_PATH, stat.S_IRUSR | stat.S_IWUSR)  # 0600 — only you
    except OSError:
        pass
