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
from tests.test_hardware import add_device, make_root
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


Q35 = ("<domain type='kvm'><name>x</name><devices>"
       "<controller type='pci' index='0' model='pcie-root'/>"
       "<controller type='pci' index='1' model='pcie-root-port'>"
       "<address type='pci' domain='0x0000' bus='0x00' slot='0x02' function='0x0'/></controller>"
       "{ports}<interface type='network'><source network='default'/>"
       "<address type='pci' domain='0x0000' bus='0x01' slot='0x00' function='0x0'/></interface>"
       "</devices></domain>")


def _guest_addresses(xml: str) -> list[dict[str, str]]:
    return [dict(a.attrib) for a in ET.fromstring(xml).findall(
        "./devices/hostdev/address[@type='pci']")]


@pytest.mark.parametrize("ports, bus", [
    ("<controller type='pci' index='2' model='pcie-root-port'/>", "0x02"),   # wolne gniazdo
    ("", "0x02"),                                                           # dopisane nowe
])
def test_card_and_its_sound_share_one_slot(tmp_path: Path, ports: str, bus: str) -> None:
    xml = passthrough.with_card(Q35.format(ports=ports), ("0000:03:00.0", "0000:03:00.1"))
    common = {"type": "pci", "domain": "0x0000", "bus": bus, "slot": "0x00"}
    assert _guest_addresses(xml) == [
        {**common, "function": "0x0", "multifunction": "on"}, {**common, "function": "0x1"}]
    ports_now = ET.fromstring(xml).findall("./devices/controller[@model='pcie-root-port']")
    assert [p.get("index") for p in ports_now] == ["1", "2"]
    # Adres w komputerze zostaje w <source>, więc blokada startu dalej go widzi.
    assert passthrough.pci_hostdevs(xml) == ["0000:03:00.0", "0000:03:00.1"]


def test_libvirt_picks_slot_when_it_must() -> None:
    q35 = Q35.format(ports="")
    old = "<domain><devices><controller type='pci' index='0' model='pci-root'/></devices></domain>"
    assert _guest_addresses(passthrough.with_card(old, ("0000:03:00.0", "0000:03:00.1"))) == []
    assert _guest_addresses(passthrough.with_card(q35, ("0000:03:00.0",))) == []
    # Połowa karty już jest w maszynie: jej miejsca nie ruszamy.
    half = passthrough.with_card(q35, ("0000:03:00.0",))
    assert _guest_addresses(passthrough.with_card(half, ("0000:03:00.0", "0000:03:00.1"))) == []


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


NVME = "0000:05:00.0"
NVME_XML = ("<hostdev mode='subsystem' type='pci' managed='yes'><source><address domain='0' "
            "bus='5' slot='0' function='0'/></source></hostdev>")


def test_other_pci_devices_are_not_cards(tmp_path: Path) -> None:
    """Dysk NVMe oddany poza Kvimo: nie blokuje startu i nie znika razem z kartą."""
    root = laptop(tmp_path, nvidia_driver="vfio-pci")
    add_device(root, NVME, 0x010802, driver="nvme", group=9)
    xml = passthrough.with_card(f"<domain><devices>{NVME_XML}</devices></domain>", (LAPTOP_GPU,))
    assert passthrough.card_addresses(xml, root) == [LAPTOP_GPU]
    assert passthrough.not_ready(xml, root) == []
    left = passthrough.without_card(xml, tuple(passthrough.card_addresses(xml, root)))
    assert passthrough.pci_hostdevs(left) == [NVME]


def test_card_added_by_hand_is_recognised(tmp_path: Path) -> None:
    root = laptop(tmp_path)
    xml = passthrough.with_card("<domain><devices/></domain>", (LAPTOP_GPU,))
    tree = ET.fromstring(xml)
    hostdev = tree.find("./devices/hostdev")
    hostdev.remove(hostdev.find("alias"))
    assert passthrough.not_ready(ET.tostring(tree, encoding="unicode"), root) == [LAPTOP_GPU]


def test_marked_card_that_moved_still_blocks_start(tmp_path: Path) -> None:
    """Karta wyjęta, a pod jej adresem jest dysk komputera: start musi zostać zatrzymany."""
    root = laptop(tmp_path)
    add_device(root, NVME, 0x010802, driver="nvme", group=9)
    for address in (NVME, "0000:09:00.0"):                    # inne urządzenie, brak urządzenia
        xml = passthrough.with_card("<domain><devices/></domain>", (address,))
        assert passthrough.not_ready(xml, root) == [address]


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


def test_details_show_card_from_host(app, conn: LibvirtConnection, vm: str,  # noqa: ANN001
                                     tmp_path: Path) -> None:
    """Szczegóły maszyny: oddana karta ma własny wiersz obok "Grafika: Zwykła"."""
    from kvimo.ui.vm_summary import PAGE_DISPLAY, SummaryView

    assert machines.get_details(conn, vm).host_cards == ()
    passthrough.assign(conn, vm, _card(tmp_path, "vfio-pci"))
    # Sterownik test:/// nie zna urządzeń PCI hosta, więc zamiast nazwy zostaje adres.
    cards = machines.get_details(conn, vm).host_cards
    assert cards == (LAPTOP_GPU,)
    summary = SummaryView()
    summary.set_graphics("Zwykła", "", cards)
    assert summary.sections[PAGE_DISPLAY].values() == ["Zwykła", LAPTOP_GPU]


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


# --- strona "Karta graficzna" w ustawieniach maszyny ---------------------------------

def _view(tmp_path: Path, driver: str | None, assigned: tuple[str, ...] = (),
          running: bool = False) -> passthrough.PassthroughView:
    card = _card(tmp_path, driver) if driver else None
    return passthrough.PassthroughView(card, "NVIDIA GTX 1650 Mobile", assigned, running)


def test_candidate_card_on_laptop_tree(tmp_path: Path) -> None:
    card = passthrough.candidate_card(laptop(tmp_path))
    assert card is not None and card.gpu.address == LAPTOP_GPU


def test_monitor_on_second_card(tmp_path: Path) -> None:
    root = make_root(tmp_path)
    add_device(root, "0000:0c:00.0", 0x030000, driver="amdgpu", group=21, boot_vga=True, monitor=True)
    add_device(root, "0000:03:00.0", 0x030000, driver="amdgpu", group=3, monitor=True)
    assert passthrough.candidate_card(root) is None
    assert passthrough.monitor_blocked(root) == "0000:03:00.0"
    assert passthrough.monitor_blocked(laptop(tmp_path / "l")) == ""


def test_page_states(app, tmp_path: Path) -> None:  # noqa: ANN001
    from kvimo.ui.passthrough_page import PassthroughPage
    page = PassthroughPage()
    shown = lambda: [b.text() for b in (page.b_hardware, page.b_unassign, page.b_assign)  # noqa: E731
                     if b.isVisibleTo(page)]

    page.set_view(_view(tmp_path / "a", "nvidia"))                 # nieprzygotowana
    assert "nie jest jeszcze przygotowana" in page.status.text()
    assert shown() == ["Otwórz „Mój komputer”…"]
    assert "wyjścia na monitor" in page.note.text()

    page.set_view(_view(tmp_path / "b", "vfio-pci"))               # gotowa, maszyna wyłączona
    assert shown() == ["Oddaj kartę tej maszynie"] and page.b_assign.isEnabled()

    page.set_view(_view(tmp_path / "c", "vfio-pci", running=True))  # gotowa, maszyna działa
    assert not page.b_assign.isEnabled() and "Wyłącz maszynę" in page.note.text()

    page.set_view(_view(tmp_path / "d", "vfio-pci", (LAPTOP_GPU,)))  # oddana
    assert "ma kartę" in page.status.text() and shown() == ["Zabierz kartę"]

    page.set_view(_view(tmp_path / "e", "nvidia", (LAPTOP_GPU,)))    # oddana, ale nieprzygotowana
    assert "nie wystartuje" in page.note.text()
    assert shown() == ["Otwórz „Mój komputer”…", "Zabierz kartę"]

    page.set_view(passthrough.PassthroughView(None, "", (), False))  # brak karty
    assert "nie ma karty" in page.status.text()

    page.set_view(passthrough.PassthroughView(None, "", (), False, "RX 570"))   # monitor blokuje
    assert "RX 570" in page.status.text() and "Przepnij monitor" in page.note.text()
    assert shown() == ["Otwórz „Mój komputer”…"]


def test_page_buttons_call_core(app, conn: LibvirtConnection, vm: str, tmp_path: Path,  # noqa: ANN001
                                monkeypatch: pytest.MonkeyPatch) -> None:
    from kvimo.ui.main_window import MainWindow
    w = MainWindow(autoconnect=False)
    w._connection = conn
    info = machines.list_machines(conn)
    w.details.info = next(i for i in info if i.uuid == vm)
    card = _card(tmp_path, "vfio-pci")
    monkeypatch.setattr(passthrough, "candidate_card", lambda root=None: card)
    monkeypatch.setattr(passthrough, "view", lambda c, u: passthrough.PassthroughView(
        card, "GTX", tuple(passthrough.assigned(c, u)), False))
    monkeypatch.setattr(w, "run_task", lambda fn, done=None, err=None: done(fn()))
    w.details.passthrough_page.b_assign.click()
    assert passthrough.assigned(conn, vm) == [LAPTOP_GPU]
    assert "ma kartę" in w.details.passthrough_page.status.text()
    w.details.passthrough_page.b_unassign.click()
    assert passthrough.assigned(conn, vm) == []
