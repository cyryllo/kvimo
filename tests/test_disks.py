"""Testy dodawania i powiększania dysków (core/disks.py).

Sterownik testowy libvirt nie umie podłączać dysków do konfiguracji ani zmieniać
ich rozmiaru, więc decyzje modułu sprawdzamy na atrapach maszyny i magazynu.
Na prawdziwym libvirt (11.3, QEMU 10.0) sprawdzone ręcznie na kvimo-test-gpu.
"""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")

import libvirt  # noqa: E402

from kvimo.core import disks, machines, storage  # noqa: E402
from kvimo.core.disks import DiskSlot  # noqa: E402
from kvimo.core.machines import MachineError, MachineProblem, MachineState  # noqa: E402

GIB = 1024 ** 3

LINUX_XML = """<domain><devices>
<disk type='file' device='disk'><source file='/img/deb.qcow2'/><target dev='vda' bus='virtio'/></disk>
<disk type='file' device='cdrom'><target dev='sda' bus='sata'/></disk>
</devices></domain>"""

WINDOWS_XML = """<domain><devices>
<disk type='file' device='disk'><source file='/img/win.qcow2'/><target dev='sda' bus='sata'/></disk>
<disk type='file' device='cdrom'><target dev='sdb' bus='sata'/></disk>
</devices></domain>"""


# --- bez libvirt: wybór szyny i nazwy ----------------------------------------

def test_next_slot_follows_system_disk_bus() -> None:
    assert disks.next_slot(LINUX_XML) == DiskSlot("virtio", "vdb")
    # Windows bez sterowników virtio: nowy dysk też SATA, nazwa omija napęd CD (sdb).
    assert disks.next_slot(WINDOWS_XML) == DiskSlot("sata", "sdc")
    # Maszyna bez dysku: virtio od pierwszej litery.
    assert disks.next_slot("<domain><devices/></domain>") == DiskSlot("virtio", "vda")


def test_disk_xml_escapes_path() -> None:
    xml = disks.disk_xml("/img/a'b&c.qcow2", DiskSlot("virtio", "vdb"))
    assert "source file='/img/a&apos;b&amp;c.qcow2'" in xml
    assert "target dev='vdb' bus='virtio'" in xml and "type='qcow2'" in xml


def test_grow_room_possible() -> None:
    assert disks.GrowRoom(10, None, running=True).possible
    assert disks.GrowRoom(10, 5, running=False).possible
    assert not disks.GrowRoom(10, None, running=False).possible


# --- atrapy libvirt -----------------------------------------------------------

def _err(text: str) -> libvirt.libvirtError:
    return libvirt.libvirtError(text)


class FakeDom:
    def __init__(self, xml: str, state: MachineState, size: int = 20 * GIB,
                 live_fails: bool = False, attach_fails: bool = False, snapshots: int = 2,
                 uuid: str = "u", name: str = "Debian 13") -> None:
        self.xml, self.state_value, self.size = xml, state, size
        self.live_fails, self.attach_fails = live_fails, attach_fails
        self.snapshots, self.uuid, self.dom_name = snapshots, uuid, name
        self.attached: list[tuple[str, int]] = []
        self.detached: list[tuple[str, int]] = []
        self.block_resized: list[int] = []

    def UUIDString(self) -> str:  # noqa: N802
        return self.uuid

    def detachDeviceFlags(self, xml: str, flags: int) -> int:  # noqa: N802
        self.detached.append((xml, flags))
        return 0

    def name(self) -> str:
        return self.dom_name

    def snapshotNum(self, _flags: int) -> int:  # noqa: N802
        return self.snapshots

    def XMLDesc(self, _flags: int = 0) -> str:  # noqa: N802 (nazwa z libvirt)
        return self.xml

    def blockInfo(self, _target: str, _flags: int) -> list[int]:  # noqa: N802
        return [self.size, self.size // 2, self.size // 2]

    def attachDeviceFlags(self, xml: str, flags: int) -> int:  # noqa: N802
        if self.attach_fails or (self.live_fails and flags & libvirt.VIR_DOMAIN_AFFECT_LIVE):
            raise _err("nie da się")
        self.attached.append((xml, flags))
        return 0

    def blockResize(self, _target: str, size: int, flags: int) -> int:  # noqa: N802
        assert flags == libvirt.VIR_DOMAIN_BLOCK_RESIZE_BYTES
        self.block_resized.append(size)
        return 0


class FakePool:
    def __init__(self, free: int) -> None:
        self.free = free

    def info(self) -> list[int]:
        return [2, 0, 0, self.free]


class FakeVol:
    def __init__(self, pool: FakePool) -> None:
        self.pool = pool
        self.resized: list[tuple[int, int]] = []

    def storagePoolLookupByVolume(self) -> FakePool:  # noqa: N802
        return self.pool

    def resize(self, size: int, flags: int) -> int:
        self.resized.append((size, flags))
        return 0


class FakeRaw:
    def __init__(self, vol: FakeVol | None, others: list[FakeDom] | None = None) -> None:
        self.vol = vol
        self.others = others or []

    def listAllDomains(self, _flags: int) -> list[FakeDom]:  # noqa: N802
        return self.others

    def storageVolLookupByPath(self, _path: str) -> FakeVol:  # noqa: N802
        if self.vol is None:
            raise _err("brak woluminu")
        return self.vol


class FakeConn:
    def __init__(self, vol: FakeVol | None, others: list[FakeDom] | None = None) -> None:
        self.raw = FakeRaw(vol, others)


@pytest.fixture
def patched(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Atrapa maszyny pod lookup(), stan z pola atrapy, magazyn bez libvirt."""
    box: dict[str, Any] = {"created": [], "deleted": []}
    monkeypatch.setattr(disks, "lookup", lambda _conn, _uuid: box["dom"])
    monkeypatch.setattr(disks, "domain_state", lambda dom: dom.state_value)

    def create_disk(_conn: object, name: str, size_gib: int) -> str:
        path = f"/var/lib/libvirt/images/{name}-2.qcow2"
        box["created"].append((path, size_gib))
        return path

    monkeypatch.setattr(storage, "create_disk", create_disk)
    monkeypatch.setattr(storage, "delete_disk", lambda _c, path: box["deleted"].append(path))
    return box


def test_add_disk_to_shut_off_machine(patched: dict[str, Any]) -> None:
    dom = patched["dom"] = FakeDom(LINUX_XML, MachineState.SHUTOFF)
    assert disks.add_disk(FakeConn(None), "u", 30) is False
    assert patched["created"] == [("/var/lib/libvirt/images/Debian 13-2.qcow2", 30)]
    (xml, flags), = dom.attached
    assert flags == libvirt.VIR_DOMAIN_AFFECT_CONFIG and "dev='vdb' bus='virtio'" in xml


def test_add_disk_live_on_running_linux(patched: dict[str, Any]) -> None:
    dom = patched["dom"] = FakeDom(LINUX_XML, MachineState.RUNNING)
    assert disks.add_disk(FakeConn(None), "u", 10) is False   # widoczny od razu
    (_xml, flags), = dom.attached
    assert flags & libvirt.VIR_DOMAIN_AFFECT_LIVE and flags & libvirt.VIR_DOMAIN_AFFECT_CONFIG


def test_add_disk_live_failure_falls_back_to_config(patched: dict[str, Any]) -> None:
    dom = patched["dom"] = FakeDom(LINUX_XML, MachineState.RUNNING, live_fails=True)
    assert disks.add_disk(FakeConn(None), "u", 10) is True    # po ponownym uruchomieniu
    (_xml, flags), = dom.attached
    assert flags == libvirt.VIR_DOMAIN_AFFECT_CONFIG
    assert patched["deleted"] == []


def test_add_sata_disk_to_running_windows_needs_restart(patched: dict[str, Any]) -> None:
    dom = patched["dom"] = FakeDom(WINDOWS_XML, MachineState.RUNNING)
    assert disks.add_disk(FakeConn(None), "u", 10) is True
    (xml, flags), = dom.attached
    assert flags == libvirt.VIR_DOMAIN_AFFECT_CONFIG and "dev='sdc' bus='sata'" in xml


def test_add_disk_failure_removes_new_file(patched: dict[str, Any]) -> None:
    patched["dom"] = FakeDom(LINUX_XML, MachineState.SHUTOFF, attach_fails=True)
    with pytest.raises(MachineError):
        disks.add_disk(FakeConn(None), "u", 10)
    assert patched["deleted"] == [patched["created"][0][0]]


def test_add_disk_rejects_zero_size(patched: dict[str, Any]) -> None:
    patched["dom"] = FakeDom(LINUX_XML, MachineState.SHUTOFF)
    with pytest.raises(MachineError):
        disks.add_disk(FakeConn(None), "u", 0)
    assert patched["created"] == []


def test_grow_shut_off_uses_volume_without_shrink_flag(patched: dict[str, Any]) -> None:
    dom = patched["dom"] = FakeDom(LINUX_XML, MachineState.SHUTOFF)
    vol = FakeVol(FakePool(free=100 * GIB))
    disks.grow_disk(FakeConn(vol), "u", "vda", 40 * GIB)
    assert vol.resized == [(40 * GIB, 0)] and dom.block_resized == []


def test_grow_running_uses_block_resize(patched: dict[str, Any]) -> None:
    dom = patched["dom"] = FakeDom(LINUX_XML, MachineState.RUNNING)
    vol = FakeVol(FakePool(free=100 * GIB))
    disks.grow_disk(FakeConn(vol), "u", "vda", 40 * GIB)
    assert dom.block_resized == [40 * GIB] and vol.resized == []


@pytest.mark.parametrize("new_size", [20 * GIB, 10 * GIB])
def test_grow_never_shrinks(patched: dict[str, Any], new_size: int) -> None:
    patched["dom"] = FakeDom(LINUX_XML, MachineState.SHUTOFF, size=20 * GIB)
    vol = FakeVol(FakePool(free=100 * GIB))
    with pytest.raises(MachineError):
        disks.grow_disk(FakeConn(vol), "u", "vda", new_size)
    assert vol.resized == []


def test_grow_checks_free_space(patched: dict[str, Any]) -> None:
    patched["dom"] = FakeDom(LINUX_XML, MachineState.SHUTOFF, size=20 * GIB)
    vol = FakeVol(FakePool(free=5 * GIB))
    with pytest.raises(MachineError) as err:
        disks.grow_disk(FakeConn(vol), "u", "vda", 30 * GIB)
    assert err.value.problem is MachineProblem.NO_SPACE and vol.resized == []


def test_grow_unknown_disk_and_cdrom(patched: dict[str, Any]) -> None:
    patched["dom"] = FakeDom(LINUX_XML, MachineState.SHUTOFF)
    for target in ("vdz", "sda"):   # sda to napęd CD: nie powiększamy
        with pytest.raises(MachineError) as err:
            disks.grow_disk(FakeConn(FakeVol(FakePool(GIB))), "u", target, 40 * GIB)
        assert err.value.problem is MachineProblem.NOT_FOUND


def test_grow_file_outside_pool(patched: dict[str, Any]) -> None:
    patched["dom"] = FakeDom(LINUX_XML, MachineState.SHUTOFF)
    with pytest.raises(storage.DiskNotManaged):
        disks.grow_disk(FakeConn(None), "u", "vda", 40 * GIB)
    # Działająca maszyna powiększy go sama, bez magazynu.
    dom = patched["dom"] = FakeDom(LINUX_XML, MachineState.RUNNING)
    disks.grow_disk(FakeConn(None), "u", "vda", 40 * GIB)
    assert dom.block_resized == [40 * GIB]


def test_grow_room(patched: dict[str, Any]) -> None:
    patched["dom"] = FakeDom(LINUX_XML, MachineState.SHUTOFF, size=20 * GIB)
    room = disks.grow_room(FakeConn(FakeVol(FakePool(free=50 * GIB))), "u", "vda")
    assert room == disks.GrowRoom(20 * GIB, 50 * GIB, running=False, snapshots=2)
    assert disks.grow_room(FakeConn(None), "u", "vda").free_bytes is None


def test_machine_error_from_libvirt_is_wrapped() -> None:
    # call() zamienia błąd libvirt na MachineError, na którym polegają powyższe ścieżki.
    with pytest.raises(MachineError):
        machines.call("próba", lambda: (_ for _ in ()).throw(_err("x")))


# --- odłączanie dysku ----------------------------------------------------------

TWO_DISKS_XML = """<domain><devices>
<disk type='file' device='disk'><source file='/img/deb.qcow2'/><target dev='vda' bus='virtio'/></disk>
<disk type='file' device='disk'><source file='/img/dane.qcow2'/><target dev='vdb' bus='virtio'/></disk>
</devices></domain>"""


def test_removal_info(patched: dict[str, Any]) -> None:
    patched["dom"] = FakeDom(TWO_DISKS_XML, MachineState.SHUTOFF, snapshots=0)
    info = disks.removal_info(FakeConn(FakeVol(FakePool(GIB))), "u", "vdb")
    assert (info.path, info.system, info.running, info.managed) == ("/img/dane.qcow2", False, False, True)
    assert info.can_remove and info.can_delete_file
    system = disks.removal_info(FakeConn(FakeVol(FakePool(GIB))), "u", "vda")
    assert system.system and not system.can_remove


def test_file_kept_when_snapshots_other_machine_or_outside_pool(patched: dict[str, Any]) -> None:
    patched["dom"] = FakeDom(TWO_DISKS_XML, MachineState.SHUTOFF, snapshots=1)
    assert not disks.removal_info(FakeConn(FakeVol(FakePool(GIB))), "u", "vdb").can_delete_file
    patched["dom"] = FakeDom(TWO_DISKS_XML, MachineState.SHUTOFF, snapshots=0)
    other = FakeDom(TWO_DISKS_XML, MachineState.SHUTOFF, uuid="inna", name="Kopia")
    info = disks.removal_info(FakeConn(FakeVol(FakePool(GIB)), [other]), "u", "vdb")
    assert info.used_by == ("Kopia",) and not info.can_delete_file
    assert not disks.removal_info(FakeConn(None), "u", "vdb").can_delete_file


def test_remove_disk_keeps_file_by_default(patched: dict[str, Any]) -> None:
    dom = patched["dom"] = FakeDom(TWO_DISKS_XML, MachineState.SHUTOFF, snapshots=0)
    assert disks.remove_disk(FakeConn(FakeVol(FakePool(GIB))), "u", "vdb", delete_file=False) is False
    (xml, flags), = dom.detached
    assert "dane.qcow2" in xml and "vdb" in xml and flags == libvirt.VIR_DOMAIN_AFFECT_CONFIG
    assert patched["deleted"] == []


def test_remove_disk_with_file(patched: dict[str, Any]) -> None:
    dom = patched["dom"] = FakeDom(TWO_DISKS_XML, MachineState.SHUTOFF, snapshots=0)
    assert disks.remove_disk(FakeConn(FakeVol(FakePool(GIB))), "u", "vdb", delete_file=True) is True
    assert len(dom.detached) == 1 and patched["deleted"] == ["/img/dane.qcow2"]


@pytest.mark.parametrize(("target", "state", "snapshots", "delete"), [
    ("vdb", MachineState.RUNNING, 0, False),   # działająca maszyna
    ("vda", MachineState.SHUTOFF, 0, False),   # dysk systemowy
    ("vdb", MachineState.SHUTOFF, 1, True),    # plik potrzebny snapshotom
])
def test_remove_disk_refuses(patched: dict[str, Any], target: str, state: MachineState,
                             snapshots: int, delete: bool) -> None:
    dom = patched["dom"] = FakeDom(TWO_DISKS_XML, state, snapshots=snapshots)
    with pytest.raises(MachineError):
        disks.remove_disk(FakeConn(FakeVol(FakePool(GIB))), "u", target, delete_file=delete)
    assert dom.detached == [] and patched["deleted"] == []
