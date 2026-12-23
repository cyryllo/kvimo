"""Import: nowa maszyna z pliku dysku innego programu albo z katalogu po eksporcie z Kvimo.

CO:
- import_disk(): plik VDI, VMDK, VHD(X), qcow2 lub surowy + kilka ustawień z okna.
- read_bundle() i import_bundle(): katalog zapisany przez exporter.

DLACZEGO tak:
- Pliki źródłowe są tylko czytane, maszyna dostaje własną kopię w magazynie.
- Domyślnie urządzenia "zgodne" (dysk SATA, karta e1000e): system z innego programu może
  nie mieć w swoim obrazie startowym sterownika virtio i nie znalazłby własnego dysku.
- Opis maszyny z katalogu mógł przyjść od kogoś obcego. Zwykłe defineXML pozwoliłoby mu
  np. udostępnić maszynie katalog "/" komputera. Dlatego przepisujemy z niego tylko znane,
  nieszkodliwe części (_clean), a resztę pomijamy i wymieniamy użytkownikowi.
"""

from __future__ import annotations

import copy
import logging
import os
import re
import uuid as uuidlib
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from typing import Any

from kvimo.core import builder, connection, diskimage, storage
from kvimo.core.builder import PROFILES, MachineSpec
from kvimo.core.connection import LibvirtConnection
from kvimo.core.diskimage import DiskImage
from kvimo.core.exporter import MANIFEST
from kvimo.core.machines import (
    LIBOSINFO_NS, TPM_XML, MachineError, MachineProblem, call, register_namespaces,
)
from kvimo.hw.firmware import find_uefi

log = logging.getLogger(__name__)

_MAX_XML = 1024 * 1024


class Stage(Enum):
    CONVERT = auto()
    UPLOAD = auto()
    DEFINE = auto()


ProgressFn = Callable[[Stage, int, int], None]


@dataclass(frozen=True)
class ImportSpec:
    name: str
    profile: str           # klucz z builder.PROFILES
    vcpus: int
    memory_gib: int
    image: DiskImage
    uefi: bool
    compatible: bool = True   # SATA i e1000e zamiast virtio
    os_id: str = ""


class BundleError(Exception):
    """Katalog nie jest poprawnym eksportem z Kvimo."""


@dataclass(frozen=True)
class Bundle:
    folder: str
    root: ET.Element
    name: str
    os_id: str | None
    vcpus: int
    memory_mib: int
    disks: tuple[DiskImage, ...]
    nvram: DiskImage | None
    uefi: bool
    secure_boot: bool
    has_tpm: bool
    uuid: str
    networks: tuple[str, ...]  # sieci kart; "" gdy karta nie była w sieci libvirt
    skipped: tuple[str, ...]   # znaczniki urządzeń, których nie przeniesiemy


# --- wgrywanie dysku ----------------------------------------------------------------

def _put_disk(conn: LibvirtConnection, image: DiskImage, base: str, pool_name: str,
              report: ProgressFn, cancelled: Callable[[], bool] | None) -> str:
    """Dysk w magazynie jako qcow2. Czysty qcow2 idzie wprost, reszta przez plik pośredni."""
    pool = storage._active_pool(conn, pool_name)
    free = int(call("Wolne miejsce w magazynie", lambda: pool.info()[3]))
    if image.file_size >= free:
        raise MachineError(MachineProblem.NO_SPACE,
                           f"Potrzebne {image.file_size} B, wolne {free} B")
    source, temporary = image.path, ""
    try:
        if not image.ready:
            temporary = os.path.join(diskimage.work_folder(image.file_size),
                                     f"import-{uuidlib.uuid4().hex}.qcow2")
            report(Stage.CONVERT, 0, image.virtual_size)
            diskimage.convert(image, temporary, lambda d, t: report(Stage.CONVERT, d, t),
                              cancelled)
            source = temporary
        size = os.path.getsize(source)
        name = storage._free_volume_name(pool, base, ".qcow2")
        with open(source, "rb") as fh:
            vol = storage.upload_from(conn, pool, fh, size, name,
                                      lambda d, t: report(Stage.UPLOAD, d, t), cancelled,
                                      fmt="qcow2", capacity=image.virtual_size)
        call("Odświeżenie magazynu", lambda: pool.refresh(0), quiet=True)
        return call("Ścieżka dysku", vol.path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def _remove(conn: LibvirtConnection, paths: list[str]) -> None:
    for path in paths:
        try:
            storage.delete_disk(conn, path)
        except Exception:  # noqa: BLE001 (ważniejszy jest pierwszy błąd)
            log.warning("Nie udało się posprzątać %s", path, exc_info=True)


def _check_name(conn: LibvirtConnection, name: str) -> None:
    taken = {d.name().casefold() for d in call("Lista maszyn", conn.raw.listAllDomains)}
    if name.casefold() in taken:
        raise MachineError(MachineProblem.ALREADY_EXISTS, f"Maszyna {name!r} już jest")


# --- pojedynczy dysk ------------------------------------------------------------------

def disk_machine_xml(spec: ImportSpec, disk: str, nvram: str, firmware: Any,
                     network: str = "default") -> str:
    """XML maszyny z szablonu systemu, dopasowany do gotowego dysku."""
    machine = MachineSpec(spec.name, spec.profile, "", spec.vcpus, spec.memory_gib, 0, False,
                          os_id=spec.os_id)
    xml = builder.render_xml(machine, disk=disk, iso="", nvram=nvram, firmware=firmware,
                             network=network)
    register_namespaces(xml)
    root = ET.fromstring(xml)
    for cd in root.findall("./devices/disk[@device='cdrom']"):
        cd.remove(cd.find("source"))   # napęd zostaje pusty
    if not spec.uefi:
        os_el = root.find("os")
        for tag in ("loader", "nvram"):
            os_el.remove(os_el.find(tag))
        features = root.find("features")
        for smm in features.findall("smm"):
            features.remove(smm)
    if spec.compatible:
        for letter, disk_el in zip("abcdef", root.findall("./devices/disk")):
            target = disk_el.find("target")
            target.set("dev", f"sd{letter}")
            target.set("bus", "sata")
        for model in root.findall("./devices/interface/model"):
            model.set("type", "e1000e")
    return ET.tostring(root, encoding="unicode")


def import_disk(conn: LibvirtConnection, spec: ImportSpec, progress: ProgressFn | None = None,
                cancelled: Callable[[], bool] | None = None,
                pool_name: str = storage.POOL_NAME, network: str = "default") -> str:
    """Tworzy maszynę z pliku dysku i zwraca jej UUID. Przy błędzie usuwa to, co wgrała."""
    report = progress or (lambda _s, _d, _t: None)
    name = spec.name.strip()
    _check_name(conn, name)
    firmware = find_uefi(PROFILES[spec.profile].secure_boot and spec.uefi)
    if firmware is None:
        raise MachineError(MachineProblem.NOT_SUPPORTED, "Brak firmware UEFI (pakiet ovmf)")
    created: list[str] = []
    try:
        disk = _put_disk(conn, spec.image, storage.safe_file_base(name), pool_name, report,
                         cancelled)
        created.append(disk)
        report(Stage.DEFINE, 0, 0)
        nvram = ""
        if spec.uefi:
            nvram = storage.create_nvram(conn, name, firmware.vars_template, pool_name=pool_name)
            created.append(nvram)
        xml = disk_machine_xml(spec, disk, nvram, firmware, network)
        dom = call("Zapis nowej maszyny", lambda: conn.raw.defineXML(xml))
    except BaseException:
        _remove(conn, created)
        raise
    log.info("Zaimportowano %s jako %s", spec.image.path, dom.UUIDString())
    return dom.UUIDString()


# --- katalog po eksporcie ------------------------------------------------------------

# Części opisu przepisywane bez zmian: nie mogą wskazywać plików ani urządzeń komputera.
_KEEP = ("vcpu", "memory", "currentMemory", "features", "cpu", "clock", "on_poweroff",
         "on_reboot", "on_crash", "pm", "genid")
_KEEP_DEVICES = ("controller", "input", "sound", "video", "memballoon", "watchdog", "panic")
# Wewnątrz przepisywanych części te znaczniki mogą nieść ścieżkę albo urządzenie.
_DROP_INSIDE = ("source", "backend", "log", "rom", "alias", "seclabel", "acceleration", "driver")
# Zastępujemy je własnymi, więc nie ma o czym mówić użytkownikowi.
_REPLACED = ("emulator", "graphics", "rng", "tpm", "audio", "serial", "console", "channel",
             "interface", "disk")


def _member(folder: str, name: str) -> str:
    """Ścieżka pliku z katalogu. Tylko sama nazwa i zwykły plik, bez dowiązań."""
    path = os.path.join(folder, name)
    if not name or name != os.path.basename(name) or os.path.islink(path) \
            or not os.path.isfile(path):
        raise BundleError(f"Nieprawidłowy albo brakujący plik {name!r}")
    return path


def read_bundle(manifest: str) -> Bundle:
    """Czyta katalog po eksporcie. BundleError albo ImageError, gdy coś się nie zgadza."""
    folder = os.path.dirname(os.path.abspath(manifest))
    try:
        if os.path.getsize(manifest) > _MAX_XML:
            raise BundleError("Za duży plik opisu")
        with open(manifest, encoding="utf-8") as fh:
            root = ET.fromstring(fh.read())
        name = (root.findtext("name") or "").strip()
        vcpus = int(root.findtext("vcpu") or 0)
        unit = {"KiB": 1, "MiB": 1024, "GiB": 1024 ** 2}[
            root.find("memory").get("unit", "KiB")]
        memory_mib = int(root.findtext("memory")) * unit // 1024
    except (OSError, UnicodeDecodeError, ET.ParseError, ValueError, KeyError,
            AttributeError) as exc:
        raise BundleError(f"{manifest}: {exc!r}") from exc
    if root.tag != "domain" or not name or vcpus < 1 or memory_mib < 1:
        raise BundleError(f"{manifest}: to nie jest opis maszyny")
    devices = root.find("devices")
    if devices is None:
        raise BundleError(f"{manifest}: brak urządzeń")
    disks = []
    for disk in devices.findall("disk"):
        if disk.get("device", "disk") != "disk":
            continue
        source = disk.find("source")
        disks.append(diskimage.inspect(_member(folder, (source.get("file") or "")
                                               if source is not None else "")))
    if not disks:
        raise BundleError(f"{manifest}: brak dysków")
    os_el = root.find("os")
    loader = os_el.find("loader") if os_el is not None else None
    nvram = (os_el.findtext("nvram") or "").strip() if os_el is not None else ""
    uefi = loader is not None or (os_el is not None and os_el.get("firmware") == "efi")
    osinfo = root.find(f"./metadata/{{{LIBOSINFO_NS}}}libosinfo/{{{LIBOSINFO_NS}}}os")
    skipped = sorted({d.tag for d in devices} - set(_KEEP_DEVICES) - set(_REPLACED))
    return Bundle(
        folder=folder, root=root, name=name[:builder.MAX_NAME],
        os_id=osinfo.get("id") if osinfo is not None else None,
        vcpus=vcpus, memory_mib=memory_mib, disks=tuple(disks),
        nvram=_nvram_image(_member(folder, nvram)) if nvram else None,
        uefi=uefi, secure_boot=loader is not None and loader.get("secure") == "yes",
        has_tpm=devices.find("tpm") is not None,
        uuid=(root.findtext("uuid") or "").strip().lower(), skipped=tuple(skipped),
        networks=tuple(s.get("network", "") if (s := nic.find("source")) is not None else ""
                       for nic in devices.findall("interface")))


def _nvram_image(path: str) -> DiskImage | None:
    """Plik zmiennych UEFI. W starym formacie .fd zakładamy nowy zamiast go zamieniać."""
    if not path.endswith(".qcow2"):
        return None
    return diskimage.inspect(path)


def _copy(element: ET.Element) -> ET.Element:
    result = copy.deepcopy(element)
    for parent in list(result.iter()):
        for child in list(parent):
            if child.tag in _DROP_INSIDE:
                parent.remove(child)
    return result


def _host_macs(conn: LibvirtConnection) -> set[str]:
    libvirt = connection._load_libvirt()
    found: set[str] = set()
    for dom in call("Lista maszyn", conn.raw.listAllDomains):
        try:
            found |= {m.lower() for m in re.findall(r"<mac address='([^']+)'", dom.XMLDesc(0))}
        except libvirt.libvirtError:
            continue
    return found


def identity_free(conn: LibvirtConnection, uuid: str) -> bool:
    """Czy na tym komputerze nie ma jeszcze maszyny o tym identyfikatorze."""
    try:
        conn.raw.lookupByUUIDString(uuid)
        return False
    except connection._load_libvirt().libvirtError:
        return True


def _clean(bundle: Bundle, name: str, disks: list[str], nvram: str, loader: str,
           networks: set[str], taken_macs: set[str], keep_identity: bool) -> ET.Element:
    """Nowy opis maszyny złożony tylko ze znanych części starego."""
    old = bundle.root
    root = ET.Element("domain", {"type": "kvm"})
    ET.SubElement(root, "name").text = name
    if keep_identity:
        ET.SubElement(root, "uuid").text = str(uuidlib.UUID(bundle.uuid))
    if note := (old.findtext("description") or "").strip():
        ET.SubElement(root, "description").text = note
    if bundle.os_id:
        meta = ET.SubElement(ET.SubElement(root, "metadata"), f"{{{LIBOSINFO_NS}}}libosinfo")
        ET.SubElement(meta, f"{{{LIBOSINFO_NS}}}os", {"id": bundle.os_id})
    for tag in _KEEP:
        if (el := old.find(tag)) is not None and not (tag == "genid" and not keep_identity):
            root.append(_copy(el))
    vcpu = root.find("vcpu")
    vcpu.attrib.clear()

    machine = "q35"
    kind = old.find("./os/type")
    if kind is not None and re.fullmatch(r"(pc-q35|pc-i440fx)-[\w.]+|q35|pc", kind.get("machine", "")):
        machine = kind.get("machine")
    os_el = ET.SubElement(root, "os")
    ET.SubElement(os_el, "type", {"arch": "x86_64", "machine": machine}).text = "hvm"
    if bundle.uefi:
        ET.SubElement(os_el, "loader", {
            "readonly": "yes", "secure": "yes" if bundle.secure_boot else "no",
            "type": "pflash", "format": "raw"}).text = loader
        ET.SubElement(os_el, "nvram", {"format": "qcow2"}).text = nvram
    else:
        for boot in old.findall("./os/boot"):
            os_el.append(_copy(boot))

    devices = ET.SubElement(root, "devices")
    paths = iter(disks)
    for el in old.find("devices"):
        if el.tag == "disk" and el.get("device", "disk") in ("disk", "cdrom"):
            cdrom = el.get("device") == "cdrom"
            disk = ET.SubElement(devices, "disk", {"type": "file",
                                                   "device": "cdrom" if cdrom else "disk"})
            ET.SubElement(disk, "driver", {"name": "qemu", "type": "raw" if cdrom else "qcow2",
                                           **({} if cdrom else {"discard": "unmap"})})
            if not cdrom:
                ET.SubElement(disk, "source", {"file": next(paths)})
            else:
                ET.SubElement(disk, "readonly")
            for tag in ("target", "boot", "serial", "address"):
                if (child := el.find(tag)) is not None:
                    disk.append(_copy(child))
        elif el.tag == "interface":
            source = el.find("source")
            wanted = source.get("network", "") if source is not None else ""
            nic = ET.SubElement(devices, "interface", {"type": "network"})
            mac = el.find("mac")
            if keep_identity and mac is not None and mac.get("address", "").lower() not in taken_macs:
                nic.append(_copy(mac))
            ET.SubElement(nic, "source", {"network": wanted if wanted in networks else "default"})
            for tag in ("model", "boot", "address"):
                if (child := el.find(tag)) is not None:
                    nic.append(_copy(child))
        elif el.tag == "input" and el.get("type") in ("tablet", "mouse", "keyboard"):
            devices.append(_copy(el))
        elif el.tag in _KEEP_DEVICES and el.tag != "input":
            devices.append(_copy(el))
    for xml in (
            "<serial type='pty'><target port='0'/></serial>",
            "<console type='pty'><target type='serial' port='0'/></console>",
            "<channel type='spicevmc'><target type='virtio' name='com.redhat.spice.0'/></channel>",
            "<channel type='unix'><target type='virtio' name='org.qemu.guest_agent.0'/></channel>",
            "<graphics type='spice' autoport='yes'><listen type='address' address='127.0.0.1'/>"
            "<image compression='off'/></graphics>",
            "<audio id='1' type='spice'/>",
            "<rng model='virtio'><backend model='random'>/dev/urandom</backend></rng>",
            *([TPM_XML] if bundle.has_tpm else [])):
        devices.append(ET.fromstring(xml))
    return root


def _define(conn: LibvirtConnection, root: ET.Element) -> Any:
    """Zapisuje maszynę. Gdy ten QEMU nie zna jej wersji płyty głównej, bierze najnowszą."""
    try:
        return call("Zapis maszyny", lambda: conn.raw.defineXML(ET.tostring(root, encoding="unicode")))
    except MachineError as exc:
        kind = root.find("./os/type")
        plain = "pc" if "i440fx" in kind.get("machine", "") else "q35"
        if kind.get("machine") == plain or "machine type" not in exc.details:
            raise
        log.info("Płyta %s nieznana, używam %s", kind.get("machine"), plain)
        kind.set("machine", plain)
        return call("Zapis maszyny", lambda: conn.raw.defineXML(ET.tostring(root, encoding="unicode")))


def import_bundle(conn: LibvirtConnection, bundle: Bundle, name: str, keep_identity: bool,
                  progress: ProgressFn | None = None,
                  cancelled: Callable[[], bool] | None = None,
                  pool_name: str = storage.POOL_NAME) -> str:
    """Odtwarza maszynę z katalogu po eksporcie i zwraca jej UUID.

    `keep_identity`: ten sam UUID i adresy MAC. Potrzebne przy przeprowadzce (Windows
    pozostaje aktywowany, router daje ten sam adres), szkodliwe przy drugiej kopii.
    """
    report = progress or (lambda _s, _d, _t: None)
    name = name.strip()
    _check_name(conn, name)
    keep_identity = keep_identity and identity_free(conn, bundle.uuid)
    firmware = find_uefi(bundle.secure_boot)
    if firmware is None:
        raise MachineError(MachineProblem.NOT_SUPPORTED, "Brak firmware UEFI (pakiet ovmf)")
    base = storage.safe_file_base(name)
    total = sum(d.file_size for d in bundle.disks)
    pool = storage._active_pool(conn, pool_name)
    free = int(call("Wolne miejsce w magazynie", lambda: pool.info()[3]))
    if total >= free:
        raise MachineError(MachineProblem.NO_SPACE, f"Potrzebne {total} B, wolne {free} B")
    created: list[str] = []
    try:
        disks = []
        for image in bundle.disks:
            disks.append(_put_disk(conn, image, base, pool_name, report, cancelled))
            created.append(disks[-1])
        report(Stage.DEFINE, 0, 0)
        nvram = ""
        if bundle.uefi:
            # Zmienne UEFI pasują tylko do firmware tej samej wielkości (2 albo 4 MB).
            same = (bundle.nvram is not None and bundle.nvram.virtual_size
                    == os.path.getsize(firmware.vars_template))
            nvram = (_put_disk(conn, bundle.nvram, f"{base}_VARS", pool_name,
                               lambda _s, _d, _t: None, cancelled) if same else
                     storage.create_nvram(conn, name, firmware.vars_template,
                                          pool_name=pool_name))
            created.append(nvram)
        networks = {n.name() for n in call("Lista sieci", conn.raw.listAllNetworks)}
        root = _clean(bundle, name, disks, nvram, firmware.code, networks, _host_macs(conn),
                      keep_identity)
        dom = _define(conn, root)
    except BaseException:
        _remove(conn, created)
        raise
    log.info("Zaimportowano %s jako %s", bundle.folder, dom.UUIDString())
    return dom.UUIDString()


def is_manifest(path: str) -> bool:
    return os.path.basename(path) == MANIFEST
