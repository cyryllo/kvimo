"""Sieci wirtualne libvirt. W etapie 1 tylko domyślna sieć NAT ("default").

CO: sprawdza, czy sieć "default" istnieje i działa, i (za zgodą użytkownika)
ją włącza z automatycznym startem. Pełne zarządzanie sieciami to etap 2.

DLACZEGO pytamy: włączenie sieci tworzy na hoście mostek virbr0 i reguły
zapory dla NAT. To zmiana w systemie, więc program jej nie robi po cichu.
"""

from __future__ import annotations

import logging
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from enum import Enum, auto
from typing import Any

from kvimo.core import connection
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, MachineProblem, call

log = logging.getLogger(__name__)

DEFAULT_NETWORK = "default"
# Wzorcowa definicja z pakietu libvirt (Debian: libvirt-daemon-driver-network).
DEFAULT_NETWORK_XML = "/usr/share/libvirt/networks/default.xml"


class NetworkStatus(Enum):
    READY = auto()      # działa i startuje razem z komputerem
    INACTIVE = auto()   # jest, ale wyłączona albo bez automatycznego startu
    MISSING = auto()


@dataclass(frozen=True)
class NetworkInfo:
    name: str
    status: NetworkStatus
    active: bool
    autostart: bool
    subnet: str     # np. "192.168.122.0/24"; pusty, gdy nieznany


def _lookup(conn: LibvirtConnection, name: str) -> Any | None:
    libvirt = connection._load_libvirt()
    try:
        return conn.raw.networkLookupByName(name)
    except libvirt.libvirtError as exc:
        if exc.get_error_code() == getattr(libvirt, "VIR_ERR_NO_NETWORK", None):
            return None
        raise


def subnet_of(xml: str) -> str:
    """Adres sieci z definicji libvirt, np. "192.168.122.0/24"."""
    ip = ET.fromstring(xml).find("ip")
    if ip is None or not ip.get("address"):
        return ""
    address = ip.get("address", "")
    prefix = ip.get("prefix")
    if prefix is None and ip.get("netmask"):
        prefix = str(sum(bin(int(p)).count("1") for p in ip.get("netmask", "").split(".")))
    if prefix is None:
        return address
    parts = address.split(".")
    if len(parts) == 4 and prefix == "24":
        address = ".".join(parts[:3] + ["0"])
    return f"{address}/{prefix}"


def network_info(conn: LibvirtConnection, name: str = DEFAULT_NETWORK) -> NetworkInfo:
    """Stan sieci. Tylko czyta, niczego nie zmienia."""
    net = call(f"Szukanie sieci {name}", lambda: _lookup(conn, name))
    if net is None:
        return NetworkInfo(name, NetworkStatus.MISSING, False, False, "")
    active = bool(call("Stan sieci", net.isActive))
    autostart = bool(call("Automatyczny start sieci", net.autostart))
    subnet = subnet_of(call("Opis sieci", lambda: net.XMLDesc(0)))
    status = NetworkStatus.READY if active and autostart else NetworkStatus.INACTIVE
    return NetworkInfo(name, status, active, autostart, subnet)


def enable_network(conn: LibvirtConnection, name: str = DEFAULT_NETWORK) -> None:
    """Włącza sieć i ustawia automatyczny start. Brakującą "default" zakłada ze wzorca libvirt.

    Zmienia konfigurację hosta, więc ui woła to dopiero po zgodzie użytkownika.
    """
    net = call(f"Szukanie sieci {name}", lambda: _lookup(conn, name))
    if net is None:
        if name != DEFAULT_NETWORK or not os.path.exists(DEFAULT_NETWORK_XML):
            raise MachineError(MachineProblem.NOT_FOUND, f"Brak sieci '{name}'")
        with open(DEFAULT_NETWORK_XML, encoding="utf-8") as fh:
            xml = fh.read()
        log.info("Zakładam sieć %s ze wzorca %s", name, DEFAULT_NETWORK_XML)
        net = call("Zakładanie sieci", lambda: conn.raw.networkDefineXML(xml))
    call("Automatyczny start sieci", lambda: net.setAutostart(1))
    if not call("Stan sieci", net.isActive):
        call(f"Włączanie sieci {name}", net.create)
    log.info("Sieć %s włączona", name)
