"""Local network information: the LAN-only check, adapters, subnet broadcasts and the /24 scan list (v21)."""
from __future__ import annotations

import ipaddress
import socket
import struct
import sys

# v20, PROTOCOL.md "Local network only": the private IPv4 ranges (RFC 1918) a home or school Wi-Fi uses
LAN_NETWORKS = (ipaddress.IPv4Network("10.0.0.0/8"), ipaddress.IPv4Network("172.16.0.0/12"),
                ipaddress.IPv4Network("192.168.0.0/16"))
THIS_PC = ipaddress.IPv4Address("127.0.0.1")   # a peer on the same PC (the creator's own copy of the game)


def is_lan_address(ip: str) -> bool:
    """True for a private LAN address (10.x, 172.16-31.x, 192.168.x) or 127.0.0.1; False for anything
    else, including public addresses, other loopback addresses, IPv6 and text that isn't an address."""
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    return addr == THIS_PC or any(addr in net for net in LAN_NETWORKS)


def get_lan_ips() -> list[str]:
    """Best-effort list of this machine's IPv4 LAN addresses (loopback excluded)."""
    ips: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):  # all IPv4 addrs of this host
            ips.add(info[4][0])
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:  # UDP: connect() sends no packet
            probe.connect(("10.255.255.255", 1))  # only asks the OS which interface would route there
            ips.add(probe.getsockname()[0])      # = the IP of our main LAN interface
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def main_lan_ip() -> str:
    """The address of the interface the OS would use for the LAN (the client's default "server address":
    a server on this PC binds 0.0.0.0, so it answers there too). "" if there is no network; never loopback."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:  # UDP: connect() sends no packet
            probe.connect(("10.255.255.255", 1))
            ip = probe.getsockname()[0]
        if ip and not ip.startswith("127.") and ip != "0.0.0.0":
            return ip
    except OSError:
        pass
    others = get_lan_ips()
    return others[0] if others else ""


# --- v21: adapters, subnet broadcasts and the /24 scan list (PROTOCOL.md "Finding a room by code") -----
Adapter = tuple[str, str]          # (IPv4 address, subnet mask), e.g. ("192.168.1.23", "255.255.255.0")


def broadcast_address(ip: str, mask: str) -> str:
    """The subnet's broadcast address: every host bit set (192.168.1.23 / 255.255.255.0 -> 192.168.1.255)."""
    net = ipaddress.IPv4Network(f"{ip}/{mask}", strict=False)
    return str(net.broadcast_address)


def usable_adapter(ip: str, mask: str) -> bool:
    """Skip loopback, link-local (169.254.x: no DHCP answer), 0.0.0.0 and single-host masks."""
    try:
        addr, net = ipaddress.IPv4Address(ip), ipaddress.IPv4Network(f"{ip}/{mask}", strict=False)
    except ValueError:
        return False
    return not (addr.is_loopback or addr.is_link_local or addr.is_unspecified) and net.prefixlen < 31


def subnet_broadcasts(adapters: list[Adapter]) -> list[tuple[str, str]]:
    """(adapter address, its subnet broadcast address) for every usable adapter, without repeats."""
    seen: dict[tuple[str, str], None] = {}
    for ip, mask in adapters:
        if usable_adapter(ip, mask):
            seen[(ip, broadcast_address(ip, mask))] = None
    return list(seen)


def scan_targets(ips: list[str]) -> list[str]:
    """Every address of each IP's /24 (x.y.z.1 - x.y.z.254, the IP itself included), without repeats."""
    targets: dict[str, None] = {}
    for ip in ips:
        try:
            net = ipaddress.IPv4Network(f"{ip}/24", strict=False)
        except ValueError:
            continue
        for host in net.hosts():                 # .1 to .254 (not the network or broadcast address)
            targets[str(host)] = None
    return list(targets)


def adapters() -> list[Adapter]:
    """This PC's IPv4 adapters with their subnet masks (usable ones only).

    Windows: read from the OS routing table API (``GetIpAddrTable`` in iphlpapi.dll, through ctypes: this
    only *reads* the adapter list, all networking stays in ``socket``). Elsewhere, or if that fails, every LAN
    address is assumed to be a /24 (the common home and school Wi-Fi size).
    """
    found: list[Adapter] = []
    if sys.platform == "win32":
        try:
            found = _windows_adapters()
        except (OSError, AttributeError, ValueError):
            found = []
    if not found:
        found = [(ip, "255.255.255.0") for ip in get_lan_ips()]
    return [(ip, mask) for ip, mask in found if usable_adapter(ip, mask)]


def _windows_adapters() -> list[Adapter]:
    """``GetIpAddrTable``: one MIB_IPADDRROW per IPv4 address (address, adapter index, mask, ...)."""
    import ctypes
    from ctypes import wintypes

    class Row(ctypes.Structure):
        _fields_ = [("addr", wintypes.DWORD), ("index", wintypes.DWORD), ("mask", wintypes.DWORD),
                    ("bcast", wintypes.DWORD), ("reasm", wintypes.DWORD), ("unused", ctypes.c_ushort),
                    ("type", ctypes.c_ushort)]

    size = wintypes.ULONG(0)
    get_table = ctypes.windll.iphlpapi.GetIpAddrTable
    get_table(None, ctypes.byref(size), False)                   # first call: how many bytes are needed
    buf = ctypes.create_string_buffer(size.value)
    if get_table(buf, ctypes.byref(size), False) != 0:
        return []
    count = wintypes.DWORD.from_buffer(buf).value
    rows = (Row * count).from_buffer(buf, ctypes.sizeof(wintypes.DWORD))
    disconnected, deleted = 0x0008, 0x0040                        # MIB_IPADDR_DISCONNECTED / _DELETED
    result = []
    for row in rows:
        if row.type & (disconnected | deleted):
            continue
        ip = socket.inet_ntoa(struct.pack("<I", row.addr))      # stored in network byte order
        mask = socket.inet_ntoa(struct.pack("<I", row.mask))
        result.append((ip, mask))
    return result
