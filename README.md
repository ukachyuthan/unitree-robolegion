# Unitree RoboLegion

One window on your laptop to **connect and control** a Unitree Go2. Press
**Connect** — the app finds the robot on your network, brings up its Control UI,
and you drive. No IP to type, no WebRTC key to paste, SSH stays out of sight.

```
┌──────────────── Unitree RoboLegion (this laptop) ─────────────────┐
│  Connect window:  scans the LAN, pick your robot (or type IP)  │
│         │                                                      │
│         ▼  (background, no terminal)                           │
│  discover (multicast) ─▶ read AES key over SSH (key auth)      │
│         │                                                      │
│         ▼  inject { ip, sn, aesKey, autoConnect }              │
│  embedded Control UI ◀─ QtWebEngine ─ http://<robot>:8080/control-ui/ │
│         │                                                      │
│         └─ toolbar: Controls · Full dashboard · Update robot   │
└───────────────────────────────────────────────────────────────┘
```

You only deal with **settings and controls**. Everything else is automatic.

## How it works
1. **Discover** — the robot announces itself on the LAN (same mechanism the official
   app uses), so the app finds it by serial regardless of its DHCP address.
2. **Auto key** — the app reads the robot's WebRTC AES key over SSH (key auth) and
   injects it, so the handshake never prompts.
3. **Control UI** — the robot's firmware-tools Control UI is embedded and auto-connects.
4. **Update robot** (optional) — a toolbar button runs `deploy.sh` over SSH to push a
   newer `unitree_firmware_tools` build. This is the only action that might need a
   password, and it is never saved.

## Prerequisites
- The robot is **already jailbroken (root + SSH)** and running `unitree_firmware_tools`
  (served on `:8080`). Unitree RoboLegion drives it; it does not jailbreak it.
- **SSH key auth** to the robot (`ssh-copy-id root@<robot>`) — enables the no-password,
  no-key-prompt flow. Without it, the Control UI will ask for the key once, and
  "Update robot" will ask for the password.
- For "Update robot": your `unitree_firmware_tools` checkout on this laptop (carries
  `deploy.sh` and the built Control UI). Set its path under **Advanced**.
- A Python with **PySide6 + QtWebEngine**. The launcher auto-finds the
  `unitree-robolegion` or `kineticai-humanoid` conda env; override with
  `ROBOLEGION_PYTHON`.

## Run
```bash
bin/unitree-robolegion                  # the app
bin/unitree-robolegion install-desktop  # add to the app menu
bin/unitree-robolegion discover         # headless: list robots on the LAN
bin/unitree-robolegion aeskey <IP>      # headless: read a robot's AES key over SSH
bin/unitree-robolegion preflight <IP>   # headless: check deploy prerequisites
```

On the connect screen: the app auto-scans; pick your robot (or type an IP) and press
**Connect**. The password field (under **Advanced**) is optional and only used for
"Update robot" when SSH keys aren't set up — it is never written to disk.

See `AGENTS.md` for the module map and internals.
