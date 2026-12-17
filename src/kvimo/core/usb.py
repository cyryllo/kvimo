"""Urządzenia USB hosta: lista, podpinanie do działającej maszyny i reguły automatyczne.

CO:
- list_host_devices(): urządzenia USB widziane przez libvirt (bez koncentratorów),
  z rodzajem (klawiatura/mysz, pamięć, kamera...) i informacją, która maszyna
  ich teraz używa.
- attach()/detach(): podpięcie na żywo do działającej maszyny.
- apply_rules(): reguły "to urządzenie zawsze do tej maszyny" (producent i model).

DLACZEGO tylko na żywo, bez zapisu w konfiguracji maszyny: numer magistrali
i urządzenia zmienia się po każdym podłączeniu, a dwa takie same pendrive'y
mają ten sam producent i model. Trwałe przypisanie robią reguły, sprawdzane
przy starcie maszyny i przy podłączeniu urządzenia (zdarzenia libvirt).

Podpinanie przez libvirt (hostdev, tryb managed): usługa sama nadaje prawa do
/dev/bus/usb i oddaje urządzenie hostowi po odpięciu albo wyłączeniu maszyny.
"""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from enum import Enum, auto

from kvimo.core import connection
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, MachineProblem, MachineState, call, domain_state, lookup

log = logging.getLogger(__name__)

ROOT_HUB_VENDOR = 0x1D6B   # Linux Foundation: koncentratory główne kontrolerów USB


class UsbKind(Enum):
    INPUT = auto()     # klawiatura, mysz, pilot (klasa HID 3)
    STORAGE = auto()   # pamięć USB, dysk (klasa 8)
    CAMERA = auto()    # kamera (klasa 14)
    AUDIO = auto()     # karta dźwiękowa, słuchawki (klasa 1)
    OTHER = auto()


_KIND_BY_CLASS = {8: UsbKind.STORAGE, 14: UsbKind.CAMERA, 1: UsbKind.AUDIO}
HID_CLASS = 3
# Protokół rozruchowy HID: 1 = klawiatura, 2 = mysz. Inne urządzenia HID
# (sterownik podświetlenia, przyciski głośności w karcie dźwiękowej) mają 0
# i nie są klawiaturą ani myszą, więc nie straszymy ich odłączeniem.
HID_BOOT_PROTOCOLS = (1, 2)
# Gdy urządzenie ma kilka interfejsów (np. słuchawki z przyciskami HID), wygrywa
# rodzaj, który lepiej je opisuje; klawiatura/mysz tylko, gdy nic innego nie pasuje.
_KIND_PRIORITY = (UsbKind.STORAGE, UsbKind.CAMERA, UsbKind.AUDIO, UsbKind.INPUT)


def interface_kind(cls: int | None, protocol: int | None) -> UsbKind | None:
    """Rodzaj z klasy i protokołu jednego interfejsu USB (None: nic ważnego)."""
    if cls == HID_CLASS:
        return UsbKind.INPUT if protocol in HID_BOOT_PROTOCOLS else None
    return _KIND_BY_CLASS.get(cls if cls is not None else -1)


@dataclass(frozen=True)
class UsbDevice:
    name: str          # nazwa w libvirt, np. "usb_1_9"
    vendor_id: int
    product_id: int
    vendor: str        # np. "Kingston Technology"
    product: str       # np. "DataTraveler 3.0"
    bus: int
    device: int
    kind: UsbKind
    used_by: str = ""  # UUID maszyny, która go teraz używa

    @property
    def key(self) -> tuple[int, int]:
        """Producent i model: po tym rozpoznają urządzenie reguły."""
        return (self.vendor_id, self.product_id)

    @property
    def label(self) -> str:
        if self.product and self.vendor and self.vendor.lower() not in self.product.lower():
            return f"{self.vendor} {self.product}"
        return self.product or self.vendor or f"{self.vendor_id:04x}:{self.product_id:04x}"


@dataclass(frozen=True)
class AttachedUsb:
    """Urządzenie USB w XML maszyny (hostdev)."""

    vendor_id: int
    product_id: int
    bus: int | None
    device: int | None


@dataclass(frozen=True)
class UsbRule:
    """Reguła: urządzenie o tym producencie i modelu zawsze do tej maszyny."""

    vendor_id: int
    product_id: int
    machine: str   # UUID maszyny


def _int(text: str | None) -> int | None:
    if not text:
        return None
    try:
        return int(text, 0)
    except ValueError:
        return None


def parse_node_device(xml: str) -> tuple[str, int, int, str, str, int, int] | None:
    """(nazwa, vid, pid, producent, model, magistrala, urządzenie) z XML urządzenia libvirt."""
    root = ET.fromstring(xml)
    cap = root.find("./capability[@type='usb_device']")
    if cap is None:
        return None
    vendor, product = cap.find("vendor"), cap.find("product")
    vid = _int(vendor.get("id")) if vendor is not None else None
    pid = _int(product.get("id")) if product is not None else None
    bus, dev = _int(cap.findtext("bus")), _int(cap.findtext("device"))
    if vid is None or pid is None or bus is None or dev is None:
        return None
    return (root.findtext("name") or "", vid, pid,
            (vendor.text or "").strip() if vendor is not None else "",
            (product.text or "").strip() if product is not None else "", bus, dev)


def parse_attached(domain_xml: str) -> list[AttachedUsb]:
    """Urządzenia USB hosta podpięte do maszyny (z jej XML)."""
    result = []
    for hostdev in ET.fromstring(domain_xml).findall("./devices/hostdev[@type='usb']"):
        source = hostdev.find("source")
        if source is None:
            continue
        vendor, product, address = source.find("vendor"), source.find("product"), source.find("address")
        vid = _int(vendor.get("id")) if vendor is not None else None
        pid = _int(product.get("id")) if product is not None else None
        if vid is None or pid is None:
            continue
        result.append(AttachedUsb(
            vid, pid,
            _int(address.get("bus")) if address is not None else None,
            _int(address.get("device")) if address is not None else None))
    return result


def hostdev_xml(dev: UsbDevice) -> str:
    """XML podpięcia. Adres (magistrala, urządzenie) odróżnia dwa takie same urządzenia."""
    return ("<hostdev mode='subsystem' type='usb' managed='yes'><source>"
            f"<vendor id='0x{dev.vendor_id:04x}'/><product id='0x{dev.product_id:04x}'/>"
            f"<address bus='{dev.bus}' device='{dev.device}'/>"
            "</source></hostdev>")


def _matches(att: AttachedUsb, dev: UsbDevice) -> bool:
    if (att.vendor_id, att.product_id) != dev.key:
        return False
    if att.bus is None or att.device is None:
        return True
    return (att.bus, att.device) == (dev.bus, dev.device)


def _kinds(conn: LibvirtConnection) -> dict[str, UsbKind]:
    """Rodzaj urządzenia z klas jego interfejsów (osobne urządzenia libvirt "usb_interface")."""
    libvirt = connection._load_libvirt()
    flag = getattr(libvirt, "VIR_CONNECT_LIST_NODE_DEVICES_CAP_USB_INTERFACE", 0)
    classes: dict[str, set[UsbKind]] = {}
    for iface in call("Interfejsy USB", lambda: conn.raw.listAllDevices(flag), quiet=True):
        try:
            root = ET.fromstring(iface.XMLDesc(0))
        except libvirt.libvirtError:
            continue   # urządzenie właśnie odłączone
        kind = interface_kind(_int(root.findtext("./capability/class")),
                              _int(root.findtext("./capability/protocol")))
        if kind is not None:
            classes.setdefault(root.findtext("parent") or "", set()).add(kind)
    return {parent: next(k for k in _KIND_PRIORITY if k in kinds)
            for parent, kinds in classes.items()}


def list_host_devices(conn: LibvirtConnection) -> list[UsbDevice]:
    """Urządzenia USB hosta (bez koncentratorów), z maszyną, która ich używa."""
    libvirt = connection._load_libvirt()
    flag = getattr(libvirt, "VIR_CONNECT_LIST_NODE_DEVICES_CAP_USB_DEV", 0)
    kinds = _kinds(conn)
    # Kto czego używa: działające maszyny i ich podpięte urządzenia.
    attached: list[tuple[str, AttachedUsb]] = []
    active = getattr(libvirt, "VIR_CONNECT_LIST_DOMAINS_ACTIVE", 1)
    for dom in call("Lista działających maszyn", lambda: conn.raw.listAllDomains(active)):
        try:
            attached += [(dom.UUIDString(), a) for a in parse_attached(dom.XMLDesc(0))]
        except libvirt.libvirtError:
            continue
    devices = []
    for node in call("Lista urządzeń USB", lambda: conn.raw.listAllDevices(flag)):
        try:
            parsed = parse_node_device(node.XMLDesc(0))
        except libvirt.libvirtError:
            continue
        if parsed is None:
            continue
        name, vid, pid, vendor, product, bus, dev = parsed
        # Koncentratory nic nie dają maszynie, a ich podpięcie odcięłoby wszystko za nimi.
        if vid == ROOT_HUB_VENDOR or "hub" in product.lower():
            continue
        device = UsbDevice(name, vid, pid, vendor, product, bus, dev, kinds.get(name, UsbKind.OTHER))
        owner = next((uuid for uuid, a in attached if _matches(a, device)), "")
        devices.append(UsbDevice(name, vid, pid, vendor, product, bus, dev, device.kind, owner))
    return sorted(devices, key=lambda d: d.label.casefold())


def _require_running(dom: object) -> None:
    if domain_state(dom) not in (MachineState.RUNNING, MachineState.PAUSED):
        raise MachineError(MachineProblem.WRONG_STATE, "USB: maszyna nie działa")


def attach(conn: LibvirtConnection, uuid: str, dev: UsbDevice) -> None:
    """Podpina urządzenie do działającej maszyny (na żywo, bez zapisu w konfiguracji)."""
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    _require_running(dom)
    call(f"Podpinanie {dev.label}",
         lambda: dom.attachDeviceFlags(hostdev_xml(dev), libvirt.VIR_DOMAIN_AFFECT_LIVE))
    log.info("USB %s podpięte do %s", dev.label, uuid)


def detach(conn: LibvirtConnection, uuid: str, dev: UsbDevice) -> None:
    """Odpina urządzenie i oddaje je hostowi."""
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    # Odpinamy dokładnie to, co jest w XML maszyny (z adresem albo bez).
    for att in parse_attached(call("XML maszyny", lambda: dom.XMLDesc(0))):
        if _matches(att, dev):
            call(f"Odpinanie {dev.label}",
                 lambda: dom.detachDeviceFlags(hostdev_xml(dev), libvirt.VIR_DOMAIN_AFFECT_LIVE))
            log.info("USB %s odpięte od %s", dev.label, uuid)
            return


def rules_to_apply(devices: list[UsbDevice], rules: list[UsbRule],
                   running: set[str]) -> list[tuple[str, UsbDevice]]:
    """Co podpiąć według reguł: wolne urządzenia, których maszyna z reguły działa."""
    todo = []
    for dev in devices:
        if dev.used_by:
            continue
        for rule in rules:
            if (rule.vendor_id, rule.product_id) == dev.key and rule.machine in running:
                todo.append((rule.machine, dev))
                break
    return todo


def apply_rules(conn: LibvirtConnection, rules: list[UsbRule]) -> list[tuple[str, UsbDevice]]:
    """Podpina urządzenia według reguł. Zwraca, co podpięto. Błędy pojedynczych pomija."""
    if not rules:
        return []
    libvirt = connection._load_libvirt()
    active = getattr(libvirt, "VIR_CONNECT_LIST_DOMAINS_RUNNING", 16)
    running = {d.UUIDString() for d in call("Działające maszyny",
                                            lambda: conn.raw.listAllDomains(active))}
    done = []
    for uuid, dev in rules_to_apply(list_host_devices(conn), rules, running):
        try:
            attach(conn, uuid, dev)
            done.append((uuid, dev))
        except MachineError as exc:
            log.warning("Reguła USB %s -> %s: %s", dev.label, uuid, exc.details)
    return done
