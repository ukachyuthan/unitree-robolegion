"""`python -m unitree_robolegion` — launch the app, or run a headless helper.

  python -m unitree_robolegion                 # the app (GUI)
  python -m unitree_robolegion setup           # the app, starting on the setup/doctor
  python -m unitree_robolegion doctor [IP]     # headless: run all first-run checks
  python -m unitree_robolegion discover        # scan the LAN for robots, print them
  python -m unitree_robolegion aeskey IP       # read a robot's AES key over SSH
  python -m unitree_robolegion preflight IP    # check deploy prerequisites
"""
from __future__ import annotations

import sys


def main() -> int:
    argv = sys.argv[1:]

    if argv and argv[0] == "doctor":
        from .backend import ConnectSpec
        from . import config, diagnostics
        s = config.load_settings()
        ip = argv[1] if len(argv) > 1 else s["robot_ip"]
        spec = ConnectSpec(robot_ip=ip, robot_user=s["robot_user"],
                           robot_dir=s["robot_dir"],
                           firmware_tools_path=s["firmware_tools_path"])
        rep = diagnostics.run_checks(spec)
        for c in rep.checks:
            mark = "OK " if c.ok else "XX "
            print(f"[{mark}] {c.name}: {c.detail}")
            if not c.ok and c.fix:
                print(f"       fix: {c.fix}")
        print("\nReady to drive." if rep.ready_to_drive
              else "\nNot ready yet — address the XX items above.")
        return 0 if rep.ready_to_drive else 1

    if argv and argv[0] == "setup":
        from .app.main import run
        return run(force_setup=True)

    if argv and argv[0] == "discover":
        from .discover import discover_robots
        from . import config
        hint = config.load_settings().get("robot_ip", "")
        robots = discover_robots(timeout=3.0, hint_ip=hint)
        if not robots:
            print("No robots found on the LAN.")
            return 1
        for rb in robots:
            print(f"{rb.sn or '(unknown-sn)'}\t{rb.ip}")
        return 0

    if argv and argv[0] == "aeskey":
        from .backend import ConnectSpec, fetch_aes_key
        from . import config
        s = config.load_settings()
        ip = argv[1] if len(argv) > 1 else s["robot_ip"]
        spec = ConnectSpec(robot_ip=ip, robot_user=s["robot_user"])
        key = fetch_aes_key(spec)
        if not key:
            print(f"Could not read AES key from {ip} (is SSH key auth set up?).")
            return 1
        print(key)
        return 0

    if argv and argv[0] == "preflight":
        from .backend import ConnectSpec, Deployer
        from . import config
        s = config.load_settings()
        ip = argv[1] if len(argv) > 1 else s["robot_ip"]
        spec = ConnectSpec(robot_ip=ip, robot_user=s["robot_user"],
                           robot_dir=s["robot_dir"],
                           firmware_tools_path=s["firmware_tools_path"])
        blockers = Deployer(spec, log=print).preflight()
        if not blockers:
            print(f"Preflight OK for {ip}.")
            return 0
        print(f"Preflight problems for {ip}:")
        for b in blockers:
            print(f"  - {b}")
        return 1

    from .app.main import run
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
