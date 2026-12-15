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

import json
import socket
import struct
import time
from dataclasses import dataclass
from typing import Dict, List

QUERY_PORT = 10131
RECV_PORT = 10134
GROUPS = ["231.1.1.1", "231.1.1.2", "239.255.1.1"]


@dataclass
class Robot:
    sn: str
    ip: str

    @property
    def label(self) -> str:
        return f"{self.sn}  ({self.ip})"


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
