# UnLeash Studio

One window on your laptop to **connect, deploy and control** a Unitree Go2. You
type the robot's address and root password once; everything else — the SSH sync,
the dashboard bring-up — runs in the background. The robot's dashboard (Overview,
**Control** with the movement-speed slider, Services, Secondary-development unlock)
appears embedded in the app.

```
┌──────────────── UnLeash Studio (this laptop) ────────────────┐
│  Connect window:  robot IP · root password (not saved)       │
│         │                                                     │
│         ▼  (background, no terminal)                          │
│  preflight ──▶ deploy.sh --run  ──SSH──▶ robot :8080 up       │
│         │        (askpass feeds the password)                 │
│         ▼                                                     │
│  embedded dashboard  ◀── QtWebEngine ──  http://<robot>:8080/ │
└──────────────────────────────────────────────────────────────┘
```

## Prerequisites

- The robot is **already jailbroken (root + SSH)** — UnLeash Studio configures and
  drives it, it does not jailbreak it. (Use UnLeash-Lite for that first.)
- Your `unitree_firmware_tools` checkout is on this laptop (it carries `deploy.sh`
  and the built Control UI). Point the app at it on the connect screen.
- A Python with **PySide6 + QtWebEngine**. The launcher auto-finds the
  `unleash-studio` or `kineticai-humanoid` conda env; override with
  `UNLEASH_STUDIO_PYTHON`.

## Run

```bash
bin/unleash-studio                 # the app
bin/unleash-studio preflight       # headless reachability check (uses saved IP)
bin/unleash-studio install-desktop # add to the app menu
```

On the connect screen:

- **Robot IP** — the Go2 Air on its own WiFi is `192.168.12.1`; on your home
  network use its DHCP address; wired is `192.168.123.161`.
- **Root password** — used for SSH this session only, **never written to disk**.
- **Firmware tools path** — your `unitree_firmware_tools` checkout.
- **AES key** — only for firmware ≥ 1.1.15; blank otherwise.

Press **Connect**. The log pane shows the sync + bring-up; when the dashboard
answers, the window switches to it.

## How the password stays off disk

SSH never prompts on a terminal: an in-memory **askpass socket** (`askpass.py`)
answers ssh's password request via `SSH_ASKPASS`. The password lives only in the
running process. Only the robot address, user, install dir and (if you tick the box)
the AES key are saved, to `~/.config/unleash-studio/config.yaml` (mode 0600).

## Safety

Deploy restarts services on the robot, which can bounce the control stack and
release motors. Lay the dog down / hoist it before connecting, and keep the
battery kill within reach. Low-level motor behaviour is your responsibility.
