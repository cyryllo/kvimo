"""Wspólne foldery: katalog hosta widoczny w maszynie przez virtiofs.

CO: lista, dodawanie i usuwanie wspólnych folderów maszyny.

DLACZEGO tak:
- virtiofs wymaga pamięci maszyny współdzielonej z procesem virtiofsd
  (<memoryBacking><source type='memfd'/><access mode='shared'/>). To ustawienie
  da się zmienić tylko w zapisanej konfiguracji (nie ma do tego osobnego
  wywołania libvirt), więc zmieniamy XML maszyny i zapisujemy go od nowa.
- W działającej maszynie folder dochodzi na żywo, jeśli maszyna już ma pamięć
  współdzieloną. W przeciwnym razie zadziała po ponownym uruchomieniu.
- virtiofsd uruchamia usługa libvirt (root), więc widzi też katalog domowy
  z prawami 700. Program nie pozwala udostępnić katalogów systemowych.
"""

from __future__ import annotations

import logging
import os
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from xml.sax.saxutils import escape

from kvimo.core import connection
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, MachineProblem, MachineState, call, domain_state, lookup

log = logging.getLogger(__name__)

MAX_TAG = 36   # tag virtiofs ma najwyżej 36 bajtów (specyfikacja virtio-fs)
# Katalogi, których nie udostępniamy: maszyna mogłaby zepsuć system hosta.
FORBIDDEN = ("/", "/bin", "/boot", "/dev", "/etc", "/lib", "/lib64", "/proc", "/root",
             "/run", "/sbin", "/sys", "/usr", "/var")


@dataclass(frozen=True)
class Share:
    source: str     # katalog na hoście
    tag: str        # nazwa, pod którą maszyna montuje folder
    readonly: bool


class ShareProblem(Exception):
    """Katalog nie nadaje się do udostępnienia. `reason`: missing / system / exists."""

    def __init__(self, reason: str, path: str) -> None:
        super().__init__(f"{reason}: {path}")
        self.reason = reason
        self.path = path


def parse_shares(xml: str) -> list[Share]:
    result = []
    for fs in ET.fromstring(xml).findall("./devices/filesystem"):
        driver, source, target = fs.find("driver"), fs.find("source"), fs.find("target")
        if driver is None or driver.get("type") != "virtiofs" or source is None or target is None:
            continue
        result.append(Share(source.get("dir", ""), target.get("dir", ""),
                            fs.find("readonly") is not None))
    return result


def has_shared_memory(xml: str) -> bool:
    backing = ET.fromstring(xml).find("memoryBacking")
    if backing is None:
        return False
    access = backing.find("access")
    return access is not None and access.get("mode") == "shared"


def make_tag(path: str, taken: set[str]) -> str:
    """Tag z nazwy katalogu: "~/Dokumenty/projekty" -> "projekty" (ASCII, unikalny)."""
    name = os.path.basename(os.path.normpath(path)) or "folder"
    name = name.replace("ł", "l").replace("Ł", "L")
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-")[: MAX_TAG - 3] or "folder"
    tag, n = base, 2
    while tag in taken:
        tag, n = f"{base}-{n}", n + 1
    return tag


def check_path(path: str) -> str:
    """Ścieżka bezwzględna katalogu albo ShareProblem."""
    real = os.path.realpath(os.path.expanduser(path))
    if not os.path.isdir(real):
        raise ShareProblem("missing", path)
    if real in FORBIDDEN:
        raise ShareProblem("system", path)
    return real


def filesystem_xml(share: Share) -> str:
    readonly = "<readonly/>" if share.readonly else ""
    return ("<filesystem type='mount' accessmode='passthrough'>"
            "<driver type='virtiofs'/>"
            f"<source dir='{escape(share.source, {chr(39): '&apos;'})}'/>"
            f"<target dir='{escape(share.tag)}'/>{readonly}</filesystem>")


def _register_namespaces(xml: str) -> None:
    # ElementTree zapisuje obce przestrzenie nazw jako ns0, ns1... Rejestrujemy
    # przedrostki z oryginału (np. libosinfo w metadanych), żeby XML wyglądał tak samo.
    for prefix, uri in re.findall(r'xmlns:([A-Za-z0-9_.-]+)="([^"]+)"', xml):
        ET.register_namespace(prefix, uri)


def with_share(xml: str, share: Share) -> str:
    """XML maszyny z dodanym folderem i pamięcią współdzieloną (jeśli jej brakowało)."""
    _register_namespaces(xml)
    root = ET.fromstring(xml)
    backing = root.find("memoryBacking")
    if backing is None:
        backing = ET.Element("memoryBacking")
        # memoryBacking stoi w XML libvirt zaraz po pamięci; libvirt i tak sam
        # układa elementy przy zapisie, ale trzymamy porządek dla czytelności.
        # Jawne "is None": element bez dzieci jest w Pythonie "fałszywy",
        # więc zapis "a or b" wybrałby zawsze drugi.
        anchor = root.find("currentMemory")
        if anchor is None:
            anchor = root.find("memory")
        index = list(root).index(anchor) + 1 if anchor is not None else 0
        root.insert(index, backing)
    if backing.find("source") is None:
        ET.SubElement(backing, "source", type="memfd")
    access = backing.find("access")
    if access is None:
        access = ET.SubElement(backing, "access")
    access.set("mode", "shared")
    devices = root.find("devices")
    if devices is None:
        devices = ET.SubElement(root, "devices")
    devices.append(ET.fromstring(filesystem_xml(share)))
    return ET.tostring(root, encoding="unicode")


def without_share(xml: str, tag: str) -> str:
    _register_namespaces(xml)
    root = ET.fromstring(xml)
    devices = root.find("devices")
    if devices is not None:
        for fs in devices.findall("filesystem"):
            target = fs.find("target")
            if target is not None and target.get("dir") == tag:
                devices.remove(fs)
    return ET.tostring(root, encoding="unicode")


def list_shares(conn: LibvirtConnection, uuid: str) -> list[Share]:
    """Foldery z zapisanej konfiguracji (także te, które zadziałają po restarcie)."""
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    flags = getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2)
    return parse_shares(call("Konfiguracja maszyny", lambda: dom.XMLDesc(flags)))


def add_share(conn: LibvirtConnection, uuid: str, path: str, readonly: bool = False) -> bool:
    """Dodaje wspólny folder. Zwraca True, gdy zadziała dopiero po ponownym uruchomieniu."""
    libvirt = connection._load_libvirt()
    source = check_path(path)
    dom = lookup(conn, uuid)
    inactive = call("Konfiguracja maszyny",
                    lambda: dom.XMLDesc(getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2)))
    current = parse_shares(inactive)
    if any(s.source == source for s in current):
        raise ShareProblem("exists", path)
    share = Share(source, make_tag(source, {s.tag for s in current}), readonly)
    call("Zapis konfiguracji maszyny", lambda: conn.raw.defineXML(with_share(inactive, share)))
    log.info("Wspólny folder %s (%s) w %s", source, share.tag, uuid)

    if domain_state(dom) not in (MachineState.RUNNING, MachineState.PAUSED):
        return False
    live = call("XML maszyny", lambda: dom.XMLDesc(0))
    if not has_shared_memory(live):
        return True   # maszyna wystartowała bez pamięci współdzielonej
    try:
        dom.attachDeviceFlags(filesystem_xml(share), libvirt.VIR_DOMAIN_AFFECT_LIVE)
    except libvirt.libvirtError as exc:
        log.info("Folder dopiero po restarcie: %s", exc.get_error_message())
        return True
    return False


def remove_share(conn: LibvirtConnection, uuid: str, tag: str) -> bool:
    """Usuwa wspólny folder (pliki na hoście zostają). True: zniknie dopiero po restarcie."""
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    inactive = call("Konfiguracja maszyny",
                    lambda: dom.XMLDesc(getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2)))
    share = next((s for s in parse_shares(inactive) if s.tag == tag), None)
    if share is None:
        raise MachineError(MachineProblem.NOT_FOUND, f"Brak folderu {tag}")
    call("Zapis konfiguracji maszyny", lambda: conn.raw.defineXML(without_share(inactive, tag)))
    if domain_state(dom) not in (MachineState.RUNNING, MachineState.PAUSED):
        return False
    live = parse_shares(call("XML maszyny", lambda: dom.XMLDesc(0)))
    if not any(s.tag == tag for s in live):
        return False
    try:
        dom.detachDeviceFlags(filesystem_xml(share), libvirt.VIR_DOMAIN_AFFECT_LIVE)
    except libvirt.libvirtError as exc:
        log.info("Folder zniknie po restarcie: %s", exc.get_error_message())
        return True
    # Odłączenie urządzenia PCI czeka na zgodę systemu w maszynie; libvirt może
    # wrócić z sukcesem, zanim urządzenie naprawdę zniknie. Sprawdzamy.
    still = parse_shares(call("XML maszyny", lambda: dom.XMLDesc(0)))
    return any(s.tag == tag for s in still)


@dataclass(frozen=True)
class ShareStatus:
    share: Share
    pending: bool   # zapisany, ale działająca maszyna go jeszcze nie ma (albo odwrotnie)


def share_status(conn: LibvirtConnection, uuid: str) -> list[ShareStatus]:
    """Foldery z konfiguracji, z informacją, czy działająca maszyna już je widzi."""
    dom = lookup(conn, uuid)
    config = list_shares(conn, uuid)
    if domain_state(dom) not in (MachineState.RUNNING, MachineState.PAUSED):
        return [ShareStatus(s, False) for s in config]
    live = {s.tag for s in parse_shares(call("XML maszyny", lambda: dom.XMLDesc(0)))}
    return [ShareStatus(s, s.tag not in live) for s in config]
