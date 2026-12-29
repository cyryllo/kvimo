"""Karta oddana maszynie: XML hostdev, zapis w konfiguracji i blokada startu (core/passthrough.py)."""

from __future__ import annotations

import uuid as uuidlib
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from pathlib import Path

import pytest

from kvimo.core import machines, passthrough
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, MachineProblem
from kvimo.hw import probe, vfio
from tests.test_vfio import laptop

LAPTOP_GPU = "0000:01:00.0"


# --- XML bez libvirt -----------------------------------------------------------

def test_hostdev_xml_matches_libvirt_docs() -> None:
    el = passthrough.hostdev_element("0000:01:00.0")
    assert el.attrib == {"mode": "subsystem", "type": "pci", "managed": "yes"}
    assert el.find("./source/address").attrib == {
        "domain": "0x0000", "bus": "0x01", "slot": "0x00", "function": "0x0"}


def test_with_and_without_card() -> None:
    xml = "<domain type='kvm'><name>x</name><devices><disk type='file'/></devices></domain>"
    two = passthrough.with_card(xml, ("0000:03:00.0", "0000:03:00.1"))
    assert passthrough.pci_hostdevs(two) == ["0000:03:00.0", "0000:03:00.1"]
    assert passthrough.with_card(two, ("0000:03:00.0",)) == two       # bez powtórzeń
    back = passthrough.without_card(two, ("0000:03:00.0", "0000:03:00.1"))
    assert passthrough.pci_hostdevs(back) == []
    assert ET.fromstring(back).find("./devices/disk") is not None     # reszta zostaje


def test_machine_with_card_passes_libvirt_schema(tmp_path: Path) -> None:
    from tests.test_gpu import _linux_xml, _validate
    _validate(tmp_path, passthrough.with_card(_linux_xml(), ("0000:03:00.0", "0000:03:00.1")))


def test_reads_address_written_by_virsh() -> None:
    # Zapis z dzisiejszej ręcznej próby (virsh attach-device) z adresem w maszynie.
    xml = ("<domain><devices><hostdev mode='subsystem' type='pci' managed='yes'><source>"
           "<address domain='0x0000' bus='0x01' slot='0x00' function='0x0'/></source>"
           "<address type='pci' domain='0x0000' bus='0x07' slot='0x00' function='0x0'/>"
           "</hostdev><hostdev mode='subsystem' type='usb'/></devices></domain>")
    assert passthrough.pci_hostdevs(xml) == [LAPTOP_GPU]


def test_bad_address_refused() -> None:
    with pytest.raises(MachineError):
        passthrough.hostdev_element("01:00.0'/><evil/>")


def test_not_ready_checks_host_driver(tmp_path: Path) -> None:
    xml = passthrough.with_card("<domain><devices/></domain>", (LAPTOP_GPU,))
    root = laptop(tmp_path)                                   # karta przy nvidia
    assert passthrough.not_ready(xml, root) == [LAPTOP_GPU]
    ready = laptop(tmp_path / "gotowa", nvidia_driver="vfio-pci")
    assert passthrough.not_ready(xml, ready) == []
    assert passthrough.not_ready("<domain><devices/></domain>", root) == []


# --- prawdziwy libvirt, sterownik testowy -----------------------------------------

libvirt = pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")


@pytest.fixture
def conn() -> Iterator[LibvirtConnection]:
    with LibvirtConnection.open("test:///default") as c:
        yield c


@pytest.fixture
def vm(conn: LibvirtConnection) -> Iterator[str]:
    name = f"kvimo-test-{uuidlib.uuid4().hex[:8]}"
    dom = conn.raw.defineXML(f"<domain type='test'><name>{name}</name><memory unit='MiB'>512</memory>"
                             "<vcpu>1</vcpu><os><type>hvm</type></os><devices/></domain>")
    uuid = dom.UUIDString()
    yield uuid
    try:
        dom = conn.raw.lookupByUUIDString(uuid)
    except libvirt.libvirtError:
        return
    if dom.isActive():
        dom.destroy()
    dom.undefine()


def _card(tmp_path: Path, driver: str) -> vfio.PassthroughCard:
    root = laptop(tmp_path, nvidia_driver=driver)
    gpu = next(g for g in probe.list_gpu_devices(root) if g.address == LAPTOP_GPU)
    return vfio.card_state(gpu, root)


def test_assign_requires_ready_card(conn: LibvirtConnection, vm: str, tmp_path: Path) -> None:
    with pytest.raises(MachineError) as err:
        passthrough.assign(conn, vm, _card(tmp_path, "nvidia"))
    assert err.value.problem is MachineProblem.GPU_NOT_READY
    assert passthrough.assigned(conn, vm) == []


def test_assign_and_unassign(conn: LibvirtConnection, vm: str, tmp_path: Path) -> None:
    passthrough.assign(conn, vm, _card(tmp_path, "vfio-pci"))
    assert passthrough.assigned(conn, vm) == [LAPTOP_GPU]
    passthrough.unassign(conn, vm, (LAPTOP_GPU,))
    assert passthrough.assigned(conn, vm) == []


def test_start_refused_when_card_not_on_vfio(conn: LibvirtConnection, vm: str, tmp_path: Path,
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    passthrough.assign(conn, vm, _card(tmp_path, "vfio-pci"))
    # Po restarcie komputera karta wróciła do nvidia (np. cofnięte przygotowanie).
    monkeypatch.setattr(passthrough, "host_driver", lambda address, root=None: "nvidia")
    with pytest.raises(MachineError) as err:
        machines.start(conn, vm)
    assert err.value.problem is MachineProblem.GPU_NOT_READY
    assert not conn.raw.lookupByUUIDString(vm).isActive()
    # Karta gotowa: start idzie dalej.
    monkeypatch.setattr(passthrough, "host_driver", lambda address, root=None: "vfio-pci")
    machines.start(conn, vm)
    assert conn.raw.lookupByUUIDString(vm).isActive()


def test_machine_without_card_starts_as_before(conn: LibvirtConnection, vm: str) -> None:
    machines.start(conn, vm)
    assert conn.raw.lookupByUUIDString(vm).isActive()
