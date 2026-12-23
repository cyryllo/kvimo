"""Klonowanie maszyny: niezależna kopia z własnymi dyskami.

CO: clone_info() sprawdza (tylko odczyt), czy i jakim kosztem da się zrobić kopię,
a clone_machine() kopiuje dyski i plik UEFI, po czym zapisuje nową maszynę.

DLACZEGO tak:
- Tylko wyłączona maszyna: dysk kopiowany w trakcie pracy byłby niespójny.
- Pełna kopia dysków, a nie nakładka (backing file) na oryginał: przy nakładce
  uruchomienie albo usunięcie oryginału psuje kopię.
- Pliki kopiuje usługa libvirt (virStorageVolCreateXMLFrom, w środku qemu-img),
  więc nie trzeba sudo. Kopia ma tylko bieżący stan dysku, bez snapshotów.
- Kopia dostaje nowy UUID i nowe adresy MAC; inaczej dwie maszyny w jednej
  sieci dostawałyby ten sam adres. Stan TPM jest przypisany do UUID i nie
  da się go skopiować przez libvirt: kopia zaczyna z pustym.
"""

from __future__ import annotations

import logging
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from enum import Enum, auto
from typing import Any
from xml.sax.saxutils import escape

from kvimo.core import connection, networks, storage
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import (
    KVIMO_NS, MachineError, MachineProblem, MachineState, call, lookup, register_namespaces,
    require_state,
)
from kvimo.core.networks import NicTarget

log = logging.getLogger(__name__)

# Gniazda, które libvirt zakłada osobno dla każdej maszyny (np. kanał agenta).
_LIBVIRT_RUNTIME = ("/var/lib/libvirt/qemu/", "/run/libvirt/qemu/")


class CloneProblem(Enum):
    """Dlaczego tej maszyny nie da się sklonować."""

    DISK_OUTSIDE_POOL = auto()   # dysk poza magazynem libvirt albo nie jest plikiem
    SAVED_STATE = auto()         # maszyna uśpiona do pliku: dysk nie jest w spójnym stanie


class CloneBlocked(Exception):
    def __init__(self, problem: CloneProblem, detail: str = "") -> None:
        super().__init__(f"{problem.name}: {detail}")
        self.problem = problem
        self.detail = detail


@dataclass(frozen=True)
class CloneInfo:
    """Dane do okna klonowania."""

    needed_bytes: int   # ile miejsca zajmą kopie dysków
    free_bytes: int     # najmniej wolnego miejsca w używanych magazynach
    has_tpm: bool
    disk_bytes: int = 0 # rozmiar pierwszego (systemowego) dysku, widziany przez maszynę

    @property
    def fits(self) -> bool:
        return self.needed_bytes < self.free_bytes


@dataclass(frozen=True)
class NicChoice:
    """Karta sieciowa kopii: `origin` to numer karty oryginału (None: nowa karta)."""

    origin: int | None
    target: NicTarget


@dataclass(frozen=True)
class CloneOptions:
    """Czym kopia ma się różnić od oryginału. None: tak samo jak w oryginale."""

    vcpus: int | None = None
    memory_mib: int | None = None
    nics: tuple[NicChoice, ...] | None = None
    disk_bytes: int | None = None   # nowy rozmiar pierwszego dysku; tylko większy


def _inactive_xml(dom: Any) -> str:
    flag = connection._load_libvirt().VIR_DOMAIN_XML_INACTIVE
    return call("Konfiguracja maszyny", lambda: dom.XMLDesc(flag))


def _writable_disks(root: ET.Element) -> list[ET.Element]:
    """Dyski, które kopia musi mieć własne. Płyty w napędach są tylko do odczytu."""
    return [d for d in root.findall("./devices/disk") if d.get("device", "disk") != "cdrom"
            and d.find("source") is not None]


def _volume(conn: LibvirtConnection, path: str) -> Any | None:
    try:
        return conn.raw.storageVolLookupByPath(path)
    except connection._load_libvirt().libvirtError:
        return None


def _disk_volumes(conn: LibvirtConnection, root: ET.Element) -> list[tuple[ET.Element, Any]]:
    """Pary (element <source>, wolumin) dla dysków maszyny; CloneBlocked, gdy się nie da."""
    result = []
    for disk in _writable_disks(root):
        source = disk.find("source")
        path = source.get("file", "")
        vol = _volume(conn, path) if path else None
        if vol is None:
            target = disk.find("target")
            name = target.get("dev", "") if target is not None else ""
            raise CloneBlocked(CloneProblem.DISK_OUTSIDE_POOL, path or name)
        result.append((source, vol))
    return result


def _prepare(conn: LibvirtConnection, uuid: str) -> tuple[ET.Element, list[tuple[ET.Element, Any]]]:
    """Wspólne warunki obu funkcji: wyłączona, bez zapisanego stanu, dyski w magazynie."""
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.SHUTOFF}, "Klonowanie")
    if call("Zapisany stan maszyny", lambda: dom.hasManagedSaveImage(0)):
        raise CloneBlocked(CloneProblem.SAVED_STATE)
    xml = _inactive_xml(dom)
    register_namespaces(xml)
    root = ET.fromstring(xml)
    return root, _disk_volumes(conn, root)


def _space(volumes: list[tuple[ET.Element, Any]]) -> tuple[int, int]:
    """(potrzebne, wolne) w bajtach dla najciaśniejszego z używanych magazynów."""
    pools: dict[str, tuple[int, int]] = {}
    for _source, vol in volumes:
        pool = call("Magazyn dysku", vol.storagePoolLookupByVolume)
        used = int(call("Rozmiar dysku", vol.info)[2])
        need, free = pools.get(pool.name(), (0, 0))
        free = free or int(call("Wolne miejsce w magazynie", pool.info)[3])
        pools[pool.name()] = (need + used, free)
    return min(pools.values(), key=lambda p: p[1] - p[0], default=(0, 1))


def clone_info(conn: LibvirtConnection, uuid: str) -> CloneInfo:
    """Sprawdza (tylko odczyt), czy maszynę da się sklonować i ile miejsca to zajmie."""
    root, volumes = _prepare(conn, uuid)
    needed, free = _space(volumes)
    size = int(call("Rozmiar dysku", volumes[0][1].info)[1]) if volumes else 0
    return CloneInfo(needed, free, root.find("./devices/tpm") is not None, size)


def _copy_volume(vol: Any, base: str) -> str:
    """Kopiuje plik w tym samym magazynie i formacie. Zwraca ścieżkę kopii."""
    pool = call("Magazyn dysku", vol.storagePoolLookupByVolume)
    fmt_el = ET.fromstring(call("Opis dysku", lambda: vol.XMLDesc(0))).find("./target/format")
    fmt = fmt_el.get("type", "raw") if fmt_el is not None else "raw"
    ext = os.path.splitext(vol.name())[1] or f".{fmt}"
    name = storage._free_volume_name(pool, base, ext)
    xml = (f"<volume><name>{escape(name)}</name>"
           f"<capacity unit='bytes'>{int(vol.info()[1])}</capacity>"
           f"<target><format type='{fmt}'/></target></volume>")
    copy = call(f"Kopiowanie dysku {vol.name()}", lambda: pool.createXMLFrom(xml, vol, 0))
    path = call("Ścieżka kopii dysku", copy.path)
    log.info("Skopiowano %s do %s", vol.path(), path)
    return path


def _new_identity(root: ET.Element, name: str) -> None:
    """Usuwa z konfiguracji wszystko, co musi być inne niż w oryginale.

    Czego nie ma w XML, to libvirt nadaje sam (UUID, adresy MAC, ścieżki gniazd).
    """
    root.find("name").text = name
    for parent, tag in ((root, "uuid"), (root, "title")):
        for el in parent.findall(tag):
            parent.remove(el)
    metadata = root.find("metadata")   # kopia szablonu jest zwykłą maszyną
    if metadata is not None:
        for mark in metadata.findall(f"{{{KVIMO_NS}}}machine"):
            metadata.remove(mark)
    genid = root.find("genid")   # "to jest kopia" dla Windows Server; pusty = nowy
    if genid is not None:
        genid.text = None
    # UUID w opisie sprzętu (SMBIOS) musi się zgadzać z UUID maszyny.
    for system in root.findall("./sysinfo/system"):
        for entry in system.findall("entry[@name='uuid']"):
            system.remove(entry)
    devices = root.find("devices")
    if devices is None:
        return
    for nic in devices.findall("interface"):
        for mac in nic.findall("mac"):
            nic.remove(mac)
    for cid in devices.findall("./vsock/cid[@auto='yes']"):
        cid.attrib.pop("address", None)
    for channel in devices.findall("channel"):
        for source in channel.findall("source"):
            if source.get("path", "").startswith(_LIBVIRT_RUNTIME):
                channel.remove(source)


def _set_text(root: ET.Element, tag: str, text: str) -> None:
    el = root.find(tag)
    if el is not None:
        el.text = text


def _apply_options(root: ET.Element, options: CloneOptions) -> None:
    """Procesor, pamięć i karty sieciowe kopii, jeszcze przed jej zapisaniem."""
    if options.vcpus is not None:
        _set_text(root, "vcpu", str(options.vcpus))
        root.find("vcpu").attrib.pop("current", None)
        for old in root.findall("vcpus"):
            root.remove(old)
        topology = root.find("./cpu/topology")
        if topology is not None:
            # Iloczyn musi się zgadzać z liczbą procesorów, inaczej libvirt odmówi.
            topology.attrib.clear()
            topology.attrib.update(sockets="1", cores=str(options.vcpus), threads="1")
    if options.memory_mib is not None:
        for tag in ("memory", "currentMemory"):
            _set_text(root, tag, str(options.memory_mib))
            if (el := root.find(tag)) is not None:
                el.set("unit", "MiB")
    if options.nics is not None:
        _apply_nics(root.find("devices"), options.nics)


def _apply_nics(devices: ET.Element, choices: tuple[NicChoice, ...]) -> None:
    originals = devices.findall("interface")
    models = [m.get("type", "") for nic in originals if (m := nic.find("model")) is not None]
    kept = {c.origin for c in choices}
    for choice in choices:
        if choice.origin is not None:
            # Model i gniazdo PCI zostają: system widzi kartę pod tą samą nazwą.
            networks.retarget(originals[choice.origin], choice.target)
        else:
            devices.append(ET.fromstring(networks.interface_xml(
                choice.target, models[0] if models else "virtio")))
    for i, nic in enumerate(originals):
        if i not in kept:
            devices.remove(nic)


def _grow(conn: LibvirtConnection, path: str, new_bytes: int) -> None:
    vol = call("Szukanie kopii dysku", lambda: conn.raw.storageVolLookupByPath(path))
    call("Powiększenie dysku kopii", lambda: vol.resize(new_bytes, 0))


def clone_machine(conn: LibvirtConnection, uuid: str, new_name: str,
                  options: CloneOptions = CloneOptions()) -> str:
    """Robi kopię wyłączonej maszyny i zwraca UUID kopii. Trwa tyle, co kopiowanie dysków.

    Przy błędzie usuwa pliki, które sama zdążyła założyć. Oryginału nie zmienia.
    """
    name = new_name.strip()
    if not name:
        raise MachineError(MachineProblem.NOT_SUPPORTED, "Pusta nazwa maszyny")
    root, volumes = _prepare(conn, uuid)
    # Nazwa i miejsce przed kopiowaniem: szkoda czekać kilka minut na błąd.
    taken = {d.name().casefold() for d in call("Lista maszyn", conn.raw.listAllDomains)}
    if name.casefold() in taken:
        raise MachineError(MachineProblem.ALREADY_EXISTS, f"Maszyna {name!r} już jest")
    needed, free = _space(volumes)
    size = int(call("Rozmiar dysku", volumes[0][1].info)[1]) if volumes else 0
    grow = options.disk_bytes if options.disk_bytes and options.disk_bytes != size else 0
    if grow and grow < size:
        raise MachineError(MachineProblem.NOT_SUPPORTED, "Dysk można tylko powiększyć")
    if grow:
        needed += grow - size   # nie obiecujemy miejsca, którego nie ma (jak przy nowym dysku)
    if needed >= free:
        raise MachineError(MachineProblem.NO_SPACE, f"Potrzebne {needed} B, wolne {free} B")

    base = storage.safe_file_base(name)
    created: list[str] = []
    try:
        for source, vol in volumes:
            path = _copy_volume(vol, base)
            created.append(path)
            source.set("file", path)
        if grow:
            _grow(conn, created[0], grow)
        # Kopia pliku jest samodzielna, więc nie ma już łańcucha plików pod spodem.
        for disk in _writable_disks(root):
            for chain in disk.findall("backingStore"):
                disk.remove(chain)
        nvram = root.find("./os/nvram")
        if nvram is not None and nvram.text and nvram.text.strip():
            vol = _volume(conn, nvram.text.strip())
            if vol is not None:
                nvram.text = _copy_volume(vol, f"{base}_VARS")
                created.append(nvram.text)
            else:
                # Plik UEFI poza magazynem (np. maszyna z virt-managera): libvirt
                # założy nowy ze wzorca. System startuje wtedy z domyślnego miejsca.
                nvram.text = None
        _apply_options(root, options)
        _new_identity(root, name)
        xml = ET.tostring(root, encoding="unicode")
        dom = call("Zapis kopii maszyny", lambda: conn.raw.defineXML(xml))
    except BaseException:
        for path in created:
            try:
                storage.delete_disk(conn, path)
            except Exception:  # noqa: BLE001 (sprzątanie: ważniejszy jest pierwszy błąd)
                log.warning("Nie udało się usunąć niepełnej kopii %s", path, exc_info=True)
        raise
    log.info("Maszyna %s sklonowana jako %s (%s)", uuid, name, dom.UUIDString())
    return dom.UUIDString()
