"""Biblioteka obrazów płyt (ISO) i napędy CD/DVD maszyn.

CO:
- Biblioteka: pliki .iso w magazynie maszyn ("default", /var/lib/libvirt/images).
  Dodanie obrazu wgrywa plik do magazynu strumieniem libvirt (z postępem),
  usunięcie jest możliwe, gdy obrazu nie używa żadna maszyna.
- Napędy maszyny: lista, włożenie i wysunięcie płyty (także na włączonej
  maszynie), dodanie i usunięcie napędu.

DLACZEGO biblioteka zamiast plików z katalogu domowego: maszyny działają jako
osobny użytkownik systemu (libvirt-qemu) i nie czytają katalogu domowego
z prawami 700. Obraz wgrany raz do magazynu jest dostępny dla wszystkich
maszyn i nie wymaga zmiany żadnych uprawnień (pomysł użytkownika, jak w Proxmoxie).
"""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from xml.sax.saxutils import escape

from kvimo.core import connection, storage
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, MachineProblem, MachineState, call, domain_state, lookup

log = logging.getLogger(__name__)

ISO_EXT = ".iso"


@dataclass(frozen=True)
class IsoImage:
    name: str                   # nazwa pliku w bibliotece, np. "debian-13.2.0-amd64-netinst.iso"
    path: str                   # pełna ścieżka w magazynie
    size: int                   # bajty
    used_by: tuple[str, ...]    # nazwy maszyn, które mają ten obraz w napędzie


@dataclass(frozen=True)
class CdDrive:
    target: str     # nazwa napędu w maszynie, np. "sdb"
    bus: str        # "sata", "scsi"...
    path: str       # włożony obraz; pusty: napęd bez płyty


def _cd_sources(xml: str) -> list[CdDrive]:
    result = []
    for disk in ET.fromstring(xml).findall("./devices/disk[@device='cdrom']"):
        target, source = disk.find("target"), disk.find("source")
        result.append(CdDrive(target.get("dev", "") if target is not None else "",
                              target.get("bus", "") if target is not None else "",
                              (source.get("file") or "") if source is not None else ""))
    return result


def _usage(conn: LibvirtConnection) -> dict[str, list[str]]:
    """Ścieżka obrazu -> maszyny, które mają go w napędzie (zapisana konfiguracja i stan bieżący)."""
    libvirt = connection._load_libvirt()
    inactive = getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2)
    used: dict[str, set[str]] = {}
    for dom in call("Lista maszyn", lambda: conn.raw.listAllDomains(0)):
        try:
            xmls = [dom.XMLDesc(inactive)] + ([dom.XMLDesc(0)] if dom.isActive() else [])
        except libvirt.libvirtError:
            continue
        for xml in xmls:
            for drive in _cd_sources(xml):
                if drive.path:
                    used.setdefault(drive.path, set()).add(dom.name())
    return {path: sorted(names) for path, names in used.items()}


def list_images(conn: LibvirtConnection, pool_name: str = storage.POOL_NAME) -> list[IsoImage]:
    """Obrazy w bibliotece (pusta lista, gdy magazynu nie ma albo nie działa)."""
    if storage.pool_info(conn, pool_name).status is not storage.PoolStatus.READY:
        return []
    pool = call("Magazyn obrazów", lambda: conn.raw.storagePoolLookupByName(pool_name))
    # Pliki mogły dojść albo zniknąć poza Kvimo (np. virsh, virt-manager).
    call("Odświeżenie magazynu", lambda: pool.refresh(0), quiet=True)
    used = _usage(conn)
    images = []
    for vol in call("Lista plików w magazynie", lambda: pool.listAllVolumes(0)):
        name = vol.name()
        if not name.lower().endswith(ISO_EXT):
            continue
        path = vol.path()
        images.append(IsoImage(name, path, int(vol.info()[1]), tuple(used.get(path, ()))))
    return sorted(images, key=lambda i: i.name.casefold())


def add_image(conn: LibvirtConnection, source: str,
              progress: Callable[[int, int], None] | None = None,
              cancelled: Callable[[], bool] | None = None,
              pool_name: str = storage.POOL_NAME) -> str:
    """Wgrywa obraz do biblioteki i zwraca jego ścieżkę w magazynie.

    Ten sam plik (nazwa i rozmiar) dodany drugi raz nie jest kopiowany ponownie.
    """
    return storage.copy_iso_to_pool(conn, source, progress=progress, cancelled=cancelled,
                                    pool_name=pool_name)


class ImageInUse(Exception):
    """Obrazu używa co najmniej jedna maszyna (`machines`)."""

    def __init__(self, machines: list[str]) -> None:
        super().__init__(", ".join(machines))
        self.machines = machines


def delete_image(conn: LibvirtConnection, path: str) -> None:
    """Usuwa obraz z biblioteki. Odmawia, gdy jest w napędzie którejś maszyny."""
    users = _usage(conn).get(path, [])
    if users:
        raise ImageInUse(users)
    storage.delete_disk(conn, path)


# --- napędy CD/DVD maszyny ----------------------------------------------------------

def list_drives(conn: LibvirtConnection, uuid: str) -> list[CdDrive]:
    """Napędy z zapisanej konfiguracji, z płytą włożoną teraz (gdy maszyna działa)."""
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    config = _cd_sources(call("Konfiguracja maszyny",
                              lambda: dom.XMLDesc(getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2))))
    if not call("Stan maszyny", dom.isActive):
        return config
    live = {d.target: d for d in _cd_sources(call("XML maszyny", lambda: dom.XMLDesc(0)))}
    return [live.get(d.target, d) for d in config]


def cdrom_xml(target: str, bus: str, path: str) -> str:
    source = f"<source file='{escape(path, {chr(39): '&apos;'})}'/>" if path else ""
    return (f"<disk type='file' device='cdrom'><driver name='qemu' type='raw'/>{source}"
            f"<target dev='{escape(target)}' bus='{escape(bus)}'/><readonly/></disk>")


def _flags(dom: object, libvirt: object) -> int:
    running = domain_state(dom) in (MachineState.RUNNING, MachineState.PAUSED)
    flags = libvirt.VIR_DOMAIN_AFFECT_CONFIG
    return flags | libvirt.VIR_DOMAIN_AFFECT_LIVE if running else flags


def change_media(conn: LibvirtConnection, uuid: str, target: str, path: str) -> None:
    """Wkłada obraz `path` do napędu `target` (pusty `path`: wysuwa płytę).

    Działa także na włączonej maszynie, jak zmiana płyty w prawdziwym napędzie.
    """
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    drive = next((d for d in list_drives(conn, uuid) if d.target == target), None)
    if drive is None:
        raise MachineError(MachineProblem.NOT_FOUND, f"Brak napędu {target}")
    xml = cdrom_xml(target, drive.bus, path)
    flags = _flags(dom, libvirt)
    if flags & libvirt.VIR_DOMAIN_AFFECT_LIVE:
        # FORCE: system w maszynie mógł zablokować tacę napędu (np. instalator).
        flags |= getattr(libvirt, "VIR_DOMAIN_DEVICE_MODIFY_FORCE", 0)
    call(f"Zmiana płyty w {target}", lambda: dom.updateDeviceFlags(xml, flags))
    log.info("Napęd %s maszyny %s: %s", target, uuid, path or "pusty")


def _free_target(used: set[str]) -> str:
    for letter in "abcdefghijklmnopqrstuvwxyz":
        if f"sd{letter}" not in used:
            return f"sd{letter}"
    raise MachineError(MachineProblem.UNKNOWN, "Brak wolnej nazwy napędu")


def add_drive(conn: LibvirtConnection, uuid: str, path: str = "") -> bool:
    """Dodaje napęd CD/DVD (SATA), opcjonalnie od razu z płytą.

    Zwraca True: napęd pojawi się po ponownym uruchomieniu (SATA nie obsługuje
    podłączania na żywo, więc działającej maszynie zmieniamy tylko konfigurację).
    """
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    xml_all = call("Konfiguracja maszyny",
                   lambda: dom.XMLDesc(getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2)))
    used = {t.get("dev", "") for t in ET.fromstring(xml_all).findall("./devices/disk/target")}
    xml = cdrom_xml(_free_target(used), "sata", path)
    call("Dodanie napędu", lambda: dom.attachDeviceFlags(xml, libvirt.VIR_DOMAIN_AFFECT_CONFIG))
    return bool(call("Stan maszyny", dom.isActive))


def remove_drive(conn: LibvirtConnection, uuid: str, target: str) -> bool:
    """Usuwa napęd z konfiguracji. True: zniknie po ponownym uruchomieniu maszyny."""
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    drive = next((d for d in _cd_sources(call(
        "Konfiguracja maszyny",
        lambda: dom.XMLDesc(getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2)))) if d.target == target),
        None)
    if drive is None:
        raise MachineError(MachineProblem.NOT_FOUND, f"Brak napędu {target}")
    call("Usunięcie napędu",
         lambda: dom.detachDeviceFlags(cdrom_xml(target, drive.bus, drive.path),
                                       libvirt.VIR_DOMAIN_AFFECT_CONFIG))
    return bool(call("Stan maszyny", dom.isActive))
