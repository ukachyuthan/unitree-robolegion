# AGENTS.md — unitree-robolegion

A desktop app (PySide6 + QtWebEngine + QtMultimedia) that connects to a Unitree
Go2 and drives it in **one window**. Goal: **press Connect → it finds the robot,
brings up the Control UI, shows the camera, and you only deal with settings +
controls.** SSH/deploy/keys stay hidden.

Repo: `git@github.com:ukachyuthan/unitree-robolegion.git` (remote `origin`,
branch `master`). No `gh` CLI on this machine — open PRs in the browser.

---

## The one-click flow
1. **Discover** the robot (`discover.py`):
   - First try **UDP multicast** — the same announce the official app uses
     (`discover()`), which carries the serial and works regardless of DHCP address.
   - If multicast is blocked (common on prosumer routers, incl. this user's
     10.0.0.0/12 network), fall back to a **subnet fingerprint scan**
     (`scan_subnet()` / `is_fwtools_host()`): probe the local /24(s) + the last
     known IP for a `Server: fwtools/...` HTTP header on :8080.
     `discover_robots(hint_ip=...)` runs both in order.
2. **Read robot info over SSH** (key auth, no password):
   - `backend.fetch_sn()` reads `/unitree/robot/basic/code` → serial number.
   - `backend.fetch_aes_key()` reads `/unitree/etc/key/aes_key.bin` → 32-hex key.
   - **Both matter**: the Control UI caches the AES key *per serial* and only
     looks it up when a SN is known (`sn ? getCachedAesKey(sn) : null`). Inject the
     key without the real SN and it still prompts "(unknown SN)". The subnet scan
     doesn't carry a SN, so `main_window` reads it over SSH before injecting.
3. **Embed the Control UI** (`http://<ip>:8080/control-ui/`) in a `QWebEngineView`,
   injecting at document creation (`MainWindow._install_injection`):
   `window.__UNLEASH__ = { ip, sn, aesKey, autoConnect:true }`. The control UI
   auto-connects with no AES-key prompt (unitree_ui `tryUnleashAutoConnect`).
   The same injection hides the web UI's own camera bubble (see camera note).
4. **Camera** — a native overlay, not the web bubble (see next section).
5. **Deploy is optional** — "Update robot" runs `deploy.sh --run` over SSH
   (`backend.Deployer`), the only action that may need a password.

---

## Camera: why it's a native overlay (important)
The Go2 front camera streams **H.264** over WebRTC. The **PyPI PySide6 QtWebEngine
build ships without the proprietary H.264 decoder** — its WebRTC receive codecs are
VP8/VP9/AV1 only (verify: `RTCRtpReceiver.getCapabilities('video')`). So the
Control UI's in-page camera negotiates the track but renders nothing; **driving
works because the data channel is codec-independent.**

Fix (`app/camera_overlay.py`): play the robot's **RTSP H.264 mirror**
(`go2_videohub_rtsp_server`, `rtsp://<ip>:8551/video`) in a native `QVideoWidget`.
QtMultimedia uses a **separate FFmpeg backend that _does_ decode H.264** (only
QtWebEngine's internal codecs are stripped). The overlay:
- is a native window (`WA_NativeWindow`) + `raise_()` so it stacks **above** the
  QWebEngineView surface (a plain painted widget would hide behind it on X11);
- auto-shows top-right on connect, is draggable, has a size toggle, auto-retries
  on RTSP drop; re-raised on web `loadFinished`.
- `ConnectSpec.rtsp_url` builds the URL (`rtsp_port=8551`, `camera_path=/video`).

If overlay compositing ever fails on a given display, the fallback is a
side-by-side split (web view + camera) instead of an overlay.

---

## First-run setup / doctor (`diagnostics.py`, `app/setup_window.py`)
Shown automatically on first run (no `~/.config/unitree-robolegion/config.yaml`
yet), from the connect screen's **Setup / check** button, or `… setup`.
- `diagnostics.run_checks(spec)` → a `Report` of `Check(name, ok, detail, fix,
  action)` covering: PySide6+QtWebEngine, QtMultimedia+FFmpeg plugin, ssh &
  ssh-copy-id, robot reachable, **SSH key auth**, Control UI dashboard, AES key,
  serial number, RTSP camera. Headless: `… doctor [IP]`.
- The one automated fix: **Set up SSH key** → `diagnostics.setup_ssh_key()` runs
  `ssh-copy-id` (generating an ed25519 key if none), feeding the root password
  **once** through the in-memory `AskpassServer` (never on disk/cmdline).
- `Report.ready_to_drive` = robot reachable + SSH key auth + dashboard up.

---

## Prerequisites
**On this laptop**
- Python **3.10+** with **PySide6 ≥ 6.6** incl. **pyside6-addons** (provides
  QtWebEngine *and* QtMultimedia + the FFmpeg media plugin — the camera needs it).
  Here: `~/miniconda3/envs/kineticai-humanoid/bin/python` (PySide6 6.7.3). The
  launcher auto-finds the `unitree-robolegion` or `kineticai-humanoid` conda env;
  override with `ROBOLEGION_PYTHON`. `pyyaml` for config.
- **OpenSSH client** (`ssh`, and `ssh-copy-id` for one-click key setup).
- **SSH key auth** to the robot (the Setup button installs it) — enables the
  no-password, no-key-prompt flow. Without it the Control UI asks for the key once
  and "Update robot" asks for the password.
- For "Update robot" only: a local `unitree_firmware_tools` checkout (carries
  `deploy.sh` + the built Control UI); set its path under **Advanced**.

**On the robot** (not done by this app)
- Already **jailbroken (root + SSH)** and running **`unitree_firmware_tools`** on
  `:8080` (serves `/control-ui/` and the `/robot-api/` WebRTC proxy).
- `go2_videohub_rtsp_server` running (ships with firmware) → camera on `:8551`.
- The WebRTC jailbreak bridge `xfkTon` on `:9991` (handles con_notify/con_ing).

**Network**: laptop and robot on the same L2 (home WiFi, or the robot's `Go2_*`
hotspot at 192.168.12.1). Multicast may be filtered — the subnet scan covers it.

---

## Modules (`src/unitree_robolegion/`)
- `discover.py` — `discover()` (multicast) + `scan_subnet()`/`is_fwtools_host()`
  (fingerprint fallback) + `discover_robots(hint_ip)`. `Robot(sn, ip)`.
- `backend.py` — `ConnectSpec` (incl. `rtsp_url`), `fetch_sn`, `fetch_aes_key`,
  `control_ui_url`/`dashboard_url` (probe :8080/:8443), `reachable`, `Deployer`
  (optional deploy; password in-memory only).
- `diagnostics.py` — `run_checks` → `Report`/`Check`; `setup_ssh_key`,
  `ssh_key_auth_ok`, `ensure_local_key`. No Qt.
- `askpass.py` — unix-socket `SSH_ASKPASS` helper so ssh never prompts on a tty;
  feeds the in-memory password. Env key stays `UNLEASH_ASKPASS` (internal).
- `config.py` — `~/.config/unitree-robolegion/config.yaml` (0600). `PERSIST_KEYS`
  **excludes password**. `robot_dir` default `/root/unitree_dev/uniretee_firmware_tools`.
- `app/connect_window.py` — auto-scans (robust discovery), pick-a-robot combo +
  manual IP, Advanced (user / optional password / fw path), **Setup / check** button.
- `app/setup_window.py` — first-run doctor (checklist + Set up SSH key).
- `app/main_window.py` — bring-up worker (SN → key → dashboard), `__UNLEASH__`
  injection (+ hides `.pip-camera`), toolbar (Controls / **Camera** / Full
  dashboard / Update robot), native `CameraOverlay`, grants WebRTC media perm.
- `app/camera_overlay.py` — native RTSP H.264 camera panel (QVideoWidget).
- `app/main.py` (setup→connect→main flow), `__main__.py` (CLI), `app/theme.py`.

---

## Run / test
```
bin/unitree-robolegion                   # the app
bin/unitree-robolegion install-desktop   # add to the app menu
python -m unitree_robolegion setup       # app, starting on the setup/doctor
python -m unitree_robolegion doctor [IP] # headless: run all first-run checks
python -m unitree_robolegion discover    # headless: list robots (multicast + scan)
python -m unitree_robolegion aeskey IP   # headless: read AES key over SSH
python -m unitree_robolegion preflight IP
```
Offscreen smoke test: `QT_QPA_PLATFORM=offscreen`,
`QTWEBENGINE_CHROMIUM_FLAGS="--no-sandbox --disable-gpu"`; construct
`ConnectWindow`/`SetupWindow`/`MainWindow`, feed `diagnostics.Report`, assert the
`robolegion-inject` script carries IP + SN + AES key + `"autoConnect": true`, and
that `CameraOverlay` decodes frames from the live RTSP URL (34 frames @1280×720
when the robot is up).

---

## Security
- Robot root password **never persisted** — in memory for the process only, and
  only needed for "Update robot" / the one-time SSH-key install if keys aren't set.
- The AES key is the robot's own **WebRTC key** (not an account credential), read
  over SSH key auth and injected into the embedded page.
- `ssh-copy-id` / deploy feed the password via `AskpassServer` (unix socket, in
  memory), never on a command line or disk.

## Depends on (sibling repos)
- `unitree_firmware_tools` on the robot (serves `/control-ui/`, `/robot-api/`);
  its `deploy.sh` is what "Update robot" runs.
- `unitree_ui` provides the Control UI, the `window.__UNLEASH__` auto-connect hook,
  and WASD/arrow keyboard driving.

## Credits (keep accurate)
This app is a shell over upstream work — credit it, don't claim it. See
**`CREDITS.md`**. In short: `unitree_firmware_tools` + `unitree_ui` are
**RoboLegion** (Konstantin Severov / legion1581, robolegion.com); `unitree_ui` is
MIT © 2025 Konstantin Severov. The Go2 jailbreak this all depends on is
**UnLeash Lite** (Alex Bissell, MIT © 2025–2026). When editing this repo's docs,
preserve those attributions and the MIT notices.
