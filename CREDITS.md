# Credits & attribution

Unitree RoboLegion is a thin desktop shell. **Almost all of the hard work it
relies on was done by others** — the jailbreak, the on-robot tooling, the Control
UI, and the underlying WebRTC research. This app just wires those pieces into one
window. Full credit to the projects and people below.

## The projects this app stands on

### RoboLegion — `unitree_firmware_tools`
The on-robot server that unlocks secondary development, serves the Control UI
(`/control-ui/`) and the WebRTC proxy (`/robot-api/`), and ships `deploy.sh`.
RoboLegion's "Update robot" action and the entire robot-side runtime are its work.
- Author: **Konstantin Severov (legion1581)** and the **RoboLegion** community
- Upstream: https://github.com/legion1581/unitree_firmware_tools
- Community: RoboLegion — https://robolegion.com

### RoboLegion — `unitree_ui`
The Control UI embedded in this app: driving, the LiDAR/voxel map, device
pairing, and the WebRTC connection stack. RoboLegion renders essentially the whole
interactive experience; this app only injects a small auto-connect bootstrap and
plays the camera stream alongside it.
- Author: **Konstantin Severov (legion1581)** — MIT License, Copyright © 2025
- Upstream: https://github.com/legion1581/unitree_ui

### UnLeash Lite — the jailbreak
None of this is reachable without root on the robot. **UnLeash Lite** is the
web-based Go2 jailbreak (WebRTC data-channel payload upload + root execution) that
gets the robot into the state RoboLegion and this app then build on.
- Author: **Alex Bissell (a-bissell)** — MIT License, Copyright © 2025–2026
- Upstream: https://github.com/a-bissell/UnLeash-Lite

### Foundational Go2 WebRTC reverse-engineering
The WebRTC data-channel approach everything here relies on was pioneered by:
- **`go2-webrtc`** — **Tamás Földi (tfoldi)** — early reverse-engineering of the
  Go2's local WebRTC connection and signaling.
  https://github.com/tfoldi/go2-webrtc
- **`unitree_webrtc_connect`** — **legion1581** — foundational for the WebRTC
  data-channel implementation the Control UI uses.
  https://github.com/legion1581/unitree_webrtc_connect

## Security research
The ability to do any of this responsibly rests on publicly disclosed security
research by multiple independent teams:
- **Andreas Makris (Bin4ry)**, **Kevin Finisterre (h0stile)**, and
  **Konstantin Severov (legion1581)** — broader Unitree security architecture
  ([CVE-2025-35027](https://nvd.nist.gov/vuln/detail/CVE-2025-35027),
  [arXiv:2509.14139](https://arxiv.org/abs/2509.14139)).

## What this repo (unitree-robolegion) adds
A one-window PySide6 desktop app around the above: robust LAN discovery
(multicast + subnet-scan fallback), silent AES-key/serial auto-read over SSH,
embedding + auto-connect of RoboLegion's Control UI, a native RTSP H.264 camera
overlay (because the bundled QtWebEngine can't decode the Go2's H.264 WebRTC
track), an optional one-click robot deploy, and a first-run setup/doctor.

## Licenses
- `unitree_ui` is MIT (© 2025 Konstantin Severov); its license notice is preserved
  in that project's `LICENSE`.
- `UnLeash Lite` is MIT (© 2025–2026 Alex Bissell).
- Where RoboLegion's `unitree_firmware_tools` and `unitree_webrtc_connect` carry a
  license, their terms govern those components; see each upstream repository.

If any attribution here is incomplete or incorrect, please open an issue — the
intent is to credit every upstream author accurately.
