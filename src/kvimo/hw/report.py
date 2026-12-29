"""Ocena komputera do ekranu "Co potrafi mój komputer" (etap 4).

CO: z odczytów hw/probe.py robi dwie listy:
- możliwości ("co możesz zrobić"): Linux z 3D, Windows z własną kartą, SR-IOV,
- sprawdzenia ze stanem: wirtualizacja, IOMMU, każda karta, OpenGL, SR-IOV.

DLACZEGO kody, a nie zdania: teksty idą przez tłumaczenia Qt, a hw nie zależy
od Qt. Okno (ui/hardware_dialog.py) zamienia kod i parametry na zdanie.
Tu jest cała logika decyzji, więc da się ją przetestować bez okna.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum, auto

from kvimo.hw.probe import CpuInfo, GpuDevice, IommuInfo, KvmState
from kvimo.hw.vfio import CardState, PassthroughCard

VENDOR_INTEL = 0x8086
PCI_CLASS_3D = 0x0302    # "3D controller": karta bez wyjść na monitor (np. w laptopach)


class Verdict(Enum):
    """Odpowiedź w części "Co możesz zrobić na tym komputerze"."""

    YES = auto()            # TAK
    NEEDS_CHANGE = auto()   # WYMAGA ZMIANY (w BIOS-ie albo w systemie)
    ADVANCED = auto()       # da się, ale z poważnym kosztem (np. host bez obrazu)
    NO = auto()             # NIE


class Status(Enum):
    """Stan jednego sprawdzenia."""

    OK = auto()             # W porządku
    TO_ENABLE = auto()      # Do włączenia
    UNAVAILABLE = auto()    # Niedostępne
    INFO = auto()           # tylko informacja


@dataclass(frozen=True)
class Item:
    key: str                # co to jest, np. "virt", "iommu", "gpu", "passthrough"
    state: Verdict | Status
    reason: str = ""        # dlaczego taki stan, np. "bios", "single", "group"
    params: dict[str, str] = field(default_factory=dict)   # np. {"gpu": "0000:0c:00.0"}


@dataclass(frozen=True)
class Report:
    capabilities: tuple[Item, ...]
    checks: tuple[Item, ...]
    # Karta, którą można oddać maszynie (adres PCI); pusty, gdy żadna.
    passthrough_gpu: str = ""


def gpu_role(gpu: GpuDevice, gpus: Sequence[GpuDevice] = ()) -> str:
    """Rola karty: "host" (pokazuje pulpit), "free" (wolna, w osobnej grupie),
    "shared" (wolna, ale dzieli grupę IOMMU), "unknown" (bez IOMMU nie wiadomo),
    "monitor" (dodatkowa karta w osobnej grupie, której oddanie blokuje tylko monitor).

    `gpus`: wszystkie karty komputera; bez nich roli "monitor" nie da się rozpoznać.
    DLACZEGO monitor blokuje: z /sys nie widać, czy pulpit używa tego wyjścia. Po oddaniu
    karty ekran by zgasł, więc użytkownik najpierw sam przepina kabel do drugiej karty.
    """
    if gpu.displays and not gpu.boot_vga and gpu.isolated and any(
            g.boot_vga for g in gpus if g.address != gpu.address):
        return "monitor"
    if gpu.displays or gpu.boot_vga:
        return "host"
    if gpu.iommu_group is None:
        return "unknown"
    return "free" if gpu.isolated else "shared"


def build_report(cpu: CpuInfo, kvm: KvmState, iommu: IommuInfo, gpus: list[GpuDevice],
                 opengl_problem: str | None) -> Report:
    """Ocena komputera.

    `opengl_problem`: None, gdy OpenGL dla Linuksa działa; inaczej kod przyczyny
    z core/gpu ("no_gpu", "no_qemu_gl", "unknown").
    """
    virt_ok = cpu.virt_flag and kvm is KvmState.OK
    checks: list[Item] = []
    caps: list[Item] = []

    # --- sprawdzenia -----------------------------------------------------------
    if virt_ok:
        checks.append(Item("virt", Status.OK))
    else:
        # Skoro /dev/kvm istnieje, procesor i BIOS są w porządku: zawodzą tylko prawa.
        reason = ("denied" if kvm is KvmState.DENIED else "kvm" if cpu.virt_flag else "bios")
        checks.append(Item("virt", Status.TO_ENABLE, reason))

    if iommu.enabled:
        checks.append(Item("iommu", Status.OK, params={"groups": str(iommu.groups)}))
    else:
        # AMD: IOMMU działa samo, gdy jest włączone w BIOS-ie. Intel: dodatkowo
        # bywa potrzebny parametr jądra intel_iommu=on (zależy od jądra dystrybucji).
        reason = "intel" if cpu.vendor == "intel" else "bios"
        checks.append(Item("iommu", Status.TO_ENABLE, reason))

    for gpu in gpus:
        role = gpu_role(gpu, gpus)
        status = {"host": Status.OK, "free": Status.OK, "shared": Status.UNAVAILABLE,
                  "unknown": Status.INFO, "monitor": Status.TO_ENABLE}[role]
        members = ", ".join(m.address for m in gpu.blocking_members)
        checks.append(Item("gpu", status, role, {"gpu": gpu.address, "members": members}))

    checks.append(Item("opengl", Status.OK) if opengl_problem is None
                  else Item("opengl", Status.UNAVAILABLE, opengl_problem))

    intel = [g for g in gpus if g.vendor_id == VENDOR_INTEL]
    sriov = [g for g in intel if g.sriov_total > 0]
    if sriov:
        sriov_item = Item("sriov", Status.OK, params={"gpu": sriov[0].address,
                                                      "count": str(sriov[0].sriov_total)})
    else:
        sriov_item = Item("sriov", Status.UNAVAILABLE, "intel_unsupported" if intel else "not_intel")
    checks.append(sriov_item)

    # --- możliwości ----------------------------------------------------------------
    # Złe prawa do /dev/kvm da się naprawić od ręki, więc to nie jest "NIE".
    no_virt = ((Verdict.NEEDS_CHANGE, "kvm_access") if kvm is KvmState.DENIED
               else (Verdict.NO, "virt"))
    if not virt_ok:
        caps.append(Item("linux3d", *no_virt))
    else:
        caps.append(Item("linux3d", Verdict.YES) if opengl_problem is None
                    else Item("linux3d", Verdict.NO, opengl_problem))

    passthrough_gpu = ""
    roles = {g.address: gpu_role(g, gpus) for g in gpus}
    free = [g for g in gpus if roles[g.address] not in ("host", "monitor")]
    blocked = [g for g in gpus if roles[g.address] == "monitor"]
    if not virt_ok:
        caps.append(Item("passthrough", *no_virt))
    elif not gpus:
        caps.append(Item("passthrough", Verdict.NO, "no_gpu"))
    elif free:
        # Dwie karty: wolna (bez monitora) może trafić do maszyny. Najpierw taka,
        # która jest sama w swojej grupie IOMMU.
        best = next((g for g in free if g.isolated), free[0])
        if not iommu.enabled:
            caps.append(Item("passthrough", Verdict.NEEDS_CHANGE, "iommu", {"gpu": best.address}))
        elif best.isolated:
            passthrough_gpu = best.address
            caps.append(Item("passthrough", Verdict.YES, "", {"gpu": best.address}))
        else:
            caps.append(Item("passthrough", Verdict.NO, "group", {"gpu": best.address}))
    elif blocked:
        caps.append(Item("passthrough", Verdict.NEEDS_CHANGE, "monitor",
                         {"gpu": blocked[0].address}))
    else:
        # Jedyna karta (albo wszystkie z monitorem): host straci obraz na czas pracy maszyny.
        caps.append(Item("passthrough", Verdict.ADVANCED, "single", {"gpu": gpus[0].address}))

    caps.append(Item("sriov", Verdict.YES, "", sriov_item.params) if sriov
                else Item("sriov", Verdict.NO, sriov_item.reason))
    return Report(tuple(caps), tuple(checks), passthrough_gpu)


def prepare_item(card: PassthroughCard) -> Item:
    """Punkt "Przygotowanie karty" (etap 4B): czy komputer już oddał kartę vfio-pci.

    reason: "ready" (gotowa), "restart" (zapisane, czeka na restart), "todo" (do
    przygotowania), "conflict" (ten sam identyfikator ma inne urządzenie).
    params["outputs"] = "no" dla karty bez wyjść na monitor: maszyna nie pokaże z niej obrazu.
    """
    params = {"gpu": card.gpu.address,
              "outputs": "no" if card.functions and card.functions[0].pci_class >> 8 == PCI_CLASS_3D
              else "yes"}
    if card.state is CardState.READY:
        return Item("prepare", Status.OK, "ready", params)
    if card.state is CardState.NEEDS_RESTART:
        return Item("prepare", Status.TO_ENABLE, "restart", params)
    if card.state is CardState.CONFLICT:
        return Item("prepare", Status.UNAVAILABLE, "conflict",
                    {**params, "members": ", ".join(card.conflicts)})
    return Item("prepare", Status.TO_ENABLE, "todo", params)
