"""Dyski maszyny: dodanie nowego dysku, powiększenie i odłączenie istniejącego.

CO: nowy dysk to pusty plik qcow2 w magazynie (jak w kreatorze), podłączony
na tej samej szynie co dysk systemowy. Powiększenie zmienia rozmiar pliku
dysku; zmniejszania nie ma wcale. Odłączenie tylko przy wyłączonej maszynie,
bez dysku systemowego; plik znika wyłącznie na wyraźne życzenie.

DLACZEGO bez zmniejszania: system w maszynie trzyma dane także na końcu dysku,
więc ucięcie pliku niszczy partycje. libvirt też tego nie zrobi bez osobnej
flagi (VIR_STORAGE_VOL_RESIZE_SHRINK), której tu nigdy nie podajemy.

Sprawdzone na libvirt 11.3 i QEMU 10.0 (19.12.2026):
- wyłączona maszyna: virStorageVolResize (qemu-img resize), działa także,
  gdy dysk ma snapshoty;
- działająca maszyna: tylko virDomainBlockResize; qemu-img nie dostaje
  wtedy blokady pliku ("Failed to get write lock");
- przywrócenie snapshotu sprzed powiększenia przywraca też stary rozmiar.
"""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any
from xml.sax.saxutils import escape

from kvimo.core import connection, storage
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, MachineProblem, MachineState, call, domain_state, lookup

log = logging.getLogger(__name__)

GIB = storage.GIB

# Prefiks nazwy urządzenia w maszynie dla każdej szyny.
_PREFIX = {"virtio": "vd", "sata": "sd", "scsi": "sd", "ide": "hd"}


@dataclass(frozen=True)
class DiskSlot:
    """Gdzie podłączyć nowy dysk: szyna i wolna nazwa urządzenia (np. virtio, vdb)."""

    bus: str
    target: str


def _libvirt() -> Any:
    return connection._load_libvirt()


def _inactive_xml(dom: Any) -> str:
    flag = getattr(_libvirt(), "VIR_DOMAIN_XML_INACTIVE", 2)
    return call("Konfiguracja maszyny", lambda: dom.XMLDesc(flag))


def _running(dom: Any) -> bool:
    return domain_state(dom) in (MachineState.RUNNING, MachineState.PAUSED)


def next_slot(domain_xml: str) -> DiskSlot:
    """Szyna jak u pierwszego dysku maszyny i pierwsza wolna nazwa na niej.

    DLACZEGO ta sama szyna: Windows instalowany bez sterowników virtio widzi
    tylko dyski SATA; nowy dysk virtio byłby dla niego niewidoczny. Linux ma
    dysk virtio, który jest szybszy i da się podłączyć do działającej maszyny.
    Nazwy liczymy po wszystkich dyskach i napędach, bo SATA dzielą je z CD.
    """
    root = ET.fromstring(domain_xml)
    bus = "virtio"
    for disk in root.findall("./devices/disk"):
        target = disk.find("target")
        if disk.get("device") == "disk" and target is not None and target.get("bus"):
            bus = target.get("bus", "virtio")
            break
    prefix = _PREFIX.get(bus, "vd")
    used = {t.get("dev", "") for t in root.findall("./devices/disk/target")}
    for letter in "abcdefghijklmnopqrstuvwxyz":
        if f"{prefix}{letter}" not in used:
            return DiskSlot(bus, f"{prefix}{letter}")
    raise MachineError(MachineProblem.UNKNOWN, "Brak wolnej nazwy dysku")


def disk_xml(path: str, slot: DiskSlot, fmt: str = "qcow2") -> str:
    """Opis dysku, taki sam jak dysk systemowy w szablonach (format pliku: qcow2 albo raw)."""
    source = escape(path, {"'": "&apos;"})
    return ("<disk type='file' device='disk'>"
            f"<driver name='qemu' type='{escape(fmt)}' discard='unmap'/>"
            f"<source file='{source}'/>"
            f"<target dev='{escape(slot.target)}' bus='{escape(slot.bus)}'/></disk>")


def _attach(dom: Any, xml: str, slot: DiskSlot) -> bool:
    """Podłącza opisany dysk do maszyny. True: będzie widoczny po ponownym uruchomieniu.

    Działająca maszyna dostaje dysk virtio od razu (gniazda PCIe w zapasie);
    SATA nie da się podłączyć na żywo, więc wtedy zmieniamy tylko konfigurację.
    """
    libvirt = _libvirt()
    config = libvirt.VIR_DOMAIN_AFFECT_CONFIG
    if _running(dom) and slot.bus == "virtio":
        try:
            # Na żywo i w konfiguracji naraz. Gdy część "na żywo" się nie uda,
            # libvirt nie zapisuje też konfiguracji, więc niżej próbujemy jeszcze
            # samej konfiguracji (dysk po ponownym uruchomieniu).
            call(f"Podłączenie dysku {slot.target}",
                 lambda: dom.attachDeviceFlags(xml, config | libvirt.VIR_DOMAIN_AFFECT_LIVE))
            return False
        except MachineError as exc:
            log.warning("Dysk %s nie wszedł na żywo, będzie po restarcie: %s", slot.target, exc)
    call(f"Dodanie dysku {slot.target}", lambda: dom.attachDeviceFlags(xml, config))
    return _running(dom)


def add_disk(conn: LibvirtConnection, uuid: str, size_gib: int) -> bool:
    """Tworzy pusty dysk `size_gib` GiB w magazynie i podłącza go do maszyny.

    Zwraca True, gdy dysk pojawi się dopiero po ponownym uruchomieniu maszyny.
    """
    if size_gib < 1:
        raise MachineError(MachineProblem.UNKNOWN, f"Za mały dysk: {size_gib} GiB")
    dom = lookup(conn, uuid)
    name = call("Nazwa maszyny", dom.name)
    slot = next_slot(_inactive_xml(dom))
    path = storage.create_disk(conn, name, size_gib)
    try:
        needs_restart = _attach(dom, disk_xml(path, slot), slot)
    except MachineError:
        # Pusty, nowy plik bez maszyny tylko zajmowałby miejsce: sprzątamy go.
        try:
            storage.delete_disk(conn, path)
        except Exception:  # noqa: BLE001 - błąd sprzątania nie może zasłonić właściwego
            log.exception("Nie udało się usunąć nowego dysku %s po błędzie", path)
        raise
    log.info("Maszyna %s: nowy dysk %s (%d GiB), po restarcie: %s", name, slot.target, size_gib,
             needs_restart)
    return needs_restart


def _find_disk(domain_xml: str, target: str) -> str:
    """Ścieżka pliku dysku `target` (tylko dyski, nie napędy CD)."""
    for disk in ET.fromstring(domain_xml).findall("./devices/disk"):
        tgt, src = disk.find("target"), disk.find("source")
        if disk.get("device") == "disk" and tgt is not None and tgt.get("dev") == target:
            path = src.get("file", "") if src is not None else ""
            if path:
                return path
    raise MachineError(MachineProblem.NOT_FOUND, f"Brak dysku {target}")


def grow_disk(conn: LibvirtConnection, uuid: str, target: str, new_bytes: int) -> None:
    """Powiększa dysk `target` do `new_bytes`. Mniejszy albo ten sam rozmiar: błąd.

    Wyłączona maszyna: przez magazyn (plik musi w nim leżeć). Działająca:
    przez maszynę, która od razu widzi większy dysk. W obu przypadkach system
    w maszynie musi jeszcze sam powiększyć partycję; mówi o tym okno programu.
    """
    libvirt = _libvirt()
    dom = lookup(conn, uuid)
    path = _find_disk(_inactive_xml(dom), target)
    current = int(call(f"Rozmiar dysku {target}", lambda: dom.blockInfo(target, 0))[0])
    if new_bytes <= current:
        raise MachineError(MachineProblem.NOT_SUPPORTED,
                           f"Dysk {target} można tylko powiększyć ({current} -> {new_bytes} B)")
    vol = None
    try:
        vol = conn.raw.storageVolLookupByPath(path)
    except libvirt.libvirtError:
        pass   # plik poza magazynem: wolnego miejsca nie sprawdzimy, a wyłączonej nie powiększymy
    if vol is not None:
        pool = call("Magazyn dysku", vol.storagePoolLookupByVolume)
        free = int(call("Wolne miejsce w magazynie", lambda: pool.info()[3]))
        # Ta sama zasada co przy nowym dysku: nie obiecujemy miejsca, którego nie ma.
        if new_bytes - current > free:
            raise MachineError(MachineProblem.NO_SPACE,
                               f"Powiększenie o {(new_bytes - current) // GIB} GiB, "
                               f"wolne {free // GIB} GiB")
    if _running(dom):
        call(f"Powiększenie dysku {target}",
             lambda: dom.blockResize(target, new_bytes, libvirt.VIR_DOMAIN_BLOCK_RESIZE_BYTES))
    else:
        if vol is None:
            raise storage.DiskNotManaged(path)
        # Bez flagi SHRINK: libvirt sam odmówi zmniejszenia, gdyby coś tu było nie tak.
        call(f"Powiększenie dysku {target}", lambda: vol.resize(new_bytes, 0))
    log.info("Maszyna %s: dysk %s powiększony z %d do %d B", uuid, target, current, new_bytes)


@dataclass(frozen=True)
class DiskRemoval:
    """Dane do pytania przed odłączeniem dysku i do decyzji, czy wolno usunąć plik."""

    target: str
    path: str
    system: bool              # pierwszy dysk maszyny: z niego startuje system
    running: bool
    managed: bool             # plik leży w magazynie libvirt (tylko taki program usuwa)
    snapshots: int
    used_by: tuple[str, ...]  # inne maszyny, które mają ten sam plik

    @property
    def can_remove(self) -> bool:
        return not self.system and not self.running

    @property
    def can_delete_file(self) -> bool:
        """Plik wolno skasować tylko, gdy nic innego go nie potrzebuje.

        DLACZEGO snapshoty blokują: przywrócenie snapshotu wraca do konfiguracji
        z tym dyskiem; bez pliku snapshot przestałby się przywracać.
        """
        return self.managed and not self.used_by and self.snapshots == 0


def _disk_elements(domain_xml: str) -> list[ET.Element]:
    return [d for d in ET.fromstring(domain_xml).findall("./devices/disk")
            if d.get("device") == "disk"]


def _users_of(conn: LibvirtConnection, path: str, skip_uuid: str) -> tuple[str, ...]:
    """Nazwy innych maszyn, które mają w konfiguracji ten sam plik dysku."""
    flag = getattr(_libvirt(), "VIR_DOMAIN_XML_INACTIVE", 2)
    names = []
    for dom in call("Lista maszyn", lambda: conn.raw.listAllDomains(0)):
        if dom.UUIDString() == skip_uuid:
            continue
        xml = call("Konfiguracja maszyny", lambda d=dom: d.XMLDesc(flag))
        for disk in _disk_elements(xml):
            src = disk.find("source")
            if src is not None and src.get("file") == path:
                names.append(dom.name())
                break
    return tuple(sorted(names))


def removal_info(conn: LibvirtConnection, uuid: str, target: str) -> DiskRemoval:
    """Sprawdza (tylko odczyt), czy dysk `target` można odłączyć i usunąć jego plik."""
    libvirt = _libvirt()
    dom = lookup(conn, uuid)
    xml = _inactive_xml(dom)
    path = _find_disk(xml, target)
    first = _disk_elements(xml)[0].find("target")
    system = first is not None and first.get("dev") == target
    try:
        conn.raw.storageVolLookupByPath(path)
        managed = True
    except libvirt.libvirtError:
        managed = False
    snapshots = int(call("Liczba snapshotów", lambda: dom.snapshotNum(0)))
    return DiskRemoval(target, path, system, _running(dom), managed, snapshots,
                       _users_of(conn, path, uuid))


def remove_disk(conn: LibvirtConnection, uuid: str, target: str, delete_file: bool) -> bool:
    """Odłącza dysk `target` od wyłączonej maszyny; z `delete_file` usuwa też plik.

    Zwraca True, gdy plik został usunięty. Te same warunki co w removal_info
    sprawdzamy tu jeszcze raz: stan mógł się zmienić od otwarcia pytania.
    """
    libvirt = _libvirt()
    info = removal_info(conn, uuid, target)
    if info.running:
        raise MachineError(MachineProblem.WRONG_STATE, f"Dysk {target}: maszyna działa")
    if info.system:
        raise MachineError(MachineProblem.NOT_SUPPORTED, f"Dysk {target} to dysk systemowy")
    if delete_file and not info.can_delete_file:
        raise MachineError(MachineProblem.NOT_SUPPORTED,
                           f"Pliku {info.path} nie wolno usunąć: {info}")
    dom = lookup(conn, uuid)
    element = next(d for d in _disk_elements(_inactive_xml(dom))
                   if (t := d.find("target")) is not None and t.get("dev") == target)
    xml = ET.tostring(element, encoding="unicode")
    call(f"Odłączenie dysku {target}",
         lambda: dom.detachDeviceFlags(xml, libvirt.VIR_DOMAIN_AFFECT_CONFIG))
    log.info("Maszyna %s: odłączono dysk %s (%s)", uuid, target, info.path)
    if not delete_file:
        return False
    # Najpierw odłączenie, potem plik: gdyby usuwanie się nie udało, maszyna już
    # go nie używa, a plik po prostu zostaje.
    storage.delete_disk(conn, info.path)
    return True


# --- pliki dysków w magazynie (okno "Dyski") ------------------------------------------
# CO: lista plików dysków w magazynie programu z tym, kto ich używa; usuwanie
# nieużywanych i podłączanie istniejącego pliku do maszyny.
# DLACZEGO: po odłączeniu dysku bez usuwania pliku (domyślnie) plik zostaje;
# bez tego okna śmieciłby w systemie, a usunąć go dało się tylko w terminalu.

# Pliki zmiennych UEFI maszyn leżą w tym samym magazynie (storage.create_nvram).
# To nie dyski: nie pokazujemy ich wcale, żeby nikt ich nie podłączył ani nie usunął.
_NVRAM_MARKERS = ("_VARS.", "_VARS-")


@dataclass(frozen=True)
class DiskFile:
    """Plik dysku w magazynie i kto go potrzebuje."""

    name: str
    path: str
    capacity_bytes: int
    allocation_bytes: int
    fmt: str                      # qcow2, raw...
    used_by: tuple[str, ...]      # maszyny, które mają go teraz w konfiguracji
    in_snapshots: tuple[str, ...] # maszyny, których snapshoty go potrzebują

    @property
    def unused(self) -> bool:
        return not self.used_by and not self.in_snapshots

    def attachable_to(self, machine: str) -> bool:
        """Wolny dysk albo potrzebny tylko snapshotom tej samej maszyny.

        DLACZEGO nie z cudzych snapshotów: zapis z innej maszyny zmieniłby plik,
        do którego tamten snapshot ma wrócić.
        """
        return not self.used_by and set(self.in_snapshots) <= {machine}


class DiskInUse(Exception):
    """Pliku dysku nie wolno ruszyć: używa go maszyna albo jej snapshoty."""

    def __init__(self, used_by: tuple[str, ...], in_snapshots: tuple[str, ...]) -> None:
        super().__init__(f"Dysk w użyciu: {used_by} / snapshoty: {in_snapshots}")
        self.used_by = used_by
        self.in_snapshots = in_snapshots


def _sources(domain_xml: str) -> tuple[set[str], set[str]]:
    """Pliki dysków i napędów (source file) oraz plik NVRAM z XML maszyny."""
    root = ET.fromstring(domain_xml)
    files = {s.get("file", "") for s in root.iter("source") if s.get("file")}
    nvram = {n.text.strip() for n in root.iter("nvram") if n.text and n.text.strip()}
    return files, nvram


def _references(conn: LibvirtConnection) -> tuple[dict[str, set[str]], dict[str, set[str]], set[str]]:
    """Kto używa plików: maszyny (konfiguracja i stan bieżący), snapshoty, NVRAM."""
    libvirt = _libvirt()
    flag = getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2)
    used: dict[str, set[str]] = {}
    snaps: dict[str, set[str]] = {}
    nvrams: set[str] = set()
    for dom in call("Lista maszyn", lambda: conn.raw.listAllDomains(0)):
        name = dom.name()
        try:
            xmls = [dom.XMLDesc(flag)] + ([dom.XMLDesc(0)] if dom.isActive() else [])
            snapshot_xmls = [s.getXMLDesc(0) for s in dom.listAllSnapshots(0)]
        except libvirt.libvirtError as exc:
            # Maszyna zniknęła w trakcie: jej plików nie liczymy, reszta działa dalej.
            log.debug("Pomijam maszynę %s przy liczeniu plików: %s", name, exc)
            continue
        for xml in xmls:
            files, nv = _sources(xml)
            nvrams |= nv
            for path in files:
                used.setdefault(path, set()).add(name)
        # Snapshot ma w sobie całą konfigurację maszyny z chwili zrobienia
        # (i pliki zewnętrznych snapshotów); przywrócenie wymaga tych plików.
        for xml in snapshot_xmls:
            files, nv = _sources(xml)
            nvrams |= nv
            for path in files:
                snaps.setdefault(path, set()).add(name)
    return used, snaps, nvrams


def list_disk_files(conn: LibvirtConnection, pool_name: str = storage.POOL_NAME) -> list[DiskFile]:
    """Pliki dysków w magazynie (bez obrazów ISO i plików UEFI). Tylko odczyt."""
    if storage.pool_info(conn, pool_name).status is not storage.PoolStatus.READY:
        return []
    pool = call("Magazyn dysków", lambda: conn.raw.storagePoolLookupByName(pool_name))
    # Pliki mogły dojść albo zniknąć poza Kvimo (np. virsh, virt-manager).
    call("Odświeżenie magazynu", lambda: pool.refresh(0), quiet=True)
    used, snaps, nvrams = _references(conn)
    result = []
    for vol in call("Lista plików w magazynie", lambda: pool.listAllVolumes(0)):
        name = vol.name()
        path = vol.path()
        if name.lower().endswith(".iso") or path in nvrams or any(m in name for m in _NVRAM_MARKERS):
            continue
        fmt_el = ET.fromstring(vol.XMLDesc(0)).find("./target/format")
        fmt = fmt_el.get("type", "raw") if fmt_el is not None else "raw"
        info = vol.info()   # [typ, pojemność, zajęte]
        result.append(DiskFile(name, path, int(info[1]), int(info[2]), fmt,
                               tuple(sorted(used.get(path, ()))),
                               tuple(sorted(snaps.get(path, ())))))
    return sorted(result, key=lambda f: f.name.casefold())


def _disk_file(conn: LibvirtConnection, path: str, pool_name: str) -> DiskFile:
    found = next((f for f in list_disk_files(conn, pool_name) if f.path == path), None)
    if found is None:
        raise MachineError(MachineProblem.NOT_FOUND, f"Brak pliku dysku {path}")
    return found


def delete_disk_file(conn: LibvirtConnection, path: str,
                     pool_name: str = storage.POOL_NAME) -> None:
    """Usuwa nieużywany plik dysku. Woła to ui tylko po wyraźnym potwierdzeniu.

    Użycie sprawdzamy tu jeszcze raz (nie tylko w oknie): od otwarcia okna ktoś
    mógł podłączyć ten plik do maszyny.
    """
    disk = _disk_file(conn, path, pool_name)
    if not disk.unused:
        raise DiskInUse(disk.used_by, disk.in_snapshots)
    storage.delete_disk(conn, path)


def attach_existing_disk(conn: LibvirtConnection, uuid: str, path: str,
                         pool_name: str = storage.POOL_NAME) -> bool:
    """Podłącza istniejący plik z magazynu do maszyny. True: widoczny po restarcie."""
    dom = lookup(conn, uuid)
    name = call("Nazwa maszyny", dom.name)
    disk = _disk_file(conn, path, pool_name)
    if not disk.attachable_to(name):
        raise DiskInUse(disk.used_by, disk.in_snapshots)
    slot = next_slot(_inactive_xml(dom))
    needs_restart = _attach(dom, disk_xml(path, slot, disk.fmt), slot)
    log.info("Maszyna %s: podłączono istniejący dysk %s jako %s", name, path, slot.target)
    return needs_restart


def free_space(conn: LibvirtConnection) -> int:
    """Wolne miejsce w magazynie dysków programu (0, gdy magazyn nie działa)."""
    return storage.pool_info(conn).free_bytes


@dataclass(frozen=True)
class GrowRoom:
    """Dane do okna powiększania: obecny rozmiar i ile wolno dodać."""

    current_bytes: int
    free_bytes: int | None   # wolne miejsce w magazynie dysku; None: plik poza magazynem
    running: bool
    snapshots: int = 0       # po przywróceniu starszego snapshotu dysk wraca do starego rozmiaru

    @property
    def possible(self) -> bool:
        """Wyłączonej maszyny z dyskiem spoza magazynu program nie powiększy."""
        return self.running or self.free_bytes is not None


def grow_room(conn: LibvirtConnection, uuid: str, target: str) -> GrowRoom:
    """Sprawdza (tylko odczyt), o ile można powiększyć dysk `target`."""
    libvirt = _libvirt()
    dom = lookup(conn, uuid)
    path = _find_disk(_inactive_xml(dom), target)
    current = int(call(f"Rozmiar dysku {target}", lambda: dom.blockInfo(target, 0))[0])
    free: int | None = None
    try:
        vol = conn.raw.storageVolLookupByPath(path)
    except libvirt.libvirtError:
        vol = None
    if vol is not None:
        pool = call("Magazyn dysku", vol.storagePoolLookupByVolume)
        free = int(call("Wolne miejsce w magazynie", lambda: pool.info()[3]))
    snapshots = int(call("Liczba snapshotów", lambda: dom.snapshotNum(0)))
    return GrowRoom(current, free, _running(dom), snapshots)
