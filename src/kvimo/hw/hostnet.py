"""Sieć hosta: karty sieciowe, połączenie z internetem, zajęte zakresy adresów.

CO: tylko odczyt, z /sys/class/net i polecenia `ip -j` (iproute2, jest w każdym
Debianie). Nic tu nie zmienia ustawień systemu.

Do czego: tryb "jak zwykła karta" potrzebuje karty, przez którą komputer ma
internet, i musi wiedzieć, czy to Wi-Fi (wtedy zwykle nie działa). Nowa sieć
wirtualna nie może nachodzić na sieć domową ani sieci Dockera.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import shutil
import subprocess
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

log = logging.getLogger(__name__)

SYS_NET = Path("/sys/class/net")


class IfaceKind(Enum):
    ETHERNET = auto()   # karta na kabel
    WIFI = auto()
    BRIDGE = auto()     # most (np. utworzony dla maszyn albo przez Dockera)
    VIRTUAL = auto()    # pozostałe wirtualne (veth, tun, lo)


@dataclass(frozen=True)
class HostInterface:
    name: str
    kind: IfaceKind
    addresses: tuple[str, ...]   # np. ("192.168.0.142/24",)
    ports: tuple[str, ...] = ()  # karty w moście (dla BRIDGE)


def iface_kind(name: str, sys_net: Path = SYS_NET) -> IfaceKind:
    base = sys_net / name
    if (base / "wireless").exists() or (base / "phy80211").exists():
        return IfaceKind.WIFI
    if (base / "bridge").exists():
        return IfaceKind.BRIDGE
    if (base / "device").exists():   # fizyczne urządzenie (PCI, USB)
        return IfaceKind.ETHERNET
    return IfaceKind.VIRTUAL


def _ip_json(*args: str) -> list[dict]:
    ip = shutil.which("ip")
    if ip is None:
        return []
    try:
        out = subprocess.run([ip, "-j", *args], capture_output=True, text=True, timeout=5,
                             check=True).stdout
        return json.loads(out or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        log.warning("Nie udało się odczytać sieci hosta (ip %s)", " ".join(args), exc_info=True)
        return []


def interfaces(sys_net: Path = SYS_NET) -> list[HostInterface]:
    result = []
    for item in _ip_json("-4", "addr"):
        name = item.get("ifname", "")
        addrs = tuple(f"{a['local']}/{a['prefixlen']}" for a in item.get("addr_info", [])
                      if "local" in a)
        ports_dir = sys_net / name / "brif"
        ports = tuple(sorted(p.name for p in ports_dir.iterdir())) if ports_dir.is_dir() else ()
        result.append(HostInterface(name, iface_kind(name, sys_net), addrs, ports))
    return result


def default_interface_name() -> str | None:
    """Karta, przez którą idzie domyślna trasa (internet)."""
    routes = _ip_json("-4", "route", "show", "default")
    return routes[0].get("dev") if routes else None


def uplink(sys_net: Path = SYS_NET) -> HostInterface | None:
    """Karta z internetem. Jeśli to most, w `ports` są karty fizyczne w nim."""
    name = default_interface_name()
    if name is None:
        return None
    return next((i for i in interfaces(sys_net) if i.name == name),
                HostInterface(name, iface_kind(name, sys_net), ()))


def used_subnets() -> list[ipaddress.IPv4Network]:
    """Zakresy adresów, które już są na tym komputerze (sieć domowa, Docker, libvirt)."""
    nets = []
    for item in _ip_json("-4", "addr"):
        for a in item.get("addr_info", []):
            if "local" in a:
                nets.append(ipaddress.ip_network(f"{a['local']}/{a['prefixlen']}", strict=False))
    return nets


def bridge_traffic_filtered() -> bool:
    """Czy ruch przez mostki przechodzi przez zaporę (br_netfilter, np. po Dockerze).

    Wtedy maszyny w pełnym moście mogą nie mieć sieci, jeśli zapora ma politykę
    FORWARD = DROP (tak ustawia Docker).
    """
    flag = Path("/proc/sys/net/bridge/bridge-nf-call-iptables")
    try:
        return flag.read_text().strip() == "1"
    except OSError:
        return False
