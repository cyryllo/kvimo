"""Testy listy maszyn i akcji na nich.

Logika bez libvirt działa wszędzie. Reszta używa sterownika testowego
test:///default: każdy test zakłada własną maszynę "kvimo-test-..." i usuwa
ją po sobie.

DLACZEGO własne maszyny: w jednym procesie wszystkie połączenia z
test:///default widzą te same maszyny. Gdyby testy ruszały wbudowaną maszynę
"test", jeden test zmieniałby stan widziany przez następny.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
import uuid as uuidlib
from collections.abc import Iterator

import pytest

from kvimo.core import machines, systems
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, MachineProblem, MachineState

# --- logika bez libvirt ----------------------------------------------------


@pytest.mark.parametrize(("names", "expected"), [
    ({"VIR_ERR_NO_DOMAIN"}, MachineProblem.NOT_FOUND),
    ({"VIR_ERR_OPERATION_INVALID"}, MachineProblem.WRONG_STATE),
    ({"VIR_ERR_ACCESS_DENIED"}, MachineProblem.PERMISSION_DENIED),
    ({"VIR_ERR_INTERNAL_ERROR"}, MachineProblem.UNKNOWN),
    (set(), MachineProblem.UNKNOWN),
])
def test_classify_error(names: set[str], expected: MachineProblem) -> None:
    assert machines.classify_error(names) is expected


# --- prawdziwy libvirt, sterownik testowy ---------------------------------

libvirt = pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")


def test_state_from_code() -> None:
    assert machines.state_from_code(libvirt, libvirt.VIR_DOMAIN_RUNNING) is MachineState.RUNNING
    assert machines.state_from_code(libvirt, libvirt.VIR_DOMAIN_PAUSED) is MachineState.PAUSED
    assert machines.state_from_code(libvirt, libvirt.VIR_DOMAIN_SHUTOFF) is MachineState.SHUTOFF
    assert machines.state_from_code(libvirt, libvirt.VIR_DOMAIN_CRASHED) is MachineState.OTHER


@pytest.fixture
def conn() -> Iterator[LibvirtConnection]:
    with LibvirtConnection.open("test:///default") as c:
        yield c


@pytest.fixture
def vm(conn: LibvirtConnection) -> Iterator[str]:
    """Wyłączona maszyna testowa: 2 vCPU, 512 MiB. Zwraca jej UUID."""
    name = f"kvimo-test-{uuidlib.uuid4().hex[:8]}"
    xml = (f"<domain type='test'><name>{name}</name>"
           "<memory unit='MiB'>512</memory><vcpu>2</vcpu>"
           "<os><type>hvm</type></os></domain>")
    dom = conn.raw.defineXML(xml)
    uuid = dom.UUIDString()
    yield uuid
    # Sprzątanie: test mógł maszynę już usunąć albo zostawić włączoną.
    try:
        dom = conn.raw.lookupByUUIDString(uuid)
    except libvirt.libvirtError:
        return
    if dom.isActive():
        dom.destroy()
    if dom.isPersistent():
        dom.undefine()


def _state(conn: LibvirtConnection, uuid: str) -> MachineState:
    return machines.get_machine(conn, uuid).state


def test_list_contains_new_machine(conn: LibvirtConnection, vm: str) -> None:
    found = {m.uuid: m for m in machines.list_machines(conn)}
    assert vm in found
    info = found[vm]
    assert info.name.startswith("kvimo-test-")
    assert info.state is MachineState.SHUTOFF
    assert info.vcpus == 2
    assert info.memory_mib == 512


def test_list_is_sorted_by_name(conn: LibvirtConnection, vm: str) -> None:
    names = [m.name for m in machines.list_machines(conn)]
    assert names == sorted(names, key=str.casefold)


def test_start_pause_resume_shutdown(conn: LibvirtConnection, vm: str) -> None:
    machines.start(conn, vm)
    assert _state(conn, vm) is MachineState.RUNNING
    machines.pause(conn, vm)
    assert _state(conn, vm) is MachineState.PAUSED
    machines.resume(conn, vm)
    assert _state(conn, vm) is MachineState.RUNNING
    # Sterownik testowy wyłącza od razu; prawdziwa maszyna robi to po chwili.
    machines.shutdown(conn, vm)
    assert _state(conn, vm) is MachineState.SHUTOFF


@pytest.mark.parametrize("paused", [False, True])
def test_force_off(conn: LibvirtConnection, vm: str, paused: bool) -> None:
    machines.start(conn, vm)
    if paused:
        machines.pause(conn, vm)
    machines.force_off(conn, vm)
    assert _state(conn, vm) is MachineState.SHUTOFF


@pytest.mark.parametrize("action", [
    machines.pause, machines.resume, machines.shutdown, machines.force_off,
])
def test_actions_on_shutoff_machine_report_wrong_state(
        conn: LibvirtConnection, vm: str, action) -> None:  # noqa: ANN001
    with pytest.raises(MachineError) as info:
        action(conn, vm)
    assert info.value.problem is MachineProblem.WRONG_STATE


def test_start_running_machine_reports_wrong_state(conn: LibvirtConnection, vm: str) -> None:
    machines.start(conn, vm)
    with pytest.raises(MachineError) as info:
        machines.start(conn, vm)
    assert info.value.problem is MachineProblem.WRONG_STATE


def test_undefine_flags_per_driver() -> None:
    basic = libvirt.VIR_DOMAIN_UNDEFINE_MANAGED_SAVE | libvirt.VIR_DOMAIN_UNDEFINE_SNAPSHOTS_METADATA
    assert machines.undefine_flags(libvirt, "TEST") == basic
    qemu = machines.undefine_flags(libvirt, "QEMU")
    for name in ("VIR_DOMAIN_UNDEFINE_NVRAM", "VIR_DOMAIN_UNDEFINE_TPM",
                 "VIR_DOMAIN_UNDEFINE_CHECKPOINTS_METADATA"):
        assert qemu & getattr(libvirt, name)
    # Nigdy nie prosimy o zachowanie: KEEP_* wyklucza się z flagami usuwania.
    assert not qemu & libvirt.VIR_DOMAIN_UNDEFINE_KEEP_NVRAM
    assert not qemu & libvirt.VIR_DOMAIN_UNDEFINE_KEEP_TPM


def test_delete_removes_machine(conn: LibvirtConnection, vm: str) -> None:
    machines.delete(conn, vm)
    assert vm not in {m.uuid for m in machines.list_machines(conn)}
    with pytest.raises(MachineError) as info:
        machines.get_machine(conn, vm)
    assert info.value.problem is MachineProblem.NOT_FOUND


def test_delete_running_machine_is_refused(conn: LibvirtConnection, vm: str) -> None:
    machines.start(conn, vm)
    with pytest.raises(MachineError) as info:
        machines.delete(conn, vm)
    assert info.value.problem is MachineProblem.WRONG_STATE
    assert machines.get_machine(conn, vm).state is MachineState.RUNNING


def test_unknown_machine_reports_not_found(conn: LibvirtConnection) -> None:
    missing = "00000000-0000-0000-0000-000000000000"
    with pytest.raises(MachineError) as info:
        machines.start(conn, missing)
    assert info.value.problem is MachineProblem.NOT_FOUND
    assert info.value.details


# --- szczegóły ---------------------------------------------------------------

_SAMPLE_XML = f"""
<domain type='kvm'>
  <name>kvimo-test-xml</name>
  <metadata>
    <libosinfo:libosinfo xmlns:libosinfo="{machines.LIBOSINFO_NS}">
      <libosinfo:os id="http://microsoft.com/win/11"/>
    </libosinfo:libosinfo>
  </metadata>
  <memoryBacking><locked/></memoryBacking>
  <os firmware='efi'><type>hvm</type></os>
  <devices>
    <disk type='file' device='disk'><source file='/var/lib/libvirt/images/a.qcow2'/>
      <target dev='sda' bus='sata'/></disk>
    <disk type='file' device='cdrom'><target dev='sdb' bus='sata'/></disk>
    <interface type='network'><mac address='52:54:00:aa:bb:cc'/><source network='default'/></interface>
    <interface type='bridge'><source bridge='br0'/></interface>
  </devices>
</domain>
"""


def test_parse_domain_xml() -> None:
    parsed = machines.parse_domain_xml(_SAMPLE_XML)
    assert parsed.disks == (("sda", "disk", "/var/lib/libvirt/images/a.qcow2"),
                            ("sdb", "cdrom", ""))
    assert parsed.nics == (("network", "default", "52:54:00:aa:bb:cc"), ("bridge", "br0", ""))
    assert parsed.uefi
    assert parsed.memory_locked
    assert parsed.os_id == "http://microsoft.com/win/11"


def test_parse_minimal_xml() -> None:
    parsed = machines.parse_domain_xml("<domain><name>x</name><os><type>hvm</type></os></domain>")
    assert parsed.disks == () and parsed.nics == ()
    assert not parsed.uefi and not parsed.memory_locked and parsed.os_id is None


def test_get_details_on_test_driver(conn: LibvirtConnection, vm: str) -> None:
    details = machines.get_details(conn, vm)
    assert details.info.uuid == vm
    assert details.info.vcpus == 2
    assert details.disks == ()


def test_set_resources(conn: LibvirtConnection, vm: str) -> None:
    machines.set_resources(conn, vm, 3, 1024)          # więcej: najpierw maksimum
    info = machines.get_machine(conn, vm)
    assert (info.vcpus, info.memory_mib) == (3, 1024)
    machines.set_resources(conn, vm, 1, 256)           # mniej: najpierw wartość bieżąca
    info = machines.get_machine(conn, vm)
    assert (info.vcpus, info.memory_mib) == (1, 256)


def test_cores_are_in_one_processor(conn: LibvirtConnection, vm: str) -> None:
    """Liczba rdzeni i ich układ zmieniają się razem (inaczej libvirt odmawia)."""
    for vcpus in (4, 6, 1):
        machines.set_resources(conn, vm, vcpus, 512)
        root = ET.fromstring(conn.raw.lookupByUUIDString(vm).XMLDesc(2))
        topology = root.find("./cpu/topology")
        assert (topology.get("sockets"), topology.get("cores")) == ("1", str(vcpus))
        assert root.findtext("vcpu") == str(vcpus)


def _windows_xml(vcpus: int, cpu: str = "<cpu mode='host-passthrough'/>") -> str:
    return _SAMPLE_XML.replace("<os firmware", f"<vcpu>{vcpus}</vcpu>{cpu}<os firmware")


def test_windows_without_layout_is_repaired() -> None:
    assert machines.hides_cores_from_windows(_windows_xml(4))
    assert not machines.hides_cores_from_windows(_windows_xml(2))
    fixed = machines.with_cores(_windows_xml(4), 4)
    assert not machines.hides_cores_from_windows(fixed)
    assert ET.fromstring(fixed).find("cpu").get("mode") == "host-passthrough"
    # Układ ustawiony poza Kvimo i maszyny z Linuksem: bez zmian.
    own = "<cpu><topology sockets='4' cores='1' threads='1'/></cpu>"
    assert not machines.hides_cores_from_windows(_windows_xml(4, own))
    assert not machines.hides_cores_from_windows(_windows_xml(4).replace("microsoft.com/win", "debian.org/d"))


def test_start_repairs_windows_cores(conn: LibvirtConnection) -> None:
    dom = conn.raw.defineXML(
        "<domain type='test'><name>kvimo-test-rdzenie</name><memory unit='MiB'>512</memory>"
        f"<metadata><l:libosinfo xmlns:l='{machines.LIBOSINFO_NS}'><l:os id='http://microsoft.com/win/11'/>"
        "</l:libosinfo></metadata><vcpu>4</vcpu><os><type>hvm</type></os></domain>")
    try:
        machines.start(conn, dom.UUIDString())
        topology = ET.fromstring(dom.XMLDesc(2)).find("./cpu/topology")
        assert (topology.get("sockets"), topology.get("cores")) == ("1", "4")
        assert machines.get_details(conn, dom.UUIDString()).is_windows
    finally:
        if dom.isActive():
            dom.destroy()
        dom.undefine()


def test_set_resources_needs_shutoff(conn: LibvirtConnection, vm: str) -> None:
    machines.start(conn, vm)
    with pytest.raises(machines.MachineError) as err:
        machines.set_resources(conn, vm, 2, 512)
    assert err.value.problem is machines.MachineProblem.WRONG_STATE



def test_reboot_and_reset(conn: LibvirtConnection, vm: str) -> None:
    with pytest.raises(machines.MachineError) as err:      # wyłączona: nie ma czego restartować
        machines.reboot(conn, vm)
    assert err.value.problem is machines.MachineProblem.WRONG_STATE
    machines.start(conn, vm)
    machines.reboot(conn, vm)
    machines.reset(conn, vm)
    assert machines.get_machine(conn, vm).state is MachineState.RUNNING



def test_rename(conn: LibvirtConnection, vm: str) -> None:
    machines.rename(conn, vm, "kvimo-test-nowa nazwa")
    assert machines.get_machine(conn, vm).name == "kvimo-test-nowa nazwa"
    with pytest.raises(machines.MachineError) as err:      # zajęta (inna wielkość liter też)
        machines.rename(conn, vm, "TEST")
    assert err.value.problem is machines.MachineProblem.ALREADY_EXISTS
    machines.start(conn, vm)
    with pytest.raises(machines.MachineError) as err:
        machines.rename(conn, vm, "kvimo-test-inna")
    assert err.value.problem is machines.MachineProblem.WRONG_STATE


# --- moduł TPM ------------------------------------------------------------------

def test_with_tpm_adds_once_and_removes() -> None:
    xml = "<domain type='kvm'><name>x</name><devices/></domain>"
    added = machines.with_tpm(machines.with_tpm(xml, True), True)
    assert added.count("<tpm ") == 1
    assert "<tpm" not in machines.with_tpm(added, False)


def test_set_tpm_only_when_off(conn: LibvirtConnection, vm: str) -> None:
    machines.set_tpm(conn, vm, True)
    assert machines.get_details(conn, vm).tpm
    machines.start(conn, vm)
    with pytest.raises(MachineError) as info:
        machines.set_tpm(conn, vm, False)
    assert info.value.problem is MachineProblem.WRONG_STATE
    assert machines.get_details(conn, vm).tpm


def test_delete_takes_over_left_tpm_state(conn: LibvirtConnection, vm: str, tmp_path,  # noqa: ANN001
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    # Moduł odłączony, ale jego stan został na dysku: przed usunięciem wraca do konfiguracji.
    calls: list[bool] = []
    monkeypatch.setattr(machines, "TPM_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(machines, "set_tpm", lambda c, u, on: calls.append(on))
    (tmp_path / vm).mkdir()
    machines.delete(conn, vm)
    assert calls == [True]


# --- rodzaj systemu (ikona na liście) ---------------------------------------------

@pytest.mark.parametrize("os_id,expected", [
    ("http://libosinfo.org/linux/2022", systems.OsFamily.LINUX),
    ("http://debian.org/debian/13", systems.OsFamily.LINUX),
    ("http://microsoft.com/win/11", systems.OsFamily.WINDOWS),
    ("http://freebsd.org/freebsd/14.0", systems.OsFamily.UNKNOWN),
    ("bez adresu", systems.OsFamily.UNKNOWN),
    (None, systems.OsFamily.UNKNOWN),
])
def test_os_family(os_id: str | None, expected: systems.OsFamily) -> None:
    assert systems.family(os_id) is expected


def test_list_reads_system_from_metadata(conn: LibvirtConnection, vm: str) -> None:
    assert machines.get_machine(conn, vm).os_id is None   # maszyna bez tej informacji
    conn.raw.lookupByUUIDString(vm).setMetadata(
        libvirt.VIR_DOMAIN_METADATA_ELEMENT,
        "<libosinfo><os id='http://debian.org/debian/13'/></libosinfo>",
        "libosinfo", machines.LIBOSINFO_NS, libvirt.VIR_DOMAIN_AFFECT_CONFIG)
    assert machines.get_machine(conn, vm).os_id == "http://debian.org/debian/13"


def test_tile_shows_system_or_initials(app) -> None:  # noqa: ANN001
    from PyQt6.QtGui import QImage

    from kvimo.ui.machine_list import MachineItem

    def tile(os_id: str | None, state: MachineState = MachineState.SHUTOFF) -> MachineItem:
        return MachineItem(machines.MachineInfo("1", "Debian 13", state, 1, 1024, os_id=os_id))

    known, unknown = tile("http://debian.org/debian/13"), tile(None)
    assert not known._badge.pixmap().isNull() and known._badge.text() == ""
    assert unknown._badge.text() == "De"
    # Miniatura działającej maszyny dostaje znak w rogu, reszta obrazu zostaje.
    image = QImage(640, 480, QImage.Format.Format_RGB32)
    image.fill(0xFF00FF00)
    marked, plain = (tile(i, MachineState.RUNNING) for i in ("http://microsoft.com/win/11", None))
    for item in (marked, plain):
        item.show_thumbnail(image)
    a, b = marked._badge.pixmap().toImage(), plain._badge.pixmap().toImage()
    assert a != b and a.pixel(2, 2) == b.pixel(2, 2)


@pytest.mark.parametrize("info,expected", [
    ({"os.id": "debian", "os.version-id": "13"}, "http://debian.org/debian/13"),
    ({"os.id": "linuxmint", "os.version-id": "22.3"}, "http://linuxmint.com/linuxmint/22.3"),
    ({"os.id": "arch"}, "http://archlinux.org/archlinux"),
    ({"os.id": "mswindows", "os.version-id": "11"}, "http://microsoft.com/win/11"),
    ({"os.id": "debian", "os.version-id": "13'/><x>"}, "http://debian.org/debian/13x"),
    ({"os.id": "nieznany"}, ""),
    ({}, ""),
])
def test_system_from_agent(info: dict, expected: str) -> None:
    assert systems.from_agent(info) == expected


def test_system_names_round_trip() -> None:
    assert systems.label(systems.from_name("Linux Mint 22")) == "Linux Mint 22"
    assert systems.label(systems.from_name("Arch Linux")) == "Arch Linux"
    assert systems.from_name("Moja maszyna") == ""
    assert systems.is_vague(None) and systems.is_vague(systems.GENERIC_LINUX)
    assert not systems.is_vague("http://debian.org/debian/13")


@pytest.mark.parametrize("running", [False, True])
def test_set_os_and_clear(conn: LibvirtConnection, vm: str, running: bool) -> None:
    if running:
        machines.start(conn, vm)
    systems.set_os(conn, vm, "http://fedoraproject.org/fedora/45")
    assert machines.get_machine(conn, vm).os_id == "http://fedoraproject.org/fedora/45"
    assert machines.get_details(conn, vm).os_id == "http://fedoraproject.org/fedora/45"
    systems.set_os(conn, vm, "")
    assert machines.get_machine(conn, vm).os_id is None


def test_learn_os_saves_answer(conn: LibvirtConnection, vm: str,
                               monkeypatch: pytest.MonkeyPatch) -> None:
    # Sterownik testowy nie ma agenta: brak odpowiedzi niczego nie zapisuje.
    assert systems.learn_os(conn, vm) == ""
    real = systems.lookup

    class WithAgent:
        def __init__(self, dom) -> None:  # noqa: ANN001
            self._dom = dom

        def guestInfo(self, _types: int, _flags: int) -> dict:  # noqa: N802
            return {"os.id": "ubuntu", "os.version-id": "26.04"}

        def __getattr__(self, name: str):  # noqa: ANN204
            return getattr(self._dom, name)

    monkeypatch.setattr(systems, "lookup", lambda c, u: WithAgent(real(c, u)))
    assert systems.learn_os(conn, vm) == "http://ubuntu.com/ubuntu/26.04"
    assert machines.get_machine(conn, vm).os_id == "http://ubuntu.com/ubuntu/26.04"
