"""Przygotowanie karty do oddania maszynie (etap 4B): stan i treść plików systemu.

CO:
- card_state(): czy karta jest już przy sterowniku vfio-pci, czeka na restart, czy
  wymaga przygotowania; jakie funkcje ma jej gniazdo PCI (np. dźwięk HDMI).
- config_text() i initramfs_modules_text(): treść plików, które zapisze pomocnik
  administratora (packaging/linux/kvimo-host-helper). Ten moduł niczego nie zapisuje.

DLACZEGO vfio-pci od startu systemu, a nie odpinanie w locie (sprawdzone 29.12.2026 na
laptopie z GTX 1650 i sterownikiem nvidia): libvirt przy `managed='yes'` zawisł na
odpinaniu karty, bo nvidia_drm trzyma ją w jądrze. Gdy vfio-pci przejmie kartę przy
starcie, własny sterownik karty w ogóle jej nie dotyka.

DLACZEGO disable_idle_d3=1: vfio-pci usypia bezczynną kartę. Karta laptopa (Optimus)
zasnęła w D3cold, nie dała się obudzić, a libvirt czytał z niej same 0xFF i zgłaszał
„Unknown PCI header type '127'”. Parametr opisany w jądrze (drivers/vfio/pci/vfio_pci.c,
v6.12): "Disable using the PCI D3 low power state for idle, unused devices".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

from kvimo.hw.probe import ROOT, GpuDevice, _driver, _hex, _read

CONFIG_NAME = "kvimo-vfio.conf"
CONFIG_PATH = Path("etc/modprobe.d") / CONFIG_NAME
INITRAMFS_MODULES = Path("etc/initramfs-tools/modules")
VFIO_DRIVER = "vfio-pci"
VFIO_MODULE = "vfio_pci"      # nazwa w initramfs-tools/modules (moduł, nie sterownik)

VENDOR_AMD, VENDOR_INTEL, VENDOR_NVIDIA = 0x1002, 0x8086, 0x10DE
PCI_CLASS_AUDIO = 0x04
# Sterowniki, które mogłyby zająć kartę przed vfio-pci. softdep "pre:" każe modprobe
# załadować vfio-pci najpierw; nie zmienia niczego dla innych kart tego samego sterownika.
_HOST_DRIVERS = {
    VENDOR_NVIDIA: ("nvidia", "nouveau"),
    VENDOR_AMD: ("amdgpu", "radeon"),
    VENDOR_INTEL: ("i915", "xe"),
}
_AUDIO_DRIVER = "snd_hda_intel"


class CardState(Enum):
    NOT_PREPARED = auto()     # karta przy własnym sterowniku, bez naszego pliku
    NEEDS_RESTART = auto()    # plik zapisany, ale vfio-pci przejmie kartę dopiero po restarcie
    READY = auto()            # karta przy vfio-pci: można ją oddać maszynie
    CONFLICT = auto()         # ten sam identyfikator ma inne urządzenie komputera


@dataclass(frozen=True)
class SlotFunction:
    address: str        # np. "0000:01:00.0"
    vendor_id: int
    device_id: int
    pci_class: int
    driver: str

    @property
    def pci_id(self) -> str:
        """Identyfikator w zapisie modprobe, np. "10de:1f99"."""
        return f"{self.vendor_id:04x}:{self.device_id:04x}"


@dataclass(frozen=True)
class PassthroughCard:
    gpu: GpuDevice
    functions: tuple[SlotFunction, ...]   # wszystkie funkcje gniazda, karta pierwsza
    state: CardState
    conflicts: tuple[str, ...] = ()       # adresy innych urządzeń z tym samym identyfikatorem

    @property
    def ids(self) -> tuple[str, ...]:
        """Identyfikatory dla vfio-pci (bez powtórzeń, w kolejności funkcji)."""
        return tuple(dict.fromkeys(f.pci_id for f in self.functions))

    @property
    def addresses(self) -> tuple[str, ...]:
        return tuple(f.address for f in self.functions)


def _function(dev: Path) -> SlotFunction:
    return SlotFunction(dev.name, _hex(_read(dev / "vendor")), _hex(_read(dev / "device")),
                        _hex(_read(dev / "class")), _driver(dev))


def slot_functions(gpu: GpuDevice, root: Path = ROOT) -> list[SlotFunction]:
    """Funkcje gniazda PCI karty (np. 01:00.0 karta, 01:00.1 dźwięk HDMI).

    DLACZEGO całe gniazdo: dźwięk HDMI tej samej karty siedzi w jej grupie IOMMU i musi
    trafić do maszyny razem z nią.
    """
    base = root / "sys/bus/pci/devices"
    try:
        devices = sorted(d for d in base.iterdir() if d.name.rsplit(".", 1)[0] == gpu.slot)
    except OSError:
        return []
    funcs = [_function(d) for d in devices]
    funcs.sort(key=lambda f: f.address != gpu.address)     # karta pierwsza
    return funcs


def id_conflicts(functions: list[SlotFunction], root: Path = ROOT) -> list[str]:
    """Urządzenia spoza gniazda karty z tym samym identyfikatorem.

    DLACZEGO: `options vfio-pci ids=` zabiera wszystkie urządzenia o danym identyfikatorze.
    Gdyby komputer miał drugą taką samą kartę (np. dwie jednakowe karty AMD), straciłby obie.
    """
    wanted = {f.pci_id for f in functions}
    own = {f.address for f in functions}
    base = root / "sys/bus/pci/devices"
    try:
        devices = sorted(base.iterdir())
    except OSError:
        return []
    return [d.name for d in devices
            if d.name not in own and _function(d).pci_id in wanted]


def configured_ids(root: Path = ROOT) -> set[str]:
    """Identyfikatory z naszego pliku w /etc/modprobe.d (pusty zbiór, gdy go nie ma)."""
    text = _read(root / CONFIG_PATH)
    found: set[str] = set()
    for match in re.finditer(r"^\s*options\s+vfio[-_]pci\s+(.*)$", text, re.MULTILINE):
        ids = re.search(r"\bids=(\S+)", match.group(1))
        if ids:
            found.update(i.lower() for i in ids.group(1).split(","))
    return found


def card_state(gpu: GpuDevice, root: Path = ROOT) -> PassthroughCard:
    """Stan przygotowania karty do oddania maszynie."""
    functions = slot_functions(gpu, root) or [_function(root / "sys/bus/pci/devices" / gpu.address)]
    conflicts = id_conflicts(functions, root)
    card = PassthroughCard(gpu, tuple(functions), CardState.NOT_PREPARED, tuple(conflicts))
    if all(f.driver == VFIO_DRIVER for f in functions):
        state = CardState.READY
    elif conflicts:
        state = CardState.CONFLICT
    elif set(card.ids) <= configured_ids(root):
        state = CardState.NEEDS_RESTART
    else:
        state = CardState.NOT_PREPARED
    return PassthroughCard(gpu, tuple(functions), state, tuple(conflicts))


def host_drivers(card: PassthroughCard) -> list[str]:
    """Sterowniki, przed którymi ma się załadować vfio-pci (do linii softdep)."""
    drivers: list[str] = []
    for func in card.functions:
        if func.pci_class >> 16 == PCI_CLASS_AUDIO:
            candidates: tuple[str, ...] = (_AUDIO_DRIVER,)
        else:
            candidates = _HOST_DRIVERS.get(func.vendor_id, ())
        # Obecny sterownik też, np. nvidia-current zgłasza się w jądrze jako "nvidia".
        for name in (*candidates, func.driver):
            name = name.replace("-", "_")
            if name and name not in (VFIO_MODULE, "pcieport") and name not in drivers:
                drivers.append(name)
    return drivers


_PCI_ID = re.compile(r"^[0-9a-f]{4}:[0-9a-f]{4}$")
_MODULE_NAME = re.compile(r"^[a-z0-9_]{1,40}$")


def config_text_for(ids: list[str] | tuple[str, ...], drivers: list[str] | tuple[str, ...]) -> str:
    """Treść /etc/modprobe.d/kvimo-vfio.conf ze sprawdzonych danych.

    DLACZEGO sprawdzanie: ten sam kod układa plik w pomocniku administratora
    (kvimo-host-helper). Plik w modprobe.d może zawierać polecenie "install", które
    system wykona jako root, więc przyjmujemy tylko identyfikatory w postaci 10de:1f99
    i nazwy modułów z małych liter, cyfr i podkreśleń. ValueError przy czymkolwiek innym.
    """
    ids = [i.lower() for i in ids]
    if not ids or not all(_PCI_ID.match(i) for i in ids):
        raise ValueError(f"Złe identyfikatory PCI: {ids}")
    if not all(_MODULE_NAME.match(d) for d in drivers):
        raise ValueError(f"Złe nazwy sterowników: {list(drivers)}")
    lines = [
        "# Kvimo: karta przygotowana do oddania maszynie wirtualnej.",
        "# Usuwa się ją w Kvimo: Mój komputer -> Cofnij przygotowanie karty.",
        f"options vfio-pci ids={','.join(dict.fromkeys(ids))} disable_idle_d3=1",
    ]
    lines += [f"softdep {name} pre: vfio-pci" for name in dict.fromkeys(drivers)]
    return "\n".join(lines) + "\n"


def config_text(card: PassthroughCard) -> str:
    """Treść /etc/modprobe.d/kvimo-vfio.conf dla tej karty."""
    return config_text_for(card.ids, host_drivers(card))


INITRAMFS_MARK = "# Kvimo"


def _is_vfio_line(line: str) -> bool:
    return line.split("#", 1)[0].split()[:1] == [VFIO_MODULE]


def initramfs_line() -> str:
    """Linia dopisywana do initramfs-tools/modules (ze znacznikiem do cofania)."""
    return f"{VFIO_MODULE}  {INITRAMFS_MARK}\n"


def initramfs_modules_text(current: str) -> str:
    """Plik initramfs-tools/modules z linią vfio_pci; bez zmian, gdy już ją ma.

    DLACZEGO bez dopisywania w ciemno: ręczne `echo >>` uruchomione dwa razy dało dwie
    linie (29.12.2026). Sprawdzamy, czy moduł już jest, i wtedy nic nie zmieniamy.
    """
    if any(_is_vfio_line(line) for line in current.splitlines()):
        return current
    text = current if not current or current.endswith("\n") else current + "\n"
    return text + initramfs_line()


def initramfs_modules_without(current: str) -> str:
    """Plik initramfs-tools/modules bez linii vfio_pci dodanej przez Kvimo.

    Linie bez znacznika zostają: ktoś mógł mieć vfio_pci wcześniej, z innego powodu.
    """
    kept = [line for line in current.splitlines(keepends=True)
            if not (_is_vfio_line(line) and line.rstrip().endswith(INITRAMFS_MARK))]
    return "".join(kept)
