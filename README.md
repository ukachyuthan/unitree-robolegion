# Unitree RoboLegion

One window on your laptop to **connect and control** a Unitree Go2. Press
**Connect** — the app finds the robot on your network, brings up its Control UI,
shows the camera, and you drive. No IP to type, no WebRTC key to paste, SSH stays
out of sight.

> ### 🙏 Thanks
> This app wouldn't exist without the people who did the real work. It unlocks
> nothing and renders almost nothing on its own — it just wires their tools into
> one window.
> - **[RoboLegion](https://robolegion.com)** — Konstantin Severov (**legion1581**) —
>   for `unitree_firmware_tools` (the on-robot server) and `unitree_ui` (the Control
>   UI this app embeds: driving, LiDAR, WebRTC).
> - **[UnLeash Lite](https://github.com/a-bissell/UnLeash-Lite)** — **Alex Bissell**
>   — for the Go2 jailbreak that this entire workflow depends on.
> - **[go2-webrtc](https://github.com/tfoldi/go2-webrtc)** — **Tamás Földi (tfoldi)**
>   — for the foundational Go2 WebRTC reverse-engineering.
> - **Bin4ry, h0stile, and legion1581** — for the security research that made any of
>   this possible.
>
> Full attribution and licenses: **[CREDITS.md](CREDITS.md)**. Thank you. 🐾

```
┌──────────────── Unitree RoboLegion (this laptop) ──────────────────┐
│  Setup (first run): check deps, robot, SSH key, dashboard, camera  │
│  Connect window:    scan the LAN, pick your robot (or type IP)     │
│         │                                                          │
│         ▼  (background, no terminal)                               │
│  discover (multicast → subnet scan) ─▶ read SN + AES key over SSH  │
│         │                                                          │
│         ▼  inject { ip, sn, aesKey, autoConnect }                  │
│  embedded Control UI ◀─ QtWebEngine ─ http://<robot>:8080/control-ui/ │
│  native camera  ◀─ PyAV (RTSP over TCP) ── rtsp://<robot>:8551/video  │
│         │                                                          │
│         └─ toolbar: Controls · Camera · Full dashboard · Update robot │
└────────────────────────────────────────────────────────────────────┘
```

You only deal with **settings and controls**. Everything else is automatic.

## How it works
1. **Discover** — the robot announces itself on the LAN (same mechanism the
   official app uses). If your router blocks that multicast, the app falls back to
   a quick **subnet scan** that fingerprints the robot's dashboard — so it's found
   either way, no DHCP reservation needed.
2. **Auto key** — the app reads the robot's **serial** and **WebRTC AES key** over
   SSH (key auth) and injects them, so the handshake never prompts.
3. **Control UI** — the robot's firmware-tools Control UI is embedded and
   auto-connects (driving, LiDAR/voxel map, WASD + arrow-key keyboard control).
4. **Camera** — the Go2 streams **H.264**, which the bundled QtWebEngine can't
   decode, so the in-page video stays blank. RoboLegion instead plays the robot's
   **RTSP** camera in a native overlay (decoded with PyAV, over TCP so
   WiFi packet loss doesn't smear the picture). It pops up top-right on connect; drag it, resize it, or toggle it
   with the **Camera** button.
5. **Update robot** (optional) — a toolbar button runs `deploy.sh` over SSH to push
   a newer `unitree_firmware_tools` build. The only action that might need a
   password, and it is never saved.

## Prerequisites
**This laptop**
- Python **3.10+** with **PySide6 ≥ 6.6** including **pyside6-addons** — this
  provides QtWebEngine (Control UI). Plus `av` (PyAV, camera), `numpy` and `pyyaml`.
  The launcher auto-finds the `unitree-robolegion` or `kineticai-humanoid` conda
  env; override with `ROBOLEGION_PYTHON=/path/to/python`.
- **OpenSSH client** (`ssh`; `ssh-copy-id` for one-click key setup).

**The robot** (RoboLegion drives it; it does not jailbreak it)
- Already **jailbroken (root + SSH)** and running `unitree_firmware_tools` on
  `:8080`, with the camera's RTSP server (`:8551`) and the WebRTC bridge (`:9991`).

**Network** — laptop and robot on the same network (home WiFi, or the robot's own
`Go2_*` hotspot at 192.168.12.1).

## First-time setup
On first run the app opens a **Setup** screen (also under **Setup / check** on the
connect screen). It scans for the robot and checks everything needed for one-click
driving — dependencies, reachability, **SSH key auth**, the dashboard, and the
camera — with a one-line fix for anything red. The main first-time step, installing
an SSH key so nothing ever prompts, is a single **Set up SSH key** button (asks for
the robot's root password once; never saved).

Headless equivalent:
```bash
bin/unitree-robolegion doctor <IP>   # run all checks and print pass/fail + fixes
```

## Run
```bash
bin/unitree-robolegion                  # the app
bin/unitree-robolegion setup            # start on the setup/doctor screen
bin/unitree-robolegion install-desktop  # add to the app menu
bin/unitree-robolegion discover         # headless: list robots on the LAN
bin/unitree-robolegion aeskey <IP>      # headless: read a robot's AES key over SSH
bin/unitree-robolegion preflight <IP>   # headless: check deploy prerequisites
```

On the connect screen the app auto-scans; pick your robot (or type an IP) and press
**Connect**. The password field (under **Advanced**) is optional and only used for
"Update robot" when SSH keys aren't set up — it is never written to disk.

## Controls
- **Drive**: on-screen joysticks, or keyboard — **WASD** = move (forward/back/
  strafe), **arrow keys** = turn/look. Speed slider scales everything.
- **Camera / LiDAR**: the main view is the LiDAR/voxel map; the camera is the
  native overlay (toggle with **Camera**).

## Credits
See the **🙏 Thanks** at the top, and **[CREDITS.md](CREDITS.md)** for full
attribution and licenses — this app is a shell over RoboLegion's tooling and
UnLeash Lite's jailbreak.

See `AGENTS.md` for the module map, the camera/H.264 details, and internals.
