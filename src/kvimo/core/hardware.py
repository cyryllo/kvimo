"""Sprawdzenie komputera do ekranu "Co potrafi mój komputer" (etap 4).

CO: zbiera odczyty sprzętu (hw/probe.py), nazwy kart z bazy PCI w libvirt
i stan OpenGL z etapu 3, a potem ocenia całość (hw/report.py). Sam odczyt:
niczego w systemie nie zmienia.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from kvimo.core import gpu
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, call
from kvimo.hw import probe, report

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class HardwareState:
    cpu: probe.CpuInfo
    kvm: bool
    iommu: probe.IommuInfo
    gpus: tuple[probe.GpuDevice, ...]
    names: dict[str, str]           # adres PCI karty -> nazwa, np. "AMD Phoenix1"
    report: report.Report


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


def check(conn: LibvirtConnection) -> HardwareState:
    """Pełne sprawdzenie komputera. Wołać w wątku tła (QEMU i libvirt trwają chwilę)."""
    cpu = probe.cpu_info()
    kvm = probe.kvm_usable()
    iommu = probe.iommu_info()
    gpus = probe.list_gpu_devices()
    problem = opengl_problem(gpu.host_support(conn))
    result = report.build_report(cpu, kvm, iommu, gpus, problem)
    log.info("Sprawdzenie komputera: %s, KVM %s, IOMMU %s (%d grup), karty %s",
             cpu.model or "procesor nieznany", kvm, iommu.enabled, iommu.groups,
             [g.address for g in gpus])
    return HardwareState(cpu, kvm, iommu, tuple(gpus), gpu_names(conn, [g.address for g in gpus]),
                         result)
