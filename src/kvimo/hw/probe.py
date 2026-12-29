"""Odczyt informacji o komputerze, których libvirt nie zgłasza.

CO:
- lista urządzeń, które zna zainstalowany QEMU (`qemu-system-x86_64 -device help`),
- sprzęt do ekranu "Co potrafi mój komputer" (etap 4): procesor i wirtualizacja,
  /dev/kvm, IOMMU, karty graficzne z grupami IOMMU i SR-IOV.

DLACZEGO: libvirt w opisie możliwości (domcapabilities) podaje model karty
"virtio", ale nie mówi, czy QEMU ma moduł OpenGL. W Debianie to osobny pakiet
(qemu-system-modules-opengl). Bez niego urządzenie virtio-vga-gl nie istnieje
i maszyna z akceleracją 3D nie wystartuje, więc sprawdzamy to przed włączeniem.
"""

from __future__ import annotations

import functools
import logging
import os
import re
import struct
import subprocess
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

log = logging.getLogger(__name__)

# Urządzenie z akceleracją OpenGL (VirGL), którego libvirt używa dla
# <model type='virtio'><acceleration accel3d='yes'/> jako głównej karty.
VIRTIO_GL_DEVICE = "virtio-vga-gl"


@functools.lru_cache(maxsize=4)
def qemu_devices(binary: str) -> frozenset[str]:
    """Nazwy urządzeń znanych QEMU. Pusty zbiór, gdy QEMU nie da się uruchomić.

    Wynik w pamięci podręcznej: zestaw urządzeń zmienia się tylko po
    instalacji pakietów, a QEMU uruchamia się ok. 0,1 s.
    """
    try:
        out = subprocess.run([binary, "-device", "help"], capture_output=True, text=True,
                             timeout=15, check=False).stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("Nie udało się zapytać QEMU %s o urządzenia: %s", binary, exc)
        return frozenset()
    return frozenset(re.findall(r'^name "([^"]+)"', out, re.MULTILINE))


# --- sprzęt hosta: procesor, KVM, IOMMU, karty graficzne (etap 4) ----------------
#
# Wszystko czytane z /sys i /proc, bez uprawnień administratora. Funkcje biorą
# katalog główny `root`, żeby testy mogły podać sztuczne drzewo plików.

ROOT = Path("/")
PCI_CLASS_DISPLAY = 0x03      # pierwszy bajt klasy PCI: karty graficzne (VGA, 3D, inne)
PCI_CLASS_BRIDGE_PCI = 0x0604  # dwa pierwsze bajty klasy: mostek PCI/PCIe (np. port karty)
# Sterowniki mostka, przy których jądro i tak pozwala oddać resztę grupy (vfio).
BRIDGE_DRIVERS_OK = ("", "pcieport", "pci-stub")


@dataclass(frozen=True)
class CpuInfo:
    vendor: str          # "amd", "intel" albo pusty, gdy nieznany
    model: str           # np. "AMD Ryzen 7 8700G w/ Radeon 780M Graphics"
    virt_flag: bool      # procesor zgłasza wirtualizację (svm u AMD, vmx u Intela)


@dataclass(frozen=True)
class IommuInfo:
    enabled: bool        # jądro używa IOMMU (są jednostki i grupy)
    groups: int          # liczba grup IOMMU
    cmdline: str         # parametry startu jądra (do podpowiedzi, czego brakuje)


@dataclass(frozen=True)
class PciFunction:
    address: str         # np. "0000:0c:00.1"
    pci_class: int       # np. 0x040300 (dźwięk HDMI)
    driver: str          # sterownik w jądrze; pusty, gdy żaden

    @property
    def harmless_bridge(self) -> bool:
        """Mostek PCI, który nie przeszkadza w oddaniu reszty grupy maszynie.

        DLACZEGO: karta w laptopie albo w gnieździe procesora często siedzi w grupie
        IOMMU razem ze swoim portem PCIe. Jądro (vfio_pci_core.c, 6.12) uznaje taką
        grupę za dobrą, gdy mostek ma sterownik pcieport, pci-stub albo żadnego;
        mostka się maszynie nie oddaje (vfio-pci mostków nie obsługuje).
        """
        return self.pci_class >> 8 == PCI_CLASS_BRIDGE_PCI and self.driver in BRIDGE_DRIVERS_OK


@dataclass(frozen=True)
class GpuDevice:
    address: str             # np. "0000:0c:00.0"
    vendor_id: int           # np. 0x1002 (AMD), 0x8086 (Intel), 0x10de (NVIDIA)
    device_id: int
    driver: str              # np. "amdgpu", "i915", "nvidia", "vfio-pci"
    boot_vga: bool           # karta, na której firmware pokazał obraz przy starcie
    displays: bool           # ma podłączony monitor (złącze w stanie "connected")
    iommu_group: int | None  # None: IOMMU wyłączone
    group_members: tuple[PciFunction, ...]   # inne urządzenia w tej samej grupie
    sriov_total: int         # ile kart wirtualnych (SR-IOV) może utworzyć; 0: wcale

    @property
    def slot(self) -> str:
        """Adres bez numeru funkcji, np. "0000:0c:00"."""
        return self.address.rsplit(".", 1)[0]

    @property
    def blocking_members(self) -> tuple[PciFunction, ...]:
        """Urządzenia z grupy IOMMU, które trzeba by zabrać hostowi razem z kartą.

        Nie liczą się funkcje tej samej karty (np. dźwięk HDMI) ani jej mostek PCIe.
        """
        return tuple(m for m in self.group_members
                     if m.address.rsplit(".", 1)[0] != self.slot and not m.harmless_bridge)

    @property
    def isolated(self) -> bool:
        """Czy w grupie IOMMU jest tylko ta karta (z jej funkcjami i mostkiem PCIe).

        DLACZEGO to ważne: maszynie oddaje się całą grupę naraz. Jeśli w grupie jest
        np. kontroler USB albo dysku hosta, trzeba by go zabrać hostowi razem z kartą.
        """
        return self.iommu_group is not None and not self.blocking_members


def _read(path: Path, default: str = "") -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return default


def _hex(text: str) -> int:
    try:
        return int(text, 16)
    except ValueError:
        return 0


def cpu_info(root: Path = ROOT) -> CpuInfo:
    """Producent, model i flaga wirtualizacji z /proc/cpuinfo."""
    text = _read(root / "proc/cpuinfo")
    vendor_id = re.search(r"^vendor_id\s*:\s*(\S+)", text, re.MULTILINE)
    model = re.search(r"^model name\s*:\s*(.+)$", text, re.MULTILINE)
    flags = re.search(r"^flags\s*:\s*(.+)$", text, re.MULTILINE)
    vendor = {"AuthenticAMD": "amd", "GenuineIntel": "intel"}.get(
        vendor_id.group(1) if vendor_id else "", "")
    flag_set = set(flags.group(1).split()) if flags else set()
    return CpuInfo(vendor, model.group(1).strip() if model else "",
                   bool(flag_set & {"svm", "vmx"}))


class KvmState(Enum):
    OK = auto()
    MISSING = auto()   # nie ma /dev/kvm: moduł niezaładowany albo wirtualizacja wyłączona
    DENIED = auto()    # jest, ale maszyny nie mogą go otworzyć


@dataclass(frozen=True)
class Account:
    """Konto, na którym libvirt uruchamia maszyny (numery, bo nazwy zależą od dystrybucji)."""

    uid: int
    gids: frozenset[int]


# Lista ACL w atrybucie pliku: nagłówek, potem wpisy (rodzaj, prawa, numer konta albo grupy).
_ACL_USER, _ACL_GROUP_OBJ, _ACL_GROUP, _ACL_MASK = 0x02, 0x04, 0x08, 0x10
_READ_WRITE = 6


def _acl(path: Path) -> list[tuple[int, int, int]]:
    try:
        data = os.getxattr(path, "system.posix_acl_access")
    except OSError:
        return []   # brak dodatkowych praw
    return list(struct.iter_unpack("<HHI", data[4:])) if len(data) % 8 == 4 else []


def account_can_use(mode: int, owner: int, group: int, acl: list[tuple[int, int, int]],
                    account: Account) -> bool:
    """Czy konto może czytać i pisać. Ta sama kolejność sprawdzania co w jądrze (acl(5))."""
    def allows(bits: int) -> bool:
        return bits & _READ_WRITE == _READ_WRITE

    if account.uid == 0:
        return True
    if account.uid == owner:
        return allows(mode >> 6)
    # Przy ACL prawa grupy w trybie pliku to maska, a prawdziwe są we wpisie GROUP_OBJ.
    mask = next((perm for tag, perm, _id in acl if tag == _ACL_MASK), 7)
    own_group = next((perm for tag, perm, _id in acl if tag == _ACL_GROUP_OBJ), mode >> 3)
    for tag, perm, ident in acl:
        if tag == _ACL_USER and ident == account.uid:
            return allows(perm & mask)
    groups = [own_group] if group in account.gids else []
    groups += [perm for tag, perm, ident in acl if tag == _ACL_GROUP and ident in account.gids]
    if groups:
        return any(allows(perm & mask) for perm in groups)
    return allows(mode)


def kvm_state(root: Path = ROOT, account: Account | None = None) -> KvmState:
    """Czy maszyny mogą używać /dev/kvm.

    DLACZEGO konto maszyn, a nie zalogowany użytkownik: użytkownik dostaje dostęp osobno
    (ACL od systemd), więc u niego wszystko działa także wtedy, gdy plik ma złą grupę
    i żadna maszyna nie wystartuje. Bez `account` (nieznane) sprawdzamy użytkownika.
    """
    dev = root / "dev/kvm"
    try:
        info = dev.stat()
    except OSError:
        return KvmState.MISSING
    if account is None:
        allowed = os.access(dev, os.R_OK | os.W_OK)
    else:
        allowed = account_can_use(info.st_mode, info.st_uid, info.st_gid, _acl(dev), account)
    return KvmState.OK if allowed else KvmState.DENIED


def iommu_info(root: Path = ROOT) -> IommuInfo:
    """Stan IOMMU: jednostki w /sys/class/iommu i grupy w /sys/kernel/iommu_groups."""
    def count(path: Path) -> int:
        try:
            return sum(1 for _ in path.iterdir())
        except OSError:
            return 0

    groups = count(root / "sys/kernel/iommu_groups")
    return IommuInfo(count(root / "sys/class/iommu") > 0 and groups > 0, groups,
                     _read(root / "proc/cmdline"))


def _driver(dev: Path) -> str:
    link = dev / "driver"
    return os.path.basename(os.readlink(link)) if link.is_symlink() else ""


def _displays(dev: Path) -> bool:
    """Czy któreś złącze karty (HDMI, DP...) ma podłączony monitor."""
    for status in dev.glob("drm/card*/card*-*/status"):
        if _read(status) == "connected":
            return True
    return False


def list_gpu_devices(root: Path = ROOT) -> list[GpuDevice]:
    """Karty graficzne PCI hosta z grupami IOMMU, w kolejności adresów."""
    base = root / "sys/bus/pci/devices"
    try:
        devices = sorted(base.iterdir())
    except OSError:
        return []
    gpus = []
    for dev in devices:
        pci_class = _hex(_read(dev / "class"))
        if pci_class >> 16 != PCI_CLASS_DISPLAY:
            continue
        group: int | None = None
        members: list[PciFunction] = []
        group_link = dev / "iommu_group"
        if group_link.is_symlink():
            group_dir = dev / os.readlink(group_link)
            group = int(group_dir.name) if group_dir.name.isdigit() else None
            for member in sorted((group_dir / "devices").glob("*")):
                if member.name != dev.name:
                    target = base / member.name
                    members.append(PciFunction(member.name, _hex(_read(target / "class")),
                                               _driver(target)))
        gpus.append(GpuDevice(
            address=dev.name,
            vendor_id=_hex(_read(dev / "vendor")),
            device_id=_hex(_read(dev / "device")),
            driver=_driver(dev),
            boot_vga=_read(dev / "boot_vga") == "1",
            displays=_displays(dev),
            iommu_group=group,
            group_members=tuple(members),
            sriov_total=int(_read(dev / "sriov_totalvfs", "0") or 0),
        ))
    return gpus
