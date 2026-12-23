"""Nowa maszyna: profile systemów, limity zasobów i składanie XML z szablonów.

CO:
- OsProfile: wymagania i propozycje dla Linuksa, Windows 10 i Windows 11.
- resource_limits(): strefy suwaków w kreatorze (bezpiecznie / host może
  zwolnić / zablokowane) liczone z faktycznego sprzętu.
- render_xml(): XML maszyny z szablonu w kvimo/templates.
- create_machine(): całość: kopia ISO (gdy trzeba), dysk, NVRAM, definicja.

DLACZEGO strefy tak (z makiety w docs/): do połowy zasobów hosta jest
bezpiecznie, do "wszystko minus rezerwa" host może zwolnić, reszta jest
zablokowana. Rezerwa: 2 rdzenie i 4 GB pamięci zawsze zostają dla hosta.
"""

from __future__ import annotations

import logging
import math
import os
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from importlib import resources
from string import Template
from xml.sax.saxutils import escape

from kvimo.core import storage
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import TPM_XML, MachineError, MachineProblem, call
from kvimo.hw.firmware import UefiFirmware, find_uefi

log = logging.getLogger(__name__)

GIB = 1024 ** 3
RAM_STEP_GIB = 4
DISK_SIZES_GIB = (20, 40, 80, 160, 320, 500)
HOST_RESERVE_CPUS = 2
HOST_RESERVE_RAM_GIB = 4
MAX_NAME = 50
# Gniazda PCIe w nowej maszynie. Szablon zajmuje ich ok. 7 (dysk, sieć, ekran,
# USB, kanały, balon, losowość); reszta zostaje na podłączanie na żywo.
PCIE_PORTS = 14


@dataclass(frozen=True)
class OsProfile:
    key: str
    template: str          # plik w kvimo/templates
    os_id: str             # identyfikator libosinfo (metadane, czytają je też inne programy)
    min_cpus: int
    min_ram_gib: int
    min_disk_gib: int
    default_cpus: int
    default_ram_gib: int
    default_disk_gib: int
    secure_boot: bool


PROFILES: dict[str, OsProfile] = {
    "linux": OsProfile("linux", "linux.xml", "http://libosinfo.org/linux/2022",
                       min_cpus=1, min_ram_gib=2, min_disk_gib=20,
                       default_cpus=2, default_ram_gib=4, default_disk_gib=40,
                       secure_boot=False),
    # Windows 11: wymagania Microsoftu to 2 rdzenie, 4 GB pamięci, 64 GB dysku.
    "windows11": OsProfile("windows11", "windows.xml", "http://microsoft.com/win/11",
                           min_cpus=2, min_ram_gib=4, min_disk_gib=64,
                           default_cpus=4, default_ram_gib=8, default_disk_gib=80,
                           secure_boot=True),
    "windows10": OsProfile("windows10", "windows.xml", "http://microsoft.com/win/10",
                           min_cpus=1, min_ram_gib=2, min_disk_gib=32,
                           default_cpus=2, default_ram_gib=4, default_disk_gib=80,
                           secure_boot=True),
}


def profile_for(os_id: str | None) -> OsProfile:
    """Profil (minimalne zasoby) dla systemu istniejącej maszyny."""
    if os_id and "microsoft.com/win/10" in os_id:
        return PROFILES["windows10"]
    if os_id and "microsoft.com/win" in os_id:
        return PROFILES["windows11"]
    return PROFILES["linux"]


# --- zasoby hosta i limity -------------------------------------------------

@dataclass(frozen=True)
class HostResources:
    cpus: int
    memory_mib: int
    free_disk_bytes: int


def host_resources(conn: LibvirtConnection, pool_name: str = storage.POOL_NAME) -> HostResources:
    """Procesory i pamięć hosta (z libvirt) oraz wolne miejsce na dyski maszyn."""
    # getInfo(): [model, pamięć MiB, procesory, MHz, węzły, gniazda, rdzenie, wątki]
    info = call("Dane komputera", conn.raw.getInfo)
    pool = storage.pool_info(conn, pool_name)
    if pool.status is storage.PoolStatus.READY:
        free = pool.free_bytes
    else:
        # Magazynu jeszcze nie ma: liczymy miejsce tam, gdzie powstanie.
        free = _free_space(pool.path or storage.POOL_PATH)
    return HostResources(cpus=int(info[2]), memory_mib=int(info[1]), free_disk_bytes=free)


def _free_space(path: str) -> int:
    p = path
    while p and not os.path.exists(p):
        p = os.path.dirname(p)
    try:
        return shutil.disk_usage(p or "/").free
    except OSError:
        return 0


class Zone(Enum):
    SAFE = auto()      # bezpiecznie
    WARN = auto()      # host może zwolnić
    BLOCKED = auto()   # zablokowane (zostaje dla hosta albo poniżej minimum systemu)


@dataclass(frozen=True)
class SliderLimits:
    values: tuple[int, ...]   # wartości na podziałce
    min_allowed: int          # najmniej (minimum systemu)
    max_allowed: int          # najwięcej (rezerwa hosta, wolne miejsce)
    safe_max: int             # do tej wartości strefa zielona
    default: int              # propozycja kreatora

    @property
    def possible(self) -> bool:
        """Czy jest choć jedna dozwolona wartość (np. za mało pamięci w komputerze)."""
        return any(self.min_allowed <= v <= self.max_allowed for v in self.values)

    def zone(self, value: int) -> Zone:
        if value < self.min_allowed or value > self.max_allowed:
            return Zone.BLOCKED
        return Zone.SAFE if value <= self.safe_max else Zone.WARN

    def clamp(self, value: int) -> int:
        """Najbliższa dozwolona wartość z podziałki (suwak nie wchodzi w strefę zablokowaną)."""
        allowed = [v for v in self.values if self.min_allowed <= v <= self.max_allowed]
        if not allowed:
            return self.values[0]
        return min(allowed, key=lambda v: (abs(v - value), -v))


@dataclass(frozen=True)
class ResourceLimits:
    cpu: SliderLimits
    ram: SliderLimits
    disk: SliderLimits


def _make(values: tuple[int, ...], lo: int, hi: int, safe: int, default: int) -> SliderLimits:
    limits = SliderLimits(values, lo, hi, safe, default)
    return SliderLimits(values, lo, hi, safe, limits.clamp(default))


def resource_limits(host: HostResources, profile: OsProfile,
                    extra_disk_bytes: int = 0) -> ResourceLimits:
    """Strefy i propozycje dla suwaków. `extra_disk_bytes`: miejsce na kopię ISO."""
    cpus = max(1, host.cpus)
    cpu = _make(tuple(range(1, cpus + 1)),
                lo=profile.min_cpus,
                hi=max(1, cpus - HOST_RESERVE_CPUS),
                safe=max(1, cpus // 2),
                default=profile.default_cpus)

    host_gib = host.memory_mib / 1024
    top = max(RAM_STEP_GIB, int(host_gib // RAM_STEP_GIB) * RAM_STEP_GIB)
    ram_values = tuple(range(RAM_STEP_GIB, top + 1, RAM_STEP_GIB))
    ram = _make(ram_values,
                lo=max(RAM_STEP_GIB, math.ceil(profile.min_ram_gib / RAM_STEP_GIB) * RAM_STEP_GIB),
                hi=int((host_gib - HOST_RESERVE_RAM_GIB) // RAM_STEP_GIB) * RAM_STEP_GIB,
                safe=int((host_gib / 2) // RAM_STEP_GIB) * RAM_STEP_GIB,
                default=profile.default_ram_gib)

    free_gib = max(0, host.free_disk_bytes - extra_disk_bytes) / GIB
    fitting = [s for s in DISK_SIZES_GIB if s <= free_gib]
    disk_max = fitting[-1] if fitting else 0
    disk_min = next((s for s in DISK_SIZES_GIB if s >= profile.min_disk_gib), DISK_SIZES_GIB[-1])
    disk = _make(DISK_SIZES_GIB, lo=disk_min, hi=disk_max, safe=disk_max,
                 default=profile.default_disk_gib)
    return ResourceLimits(cpu, ram, disk)


# --- nazwa -----------------------------------------------------------------

class NameProblem(Enum):
    EMPTY = auto()
    TOO_LONG = auto()
    BAD_CHARS = auto()
    TAKEN = auto()


def name_problem(name: str, existing: set[str]) -> NameProblem | None:
    """Czy nazwa nadaje się na nazwę maszyny. Porównanie bez wielkości liter."""
    name = name.strip()
    if not name:
        return NameProblem.EMPTY
    if len(name) > MAX_NAME:
        return NameProblem.TOO_LONG
    # libvirt odrzuca "/" w nazwie; znaki sterujące też nie mają sensu w nazwie.
    if "/" in name or any(ord(c) < 32 for c in name):
        return NameProblem.BAD_CHARS
    if name.casefold() in {e.casefold() for e in existing}:
        return NameProblem.TAKEN
    return None


def unique_name(base: str, existing: set[str]) -> str:
    """"Windows 11", a gdy zajęta: "Windows 11 (2)", "Windows 11 (3)"..."""
    taken = {e.casefold() for e in existing}
    if base.casefold() not in taken:
        return base
    n = 2
    while f"{base} ({n})".casefold() in taken:
        n += 1
    return f"{base} ({n})"


# Nazwy systemów rozpoznawane w nazwie pliku ISO: (wzorzec, nazwa, profil).
# Kolejność ma znaczenie: wygrywa pierwszy pasujący wzorzec, więc odmiany
# (np. "kubuntu") stoją przed ogólną nazwą ("ubuntu"), którą też zawierają.
_V = r"[-_]?v?(\d+(?:\.\d+)?)"   # numer wersji tuż po nazwie: "-13", "_9.3", "-24.04"
_ISO_PATTERNS: tuple[tuple[str, str, str], ...] = (
    (r"win(?:dows)?[-_ ]?11", "Windows 11", "windows11"),
    (r"win(?:dows)?[-_ ]?10", "Windows 10", "windows10"),
    (r"proxmox-ve" + _V, "Proxmox VE {0}", "linux"),
    (r"proxmox-backup-server" + _V, "Proxmox Backup Server {0}", "linux"),
    # Debian nazywa wydania samym numerem głównym ("Debian 13", nie "13.2").
    (r"debian[-_]?(\d+)", "Debian {0}", "linux"),
    (r"kubuntu" + _V, "Kubuntu {0}", "linux"),
    (r"xubuntu" + _V, "Xubuntu {0}", "linux"),
    (r"lubuntu" + _V, "Lubuntu {0}", "linux"),
    (r"ubuntu" + _V, "Ubuntu {0}", "linux"),
    (r"linuxmint" + _V, "Linux Mint {0}", "linux"),
    (r"pop-os" + _V, "Pop!_OS {0}", "linux"),
    (r"zorin-os" + _V, "Zorin OS {0}", "linux"),
    (r"elementaryos" + _V, "elementary OS {0}", "linux"),
    # Numer wydania między myślnikami ("-43-"), żeby nie złapać "64" z "x86_64".
    (r"fedora.*?-(\d{2})-", "Fedora {0}", "linux"),
    (r"centos-stream" + _V, "CentOS Stream {0}", "linux"),
    (r"rocky" + _V, "Rocky Linux {0}", "linux"),
    (r"almalinux" + _V, "AlmaLinux {0}", "linux"),
    (r"kali-linux" + _V, "Kali Linux {0}", "linux"),
    (r"nixos.*?-(\d{2}\.\d{2})", "NixOS {0}", "linux"),
    (r"archlinux", "Arch Linux", "linux"),
    (r"manjaro", "Manjaro", "linux"),
    (r"endeavouros", "EndeavourOS", "linux"),
    (r"opensuse", "openSUSE", "linux"),
)


def guess_from_iso(path: str) -> tuple[str, str] | None:
    """(proponowana nazwa, profil) z nazwy pliku ISO albo None, gdy nie rozpoznano."""
    filename = os.path.basename(path).lower()
    for pattern, name, profile in _ISO_PATTERNS:
        match = re.search(pattern, filename)
        if match:
            return name.format(*match.groups()), profile
    return None


# --- XML -------------------------------------------------------------------

@dataclass(frozen=True)
class MachineSpec:
    name: str
    profile: str          # klucz z PROFILES
    iso_path: str
    vcpus: int
    memory_gib: int
    disk_gib: int
    lock_memory: bool
    drivers_iso: str = ""  # płyta virtio-win (tylko Windows); pusta: bez płyty
    # Tylko dla Linuksa, do wyboru. Windows ma jedno i drugie zawsze (wymaga ich instalator).
    tpm: bool = False
    secure_boot: bool = False
    os_id: str = ""        # dokładniejszy system niż w profilu, np. rozpoznany po płycie


# Płyta ze sterownikami i narzędziami virtio dla Windows. Debian jej nie dostarcza;
# oficjalne źródło (projekt virtio-win, Fedora):
VIRTIO_WIN_URL = ("https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/"
                  "stable-virtio/virtio-win.iso")
_VIRTIO_WIN_DIRS = ("/usr/share/virtio-win", "~/Pobrane", "~/Downloads")


def find_virtio_win(conn: LibvirtConnection | None = None,
                    dirs: tuple[str, ...] = _VIRTIO_WIN_DIRS) -> str:
    """Najnowsza płyta virtio-win*.iso na dysku albo w magazynie maszyn ("" gdy brak)."""
    found: list[str] = []
    for d in dirs:
        folder = os.path.expanduser(d)
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        found += [os.path.join(folder, n) for n in names
                  if n.lower().startswith("virtio-win") and n.lower().endswith(".iso")]
    if conn is not None and not found:
        try:
            pool = conn.raw.storagePoolLookupByName(storage.POOL_NAME)
            found += [v.path() for v in pool.listAllVolumes(0)
                      if v.name().lower().startswith("virtio-win") and v.name().lower().endswith(".iso")]
        except Exception:  # noqa: BLE001 - brak magazynu to nie błąd
            pass
    # Nazwy z numerem wersji (virtio-win-0.1.271.iso): wyższy numer, nowsza płyta.
    return max(found, key=lambda p: [int(x) if x.isdigit() else x
                                     for x in re.split(r"(\d+)", os.path.basename(p))],
               default="")


def _attr(value: str) -> str:
    """Ucieczka do treści i atrybutów XML (szablony używają apostrofów)."""
    return escape(value, {"'": "&apos;", '"': "&quot;"})


def render_xml(spec: MachineSpec, *, disk: str, iso: str, nvram: str,
               firmware: UefiFirmware, network: str = "default", drivers_iso: str = "") -> str:
    """XML maszyny z szablonu systemu."""
    profile = PROFILES[spec.profile]
    text = resources.files("kvimo.templates").joinpath(profile.template).read_text("utf-8")
    if spec.lock_memory:
        # Cała pamięć od razu i bez oddawania hostowi (plan: "Zablokuj tę pamięć").
        memory_backing = "<memoryBacking><locked/><allocation mode='immediate'/></memoryBacking>"
        balloon = "<memballoon model='virtio'/>"
    else:
        # Wolna pamięć gościa wraca do hosta (free page reporting w balonie virtio).
        memory_backing = ""
        balloon = "<memballoon model='virtio' freePageReporting='on'/>"
    smm = "<smm state='on'/>" if (firmware.requires_smm or firmware.secure_boot) else ""
    drivers = ""
    if drivers_iso:
        drivers = ("<disk type='file' device='cdrom'><driver name='qemu' type='raw'/>"
                   f"<source file='{_attr(drivers_iso)}'/><target dev='sdc' bus='sata'/>"
                   "<readonly/></disk>")
    return Template(text).substitute(
        name=_attr(spec.name.strip()),
        os_id=_attr(spec.os_id or profile.os_id),
        memory_mib=spec.memory_gib * 1024,
        vcpus=spec.vcpus,
        memory_backing=memory_backing,
        balloon=balloon,
        smm=smm,
        secure="yes" if firmware.secure_boot else "no",
        loader=_attr(firmware.code),
        nvram=_attr(nvram),
        disk=_attr(disk),
        iso=_attr(iso),
        network=_attr(network),
        pcie_ports="\n    ".join(["<controller type='pci' model='pcie-root-port'/>"] * PCIE_PORTS),
        drivers_cdrom=drivers,
        tpm=TPM_XML if spec.tpm else "",
    )


# --- tworzenie -------------------------------------------------------------

class Stage(Enum):
    COPY_ISO = auto()
    COPY_DRIVERS = auto()
    DISK = auto()
    FIRMWARE = auto()
    DEFINE = auto()


ProgressFn = Callable[[Stage, int, int], None]


def iso_needs_copy(iso_path: str) -> bool:
    """Czy plik ISO trzeba skopiować do magazynu, bo usługa maszyn go nie przeczyta."""
    return not storage.service_can_read(iso_path)


def create_machine(conn: LibvirtConnection, spec: MachineSpec,
                   progress: ProgressFn | None = None,
                   cancelled: Callable[[], bool] | None = None,
                   pool_name: str = storage.POOL_NAME,
                   network: str = "default") -> str:
    """Tworzy maszynę i zwraca jej UUID. Przy błędzie usuwa to, co zdążyło powstać.

    Magazyn i sieć muszą już działać (ui przygotowuje je po zgodzie użytkownika).
    """
    def report(stage: Stage, done: int = 0, total: int = 0) -> None:
        if progress is not None:
            progress(stage, done, total)

    profile = PROFILES[spec.profile]
    firmware = find_uefi(profile.secure_boot or spec.secure_boot)
    if firmware is None:
        raise MachineError(MachineProblem.NOT_SUPPORTED,
                           "Brak firmware UEFI (OVMF). Zainstaluj pakiet ovmf.")

    iso = spec.iso_path
    # Obraz z biblioteki (magazyn libvirt) nie wymaga kopiowania; kopia tylko
    # dla pliku spoza magazynu, którego usługa maszyn nie przeczyta.
    if not storage.is_managed(conn, iso) and iso_needs_copy(iso):
        report(Stage.COPY_ISO, 0, os.path.getsize(iso))
        iso = storage.copy_iso_to_pool(
            conn, iso, progress=lambda d, t: report(Stage.COPY_ISO, d, t),
            cancelled=cancelled, pool_name=pool_name)

    drivers = spec.drivers_iso if PROFILES[spec.profile].template == "windows.xml" else ""
    if drivers and not storage.is_managed(conn, drivers) and iso_needs_copy(drivers):
        report(Stage.COPY_DRIVERS, 0, os.path.getsize(drivers))
        drivers = storage.copy_iso_to_pool(
            conn, drivers, progress=lambda d, t: report(Stage.COPY_DRIVERS, d, t),
            cancelled=cancelled, pool_name=pool_name)

    created: list[str] = []
    try:
        report(Stage.DISK)
        disk = storage.create_disk(conn, spec.name, spec.disk_gib, pool_name=pool_name)
        created.append(disk)
        report(Stage.FIRMWARE)
        nvram = storage.create_nvram(conn, spec.name, firmware.vars_template, pool_name=pool_name)
        created.append(nvram)
        report(Stage.DEFINE)
        xml = render_xml(spec, disk=disk, iso=iso, nvram=nvram, firmware=firmware,
                         network=network, drivers_iso=drivers)
        dom = call("Zapis nowej maszyny", lambda: conn.raw.defineXML(xml))
        uuid = dom.UUIDString()
    except BaseException:
        for path in created:
            try:
                storage.delete_disk(conn, path)
            except Exception:  # noqa: BLE001
                log.warning("Nie udało się posprzątać %s", path, exc_info=True)
        raise
    log.info("Utworzono maszynę %s (%s)", spec.name, uuid)
    return uuid
