"""Find Unitree robots on the LAN by their UDP multicast announcement.

This is the same wire protocol the official Unitree app uses, so it works no
matter what DHCP address the robot has — which is what lets Connect be a single
click without a fixed IP or a DHCP reservation:

    * send   {"name": "unitree_dapengche"[, "sn": "..."]}  to a family
      multicast group on UDP 10131
    * listen for replies  {"sn": ..., "ip": ..., ...}        on UDP 10134

Go2 announces on 231.1.1.1; the G1 / R1 / Explorer line uses 231.1.1.2 and
239.255.1.1. We query all of them so one scan finds any Unitree robot.

No SSH or prior IP is needed to run this.
"""
from __future__ import annotations

import ipaddress
import json
import socket
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Dict, List, Optional

QUERY_PORT = 10131
RECV_PORT = 10134
GROUPS = ["231.1.1.1", "231.1.1.2", "239.255.1.1"]

# The firmware-tools dashboard answers on this port and tags every response with
# a `Server: fwtools/...` header — a reliable, cheap fingerprint for a scan.
DASHBOARD_PORT = 8080
_FWTOOLS_MARK = b"fwtools"


@dataclass
class Robot:
    sn: str
    ip: str

    @property
    def label(self) -> str:
        return f"{self.sn or 'Unitree Go2'}  ({self.ip})"


def _local_ipv4_addresses() -> List[str]:
    """Best-effort list of this machine's non-loopback IPv4 addresses, so we can
    join/send multicast on every interface (a laptop may have wifi + docker +
    vpn, and the OS otherwise picks one that isn't the robot's)."""
    addrs: List[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in addrs:
                addrs.append(ip)
    except OSError:
        pass
    # Also add the route-to-internet source address (covers the common case).
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127.") and ip not in addrs:
            addrs.append(ip)
    except OSError:
        pass
    return addrs


def discover(timeout: float = 3.0, sn: str = "") -> List[Robot]:
    """Scan for robots for up to `timeout` seconds. Pass `sn` to look for one
    specific robot (newer firmware filters queries by serial)."""
    payload = json.dumps(
        {"name": "unitree_dapengche", "sn": sn} if sn else {"name": "unitree_dapengche"}
    ).encode()

    recv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    recv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        recv.bind(("", RECV_PORT))
    except OSError:
        recv.close()
        return []

    ifaces = _local_ipv4_addresses()
    for g in GROUPS:
        if ifaces:
            for iface in ifaces:
                try:
                    mreq = socket.inet_aton(g) + socket.inet_aton(iface)
                    recv.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
                except OSError:
                    pass
        else:
            try:
                mreq = struct.pack("4sl", socket.inet_aton(g), socket.INADDR_ANY)
                recv.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            except OSError:
                pass
    recv.settimeout(0.5)

    senders = []
    for iface in (ifaces or [None]):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        if iface:
            try:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(iface))
            except OSError:
                pass
        senders.append(s)

    found: Dict[str, Robot] = {}
    deadline = time.time() + timeout
    sent = 0
    try:
        while time.time() < deadline:
            if sent < 5:
                for s in senders:
                    for g in GROUPS:
                        try:
                            s.sendto(payload, (g, QUERY_PORT))
                        except OSError:
                            pass
                sent += 1
            try:
                data, _addr = recv.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                msg = json.loads(data.decode(errors="ignore"))
            except ValueError:
                continue
            rsn, rip = msg.get("sn"), msg.get("ip")
            if rsn and rip and rsn not in found:
                if sn and rsn != sn:
                    continue
                found[rsn] = Robot(sn=str(rsn), ip=str(rip))
    finally:
        for s in senders:
            try:
                s.close()
            except OSError:
                pass
        recv.close()
    return list(found.values())


# --- fingerprint scan (fallback for networks that block multicast) ----------

def is_fwtools_host(ip: str, port: int = DASHBOARD_PORT, timeout: float = 0.5) -> bool:
    """True if `ip:port` answers as the firmware-tools dashboard.

    Cheap and specific: open the socket, send a bare GET, and look for the
    `Server: fwtools/...` header in the first bytes of the reply — then bail
    out without reading the whole page.
    """
    try:
        with socket.create_connection((ip, port), timeout=timeout) as s:
            s.settimeout(timeout)
            s.sendall(b"GET / HTTP/1.0\r\nHost: %s\r\n\r\n" % ip.encode())
            buf = b""
            while len(buf) < 512:
                chunk = s.recv(512 - len(buf))
                if not chunk:
                    break
                buf += chunk
                if b"\r\n\r\n" in buf:
                    break
            return _FWTOOLS_MARK in buf.lower()
    except OSError:
        return False


def _candidate_hosts(hint_ip: str = "") -> List[str]:
    """Hosts worth probing: the hint IP first, then every address in the /24 of
    each local interface and of the hint — deduped, hint and local hosts last so
    the robot (if the hint is right) is checked first."""
    seen: Dict[str, None] = {}
    ordered: List[str] = []

    def add(ip: str) -> None:
        if ip and ip not in seen:
            seen[ip] = None
            ordered.append(ip)

    bases = list(_local_ipv4_addresses())
    if hint_ip:
        add(hint_ip)
        bases.insert(0, hint_ip)

    for base in bases:
        try:
            net = ipaddress.ip_network(base + "/24", strict=False)
        except ValueError:
            continue
        for host in net.hosts():
            add(str(host))
    return ordered


def scan_subnet(hint_ip: str = "", timeout: float = 4.0,
                port: int = DASHBOARD_PORT) -> List[Robot]:
    """Find robots by probing the local /24(s) for the fwtools dashboard.

    Works where multicast is filtered (common on prosumer routers). Returns
    robots with an empty `sn` — the AES key is read over SSH regardless of SN,
    so a connection does not need it."""
    hosts = _candidate_hosts(hint_ip)
    if not hosts:
        return []
    per_host = 0.5
    found: List[Robot] = []
    deadline = time.time() + timeout
    with ThreadPoolExecutor(max_workers=64) as pool:
        futs = {pool.submit(is_fwtools_host, h, port, per_host): h for h in hosts}
        for fut, host in list(futs.items()):
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            try:
                if fut.result(timeout=max(remaining, 0.01)):
                    found.append(Robot(sn="", ip=host))
            except Exception:
                pass
    return found


def discover_robots(timeout: float = 3.0, sn: str = "",
                    hint_ip: str = "") -> List[Robot]:
    """Find robots the robust way: multicast first (zero-config, carries the SN),
    then — if nothing answers — a fwtools fingerprint scan of the local subnet,
    starting at `hint_ip` (the last address we used). One of the two works on
    essentially any home network."""
    robots = discover(timeout=timeout, sn=sn)
    if robots:
        return robots
    return scan_subnet(hint_ip=hint_ip, timeout=max(timeout + 1.0, 4.0))
