# AGENTS.md — unitree-robolegion

A desktop app (PySide6 + QtWebEngine) that connects to a Unitree Go2 and drives it
in one window. Goal: **press Connect → it finds the robot, brings up the Control UI,
and you only deal with settings + controls.** SSH/deploy are hidden.

Not yet on GitHub — `git init`'d locally on branch `master`. To publish: create an
empty repo on GitHub, then `git remote add origin <url>` and push (no `gh` CLI here).

## The one-click flow
1. **Discover** the robot on the LAN by its serial — UDP multicast, the same announce
   the official app uses (`discover.py`), so no IP/DHCP reservation is needed.
2. **Read the AES key** from the robot over SSH (key auth, no password) —
   `backend.fetch_aes_key()` reads `/unitree/etc/key/aes_key.bin`.
3. **Embed the Control UI** (`http://<ip>:8080/control-ui/`) in a `QWebEngineView`,
   injecting `window.__UNLEASH__ = { ip, sn, aesKey, autoConnect:true }` at document
   creation (`MainWindow._install_injection`). The control UI auto-connects with no
   AES-key prompt (see unitree_ui `tryUnleashAutoConnect`).
4. **Deploy is optional** — the "Update robot" button runs `deploy.sh --run` over SSH
   (`backend.Deployer`), the only thing that might need a password.

## Modules (`src/unitree_robolegion/`)
- `discover.py` — multicast scan → `[Robot(sn, ip)]`. Joins/sends on every local IPv4.
- `backend.py` — `ConnectSpec`, `fetch_aes_key`, `control_ui_url`/`dashboard_url`
  (probe :8080/:8443), `Deployer` (optional deploy; password in-memory only).
- `askpass.py` — `SSH_ASKPASS` unix-socket helper so `deploy.sh`'s ssh never prompts
  on a tty; feeds the in-memory password. Cancel sentinel `\x00CANCEL\x00`.
- `config.py` — settings in `~/.config/unitree-robolegion/config.yaml` (0600).
  `PERSIST_KEYS` **excludes password** by design. Default robot_dir is the robot's
  real install path `/root/unitree_dev/uniretee_firmware_tools`.
- `app/connect_window.py` — auto-scans on open, pick-a-robot combo + manual IP,
  Advanced section (user / optional password / firmware-tools path).
- `app/main_window.py` — bring-up worker thread, injection, toolbar
  (Controls / Full dashboard / Update robot), grants WebRTC media permission.
- `app/main.py`, `__main__.py`, `app/theme.py`.

## Run / test
Needs a Python with PySide6 + QtWebEngine (here:
`~/miniconda3/envs/kineticai-humanoid/bin/python`, PySide6 6.7.3). The launcher
auto-finds it; override with `ROBOLEGION_PYTHON`.
```
bin/unitree-robolegion                  # the app
bin/unitree-robolegion install-desktop  # add to the app menu
python -m unitree_robolegion discover   # headless: list robots on the LAN
python -m unitree_robolegion aeskey IP  # headless: read a robot's AES key over SSH
python -m unitree_robolegion preflight IP
```
Offscreen GUI smoke test: set `QT_QPA_PLATFORM=offscreen` and
`QTWEBENGINE_CHROMIUM_FLAGS="--no-sandbox --disable-gpu"`, stub `backend.fetch_aes_key`
and `backend.control_ui_url`, build `ConnectWindow`/`MainWindow`, and assert the
`robolegion-inject` script carries the IP + AES key + `"autoConnect": true`.

## Security
- The robot root password is **never persisted** — in memory for the process only,
  and only needed for "Update robot" if SSH keys aren't set up.
- The AES key is read over SSH (key auth) and injected into the embedded page; it is
  the robot's own WebRTC key, not an account credential.

## Depends on (sibling repos)
- `unitree_firmware_tools` on the robot (serves `/control-ui/`, `/robot-api/`); its
  `deploy.sh` is what "Update robot" runs.
- `unitree_ui` provides the control UI and the `window.__UNLEASH__` auto-connect hook.
