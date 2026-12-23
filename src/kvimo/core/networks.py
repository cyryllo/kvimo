"""Sieci wirtualne libvirt i karty sieciowe maszyn.

CO:
- etap 1: sieć "default" (NAT): sprawdzenie i włączenie za zgodą użytkownika,
- etap 2: lista, tworzenie i usuwanie sieci (z internetem przez NAT albo
  wewnętrzna) oraz karty maszyny: adres IP, rodzaj połączenia (sieć libvirt,
  szybki most na kartę hosta, pełny most hosta), dodawanie i usuwanie.

DLACZEGO pytamy: włączenie sieci tworzy na hoście mostek virbr0 i reguły
zapory dla NAT. To zmiana w systemie, więc program jej nie robi po cichu.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from enum import Enum, auto
from typing import Any
from xml.sax.saxutils import escape

from kvimo.core import connection
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, MachineProblem, NetworkKind, call, lookup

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


# =====================================================================
# Etap 2: sieci wirtualne i karty sieciowe maszyn
# =====================================================================

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,30}$")
# Kandydaci na nową sieć, po kolei; pierwszy niekolidujący wygrywa.
_CANDIDATES = [f"192.168.{n}.0/24" for n in range(100, 250, 10)] + \
              [f"10.{n}.{n}.0/24" for n in range(10, 250, 10)]


@dataclass(frozen=True)
class NetworkSummary:
    name: str
    kind: NetworkKind       # NAT (z internetem), INTERNAL (wewnętrzna), BRIDGE, OTHER
    active: bool
    autostart: bool
    subnet: str
    dhcp: bool
    machines: tuple[str, ...]   # nazwy maszyn podłączonych do tej sieci


def network_kind_of(xml: str) -> NetworkKind:
    forward = ET.fromstring(xml).find("forward")
    if forward is None:
        return NetworkKind.INTERNAL
    mode = forward.get("mode", "nat")
    return {"nat": NetworkKind.NAT, "bridge": NetworkKind.BRIDGE}.get(mode, NetworkKind.OTHER)


def _domain_networks(conn: LibvirtConnection) -> dict[str, list[str]]:
    """Nazwa sieci -> nazwy maszyn, które mają w niej kartę (z zapisanej konfiguracji)."""
    libvirt = connection._load_libvirt()
    inactive = getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2)
    result: dict[str, list[str]] = {}
    for dom in call("Lista maszyn", lambda: conn.raw.listAllDomains(0)):
        try:
            root = ET.fromstring(dom.XMLDesc(inactive))
        except libvirt.libvirtError:
            continue
        for nic in root.findall("./devices/interface[@type='network']/source"):
            result.setdefault(nic.get("network", ""), []).append(dom.name())
    return result


def list_networks(conn: LibvirtConnection) -> list[NetworkSummary]:
    users = _domain_networks(conn)
    result = []
    for net in call("Lista sieci", lambda: conn.raw.listAllNetworks(0)):
        xml = call("Opis sieci", lambda n=net: n.XMLDesc(0))
        root = ET.fromstring(xml)
        result.append(NetworkSummary(
            name=net.name(),
            kind=network_kind_of(xml),
            active=bool(net.isActive()),
            autostart=bool(net.autostart()),
            subnet=subnet_of(xml),
            dhcp=root.find("./ip/dhcp") is not None,
            machines=tuple(sorted(users.get(net.name(), []))),
        ))
    return sorted(result, key=lambda n: (n.name != DEFAULT_NETWORK, n.name))


def suggest_subnet(taken: list[ipaddress.IPv4Network]) -> str:
    """Wolny zakres /24, który nie nachodzi na sieć domową, Dockera ani libvirt."""
    for candidate in _CANDIDATES:
        net = ipaddress.ip_network(candidate)
        if not any(net.overlaps(t) for t in taken):
            return candidate
    return ""


class NetworkProblem(Exception):
    """Zły formularz nowej sieci. `reason`: name / name_taken / subnet / overlap / in_use."""

    def __init__(self, reason: str, details: str = "") -> None:
        super().__init__(f"{reason}: {details}")
        self.reason = reason
        self.details = details


def network_xml(name: str, internet: bool, subnet: str, dhcp: bool) -> str:
    net = ipaddress.ip_network(subnet, strict=False)
    hosts = list(net.hosts()) if net.num_addresses <= 65536 else []
    if len(hosts) < 3:
        raise NetworkProblem("subnet", subnet)
    gateway, first, last = hosts[0], hosts[1], hosts[-1]
    forward = "<forward mode='nat'/>" if internet else ""
    dhcp_xml = (f"<dhcp><range start='{first}' end='{last}'/></dhcp>" if dhcp else "")
    # Bez nazwy mostka: libvirt sam nada wolną (virbr1, virbr2...).
    return (f"<network><name>{escape(name)}</name>{forward}<bridge stp='on' delay='0'/>"
            f"<ip address='{gateway}' prefix='{net.prefixlen}'>{dhcp_xml}</ip></network>")


def create_network(conn: LibvirtConnection, name: str, internet: bool, subnet: str,
                   dhcp: bool, taken: list[ipaddress.IPv4Network]) -> None:
    """Tworzy, włącza i ustawia automatyczny start nowej sieci wirtualnej.

    `taken`: zakresy hosta (hw.hostnet.used_subnets); nowy nie może na nie nachodzić.
    """
    if not NAME_RE.match(name):
        raise NetworkProblem("name", name)
    try:
        net = ipaddress.ip_network(subnet, strict=False)
    except ValueError as exc:
        raise NetworkProblem("subnet", subnet) from exc
    if net.version != 4 or not 16 <= net.prefixlen <= 29:
        raise NetworkProblem("subnet", subnet)
    existing = list_networks(conn)
    if name in {n.name for n in existing}:
        raise NetworkProblem("name_taken", name)
    others = taken + [ipaddress.ip_network(n.subnet, strict=False) for n in existing if n.subnet]
    clash = next((t for t in others if net.overlaps(t)), None)
    if clash is not None:
        raise NetworkProblem("overlap", str(clash))
    xml = network_xml(name, internet, str(net), dhcp)
    created = call("Tworzenie sieci", lambda: conn.raw.networkDefineXML(xml))
    call("Automatyczny start sieci", lambda: created.setAutostart(1))
    call(f"Włączanie sieci {name}", created.create)
    log.info("Utworzono sieć %s (%s, %s)", name, "NAT" if internet else "wewnętrzna", net)


def delete_network(conn: LibvirtConnection, name: str) -> None:
    """Usuwa sieć. Odmawia, gdy korzysta z niej działająca maszyna."""
    libvirt = connection._load_libvirt()
    running = getattr(libvirt, "VIR_CONNECT_LIST_DOMAINS_ACTIVE", 1)
    for dom in call("Działające maszyny", lambda: conn.raw.listAllDomains(running)):
        for src in ET.fromstring(dom.XMLDesc(0)).findall("./devices/interface/source"):
            if src.get("network") == name:
                raise NetworkProblem("in_use", dom.name())
    net = call(f"Szukanie sieci {name}", lambda: conn.raw.networkLookupByName(name))
    if call("Stan sieci", net.isActive):
        call(f"Wyłączanie sieci {name}", net.destroy)
    call(f"Usuwanie sieci {name}", net.undefine)
    log.info("Usunięto sieć %s", name)


# --- karty sieciowe maszyny ---------------------------------------------------

@dataclass(frozen=True)
class Nic:
    mac: str
    type: str          # "network", "direct", "bridge", "user"...
    source: str        # nazwa sieci libvirt, karty hosta albo mostka
    model: str         # "virtio", "e1000e"...
    addresses: tuple[str, ...] = ()   # adresy IPv4 maszyny na tej karcie


@dataclass(frozen=True)
class NicTarget:
    """Dokąd podłączyć kartę: sieć libvirt, karta hosta (szybki most) albo mostek hosta."""

    type: str      # "network" | "direct" | "bridge"
    source: str


def parse_nics(xml: str) -> list[Nic]:
    result = []
    for nic in ET.fromstring(xml).findall("./devices/interface"):
        mac = nic.find("mac")
        src = nic.find("source")
        model = nic.find("model")
        source = ""
        if src is not None:
            source = src.get("network") or src.get("bridge") or src.get("dev") or ""
        result.append(Nic(mac.get("address", "") if mac is not None else "", nic.get("type", ""),
                          source, model.get("type", "") if model is not None else ""))
    return result


def _addresses(dom: Any) -> dict[str, tuple[str, ...]]:
    """Adresy IPv4 maszyny po adresie MAC: z DHCP libvirt, agenta w maszynie albo ARP."""
    libvirt = connection._load_libvirt()
    found: dict[str, tuple[str, ...]] = {}
    for name in ("VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_LEASE",
                 "VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_AGENT",
                 "VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_ARP"):
        source = getattr(libvirt, name, None)
        if source is None:
            continue
        try:
            data = dom.interfaceAddresses(source, 0) or {}
        except libvirt.libvirtError:
            continue   # np. brak agenta w maszynie
        for iface in data.values():
            mac = (iface.get("hwaddr") or "").lower()
            ips = tuple(a["addr"] for a in iface.get("addrs") or []
                        if a.get("type") == 0 and not a["addr"].startswith("127."))
            if mac and ips and mac not in found:
                found[mac] = ips
    return found


def list_nics(conn: LibvirtConnection, uuid: str) -> list[Nic]:
    """Karty sieciowe z konfiguracji, z adresami IP działającej maszyny."""
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    nics = parse_nics(call("Konfiguracja maszyny",
                           lambda: dom.XMLDesc(getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2))))
    if not call("Stan maszyny", dom.isActive):
        return nics
    addrs = _addresses(dom)
    return [Nic(n.mac, n.type, n.source, n.model, addrs.get(n.mac.lower(), ())) for n in nics]


def interface_xml(target: NicTarget, model: str, mac: str = "") -> str:
    mac_xml = f"<mac address='{escape(mac)}'/>" if mac else ""
    if target.type == "network":
        source = f"<source network='{escape(target.source)}'/>"
    elif target.type == "bridge":
        source = f"<source bridge='{escape(target.source)}'/>"
    elif target.type == "direct":
        # macvtap w trybie bridge: maszyna wychodzi prosto na kartę hosta.
        source = f"<source dev='{escape(target.source)}' mode='bridge'/>"
    else:
        raise ValueError(target.type)
    return (f"<interface type='{target.type}'>{mac_xml}{source}"
            f"<model type='{escape(model or 'virtio')}'/></interface>")


def retarget(nic_el: ET.Element, target: NicTarget) -> None:
    """Zmienia w elemencie karty tylko podłączenie; MAC, model i adres PCI zostają."""
    nic_el.set("type", target.type)
    for tag in ("source", "target", "alias", "link", "virtualport"):
        for old in nic_el.findall(tag):
            nic_el.remove(old)
    fresh = ET.fromstring(interface_xml(target, "")).find("source")
    nic_el.insert(1 if nic_el.find("mac") is not None else 0, fresh)


def _with_target(nic_el: ET.Element, target: NicTarget) -> str:
    """Element karty z nowym podłączeniem jako XML."""
    retarget(nic_el, target)
    return ET.tostring(nic_el, encoding="unicode")


def _find_nic(xml: str, mac: str) -> ET.Element | None:
    for nic in ET.fromstring(xml).findall("./devices/interface"):
        m = nic.find("mac")
        if m is not None and m.get("address", "").lower() == mac.lower():
            return nic
    return None


def set_nic_target(conn: LibvirtConnection, uuid: str, mac: str, target: NicTarget) -> bool:
    """Zmienia rodzaj połączenia karty. True: zadziała dopiero po ponownym uruchomieniu."""
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    inactive = call("Konfiguracja maszyny",
                    lambda: dom.XMLDesc(getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2)))
    nic = _find_nic(inactive, mac)
    if nic is None:
        raise MachineError(MachineProblem.NOT_FOUND, f"Brak karty {mac}")
    call("Zmiana karty sieciowej",
         lambda: dom.updateDeviceFlags(_with_target(nic, target), libvirt.VIR_DOMAIN_AFFECT_CONFIG))
    if not call("Stan maszyny", dom.isActive):
        return False
    live = _find_nic(call("XML maszyny", lambda: dom.XMLDesc(0)), mac)
    if live is None:
        return True
    try:
        dom.updateDeviceFlags(_with_target(live, target), libvirt.VIR_DOMAIN_AFFECT_LIVE)
    except libvirt.libvirtError as exc:
        log.info("Zmiana karty po restarcie: %s", exc.get_error_message())
        return True
    return False


def add_nic(conn: LibvirtConnection, uuid: str, target: NicTarget) -> bool:
    """Dodaje kartę (model jak w pierwszej karcie maszyny). True: dopiero po restarcie."""
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    inactive = call("Konfiguracja maszyny",
                    lambda: dom.XMLDesc(getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2)))
    existing = parse_nics(inactive)
    model = existing[0].model if existing else "virtio"
    xml = interface_xml(target, model)
    call("Dodanie karty sieciowej",
         lambda: dom.attachDeviceFlags(xml, libvirt.VIR_DOMAIN_AFFECT_CONFIG))
    if not call("Stan maszyny", dom.isActive):
        return False
    # Ta sama karta (z tym samym MAC) na żywo, żeby po restarcie nic się nie zmieniło.
    added = [n for n in parse_nics(dom.XMLDesc(getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2)))
             if n.mac not in {e.mac for e in existing}]
    live_xml = interface_xml(target, model, added[0].mac if added else "")
    try:
        dom.attachDeviceFlags(live_xml, libvirt.VIR_DOMAIN_AFFECT_LIVE)
    except libvirt.libvirtError as exc:
        log.info("Nowa karta po restarcie: %s", exc.get_error_message())
        return True
    return False


def remove_nic(conn: LibvirtConnection, uuid: str, mac: str) -> bool:
    """Usuwa kartę. True: zniknie dopiero po restarcie (albo gdy system maszyny potwierdzi)."""
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    inactive = call("Konfiguracja maszyny",
                    lambda: dom.XMLDesc(getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2)))
    nic = _find_nic(inactive, mac)
    if nic is None:
        raise MachineError(MachineProblem.NOT_FOUND, f"Brak karty {mac}")
    call("Usunięcie karty sieciowej",
         lambda: dom.detachDeviceFlags(ET.tostring(nic, encoding="unicode"),
                                       libvirt.VIR_DOMAIN_AFFECT_CONFIG))
    if not call("Stan maszyny", dom.isActive):
        return False
    live = _find_nic(call("XML maszyny", lambda: dom.XMLDesc(0)), mac)
    if live is None:
        return False
    try:
        dom.detachDeviceFlags(ET.tostring(live, encoding="unicode"), libvirt.VIR_DOMAIN_AFFECT_LIVE)
    except libvirt.libvirtError as exc:
        log.info("Karta zniknie po restarcie: %s", exc.get_error_message())
        return True
    return _find_nic(call("XML maszyny", lambda: dom.XMLDesc(0)), mac) is not None
