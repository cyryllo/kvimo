"""Sprawdzenie komputera do ekranu "Co potrafi mój komputer" (etap 4).

CO: zbiera odczyty sprzętu (hw/probe.py), nazwy kart z bazy PCI w libvirt
i stan OpenGL z etapu 3, a potem ocenia całość (hw/report.py). Sam odczyt:
niczego w systemie nie zmienia.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import pwd
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from kvimo.core import gpu
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, call
from kvimo.hw import probe, report, vfio

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class HardwareState:
    cpu: probe.CpuInfo
    kvm: probe.KvmState
    iommu: probe.IommuInfo
    gpus: tuple[probe.GpuDevice, ...]
    names: dict[str, str]           # adres PCI karty -> nazwa, np. "AMD Phoenix1"
    report: report.Report
    # Etap 4B: karta, którą można oddać maszynie, i stan jej przygotowania (None: brak).
    card: vfio.PassthroughCard | None = None
    kvimo_config: bool = False      # istnieje /etc/modprobe.d/kvimo-vfio.conf (da się cofnąć)


def nodedev_name(address: str) -> str:
    """Nazwa urządzenia PCI w libvirt: "0000:0c:00.0" -> "pci_0000_0c_00_0"."""
    return "pci_" + address.replace(":", "_").replace(".", "_")


def gpu_names(conn: LibvirtConnection, addresses: list[str]) -> dict[str, str]:
    """Nazwy kart z bazy PCI (libvirt). Bez nazwy zostaje sam adres."""
    names = {}
    for address in addresses:
        try:
            xml = call("Opis karty PCI",
                       lambda a=address: conn.raw.nodeDeviceLookupByName(nodedev_name(a)).XMLDesc(),
                       quiet=True)
            vendor, product, _driver = gpu.parse_pci_names(xml)
            names[address] = " ".join(p for p in (gpu.short_vendor(vendor), product) if p) or address
        except MachineError as exc:
            log.debug("Nazwa karty %s: %s", address, exc.details)
            names[address] = address
    return names


def opengl_problem(support: gpu.HostSupport) -> str | None:
    """Kod przyczyny, dla której OpenGL w maszynach nie zadziała (None: zadziała)."""
    if support.opengl:
        return None
    if not support.gpus:
        return "no_gpu"
    return "no_qemu_gl"


def machine_account(conn: LibvirtConnection) -> probe.Account | None:
    """Konto, na którym działają maszyny, według libvirt. None: libvirt go nie podaje."""
    try:
        root = ET.fromstring(call("Możliwości hosta", conn.raw.getCapabilities, quiet=True))
    except (MachineError, ET.ParseError):
        return None
    for model in root.findall("./host/secmodel"):
        if model.findtext("model") != "dac":
            continue
        # Np. "+64055:+64055"; plus oznacza numer, a nie nazwę.
        label = model.findtext("baselabel[@type='kvm']") or model.findtext("baselabel") or ""
        found = re.fullmatch(r"\+(\d+):\+(\d+)", label.strip())
        if found is None:
            return None
        uid, gid = int(found.group(1)), int(found.group(2))
        try:
            # Maszyna dostaje grupę podaną przez libvirt i wszystkie grupy konta. W Debianie
            # "kvm" to grupa główna konta, a libvirt podaje inną (sprawdzone w /proc).
            user = pwd.getpwuid(uid)
            gids = {gid, *os.getgrouplist(user.pw_name, user.pw_gid)}
        except KeyError:
            gids = {gid}
        return probe.Account(uid, frozenset(gids))
    return None


def kvm_state(conn: LibvirtConnection) -> probe.KvmState:
    """Czy maszyny z tego połączenia mogą używać KVM. Sam odczyt."""
    return probe.kvm_state(account=machine_account(conn))


def check(conn: LibvirtConnection) -> HardwareState:
    """Pełne sprawdzenie komputera. Wołać w wątku tła (QEMU i libvirt trwają chwilę)."""
    cpu = probe.cpu_info()
    kvm = kvm_state(conn)
    iommu = probe.iommu_info()
    gpus = probe.list_gpu_devices()
    problem = opengl_problem(gpu.host_support(conn))
    result = report.build_report(cpu, kvm, iommu, gpus, problem)
    log.info("Sprawdzenie komputera: %s, KVM %s, IOMMU %s (%d grup), karty %s",
             cpu.model or "procesor nieznany", kvm.name, iommu.enabled, iommu.groups,
             [g.address for g in gpus])
    card = None
    best = next((g for g in gpus if g.address == result.passthrough_gpu), None)
    if best is not None:
        card = vfio.card_state(best)
        result = dataclasses.replace(result, checks=result.checks + (report.prepare_item(card),))
        log.info("Karta do oddania %s: %s, identyfikatory %s", best.address, card.state.name,
                 ",".join(card.ids))
    return HardwareState(cpu, kvm, iommu, tuple(gpus), gpu_names(conn, [g.address for g in gpus]),
                         result, card, bool(vfio.configured_ids()))
