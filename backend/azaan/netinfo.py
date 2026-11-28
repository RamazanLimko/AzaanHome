"""The device's own addresses on the local network, for "Connect from another device" in the settings.

Read live every time (the router may hand out another address, the app may run on another device): the IPv4
address of each network interface (Linux) plus the address of the default route, so the main one comes first.
Virtual interfaces of containers and virtual machines are left out.
"""

from __future__ import annotations

import ipaddress
import os
import socket
import struct

try:
    import fcntl
except ImportError:  # pragma: no cover - not on Linux/Unix: only the default-route address is found
    fcntl = None

SIOCGIFADDR = 0x8915  # Linux: the IPv4 address of an interface
VIRTUAL = ("lo", "docker", "br-", "veth", "virbr", "vmnet", "vboxnet", "podman", "cni", "flannel", "lxc", "lxd")
MDNS_SOCKET = "/run/avahi-daemon/socket"  # avahi answers <hostname>.local on the network


def default_route_address() -> str | None:
    """The address used to reach other networks (nothing is sent: UDP connect only picks a route)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # TEST-NET-1, never actually contacted
            return s.getsockname()[0]
    except OSError:
        return None  # no network (no default route)


def interface_address(name: str) -> str | None:
    if fcntl is None:
        return None
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            packed = fcntl.ioctl(s.fileno(), SIOCGIFADDR, struct.pack("256s", name[:15].encode()))
        return socket.inet_ntoa(packed[20:24])
    except OSError:
        return None  # down or without IPv4


def interfaces() -> list[str]:
    try:
        return [name for _, name in socket.if_nameindex()]
    except OSError:  # pragma: no cover
        return []


def kind(address: str) -> str:
    ip = ipaddress.ip_address(address)
    if ip in ipaddress.ip_network("100.64.0.0/10"):
        return "vpn"  # carrier-grade NAT range, used by VPNs such as Tailscale
    if ip.is_loopback:
        return "loopback"
    if ip.is_link_local:
        return "link-local"
    return "lan" if ip.is_private else "public"


def local_addresses() -> list[dict]:
    """[{"interface", "address", "kind"}], the default-route address first, then the other LAN addresses."""
    found: dict[str, str] = {}
    for name in interfaces():
        if name.startswith(VIRTUAL):
            continue
        addr = interface_address(name)
        if addr and addr not in found:
            found[addr] = name
    main = default_route_address()
    if main and main not in found and kind(main) != "loopback":
        found[main] = ""
    order = {"lan": 0, "public": 1, "vpn": 2, "link-local": 3}
    rows = [{"interface": n, "address": a, "kind": kind(a)} for a, n in found.items() if kind(a) != "loopback"]
    rows.sort(key=lambda r: (r["address"] != main, order.get(r["kind"], 9)))
    return rows


def mdns_name() -> str | None:
    """<hostname>.local when avahi runs (phones and computers that support it can use the name instead)."""
    if not os.path.exists(MDNS_SOCKET):
        return None
    host = socket.gethostname().split(".")[0]
    return f"{host}.local" if host and host != "localhost" else None
