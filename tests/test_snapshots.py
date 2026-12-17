"""Testy snapshotów na sterowniku testowym (zapis tylko w pamięci, bez plików)."""

from __future__ import annotations

import time
import uuid as uuidlib
from collections.abc import Iterator
from datetime import datetime

import pytest

from kvimo.core import machines, snapshots
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, MachineProblem, MachineState


def test_clean_name() -> None:
    assert snapshots.clean_name("  przed/aktualizacją\n ") == "przed/aktualizacją"
    assert snapshots.clean_name("x" * 100) == "x" * snapshots.MAX_NAME
    assert snapshots.clean_name("   ") == ""


def test_default_name() -> None:
    assert snapshots.default_name(datetime(2026, 12, 17, 20, 5)) == "Snapshot 17.12.2026 20:05"


@pytest.mark.parametrize(("title", "expected"), [
    ("na żywo", "na-zywo"),
    ("Przed aktualizacją ŁÓDŹ", "Przed-aktualizacja-LODZ"),
    ("Snapshot 17.12.2026 20:05", "Snapshot-17.12.2026-20-05"),
    ("2026 przed", "s-2026-przed"),
    ("!!!", "s"),
    ("日本", "s"),
])
def test_snapshot_id_is_qemu_safe(title: str, expected: str) -> None:
    import re
    sid = snapshots.snapshot_id(title)
    assert sid == expected
    # Reguła QEMU dla identyfikatorów: litera na początku, potem litery, cyfry, - . _
    assert re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]*", sid)


libvirt = pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")


@pytest.fixture
def conn() -> Iterator[LibvirtConnection]:
    with LibvirtConnection.open("test:///default") as c:
        yield c


@pytest.fixture
def vm(conn: LibvirtConnection) -> Iterator[str]:
    name = f"kvimo-test-{uuidlib.uuid4().hex[:8]}"
    xml = (f"<domain type='test'><name>{name}</name><memory unit='MiB'>256</memory>"
           "<vcpu>1</vcpu><os><type>hvm</type></os></domain>")
    uuid = conn.raw.defineXML(xml).UUIDString()
    yield uuid
    try:
        dom = conn.raw.lookupByUUIDString(uuid)
    except libvirt.libvirtError:
        return
    if dom.isActive():
        dom.destroy()
    dom.undefineFlags(libvirt.VIR_DOMAIN_UNDEFINE_SNAPSHOTS_METADATA)


def test_create_list_revert_delete(conn: LibvirtConnection, vm: str) -> None:
    assert snapshots.list_snapshots(conn, vm) == []
    snapshots.create_snapshot(conn, vm, "Czysta instalacja", "po instalacji <systemu>")
    machines.start(conn, vm)
    time.sleep(1.1)   # creationTime ma rozdzielczość sekundy; kolejność musi być jednoznaczna
    snapshots.create_snapshot(conn, vm, "Działająca")

    items = snapshots.list_snapshots(conn, vm)
    assert [s.name for s in items] == ["Działająca", "Czysta instalacja"]
    assert [s.id for s in items] == ["Dzialajaca", "Czysta-instalacja"]
    assert items[0].with_memory and items[0].current
    assert not items[1].with_memory and not items[1].current
    assert items[1].description == "po instalacji <systemu>"

    # Przywrócenie snapshotu wyłączonej maszyny wyłącza maszynę.
    snapshots.revert(conn, vm, "Czysta-instalacja")
    assert machines.get_machine(conn, vm).state is MachineState.SHUTOFF
    # Przywrócenie snapshotu z pamięcią: maszyna znów działa.
    snapshots.revert(conn, vm, "Dzialajaca")
    assert machines.get_machine(conn, vm).state is MachineState.RUNNING

    snapshots.delete_snapshot(conn, vm, "Czysta-instalacja")
    assert [s.name for s in snapshots.list_snapshots(conn, vm)] == ["Działająca"]


def test_duplicate_name_is_refused(conn: LibvirtConnection, vm: str) -> None:
    snapshots.create_snapshot(conn, vm, "A")
    with pytest.raises(MachineError) as info:
        snapshots.create_snapshot(conn, vm, "a")
    assert info.value.problem is MachineProblem.ALREADY_EXISTS


def test_names_with_same_id_get_suffix(conn: LibvirtConnection, vm: str) -> None:
    assert snapshots.create_snapshot(conn, vm, "Łąka") == "Laka"
    assert snapshots.create_snapshot(conn, vm, "Laka!") == "Laka-2"
    assert {s.name for s in snapshots.list_snapshots(conn, vm)} == {"Łąka", "Laka!"}


def test_foreign_snapshot_shown_as_is(conn: LibvirtConnection, vm: str) -> None:
    dom = conn.raw.lookupByUUIDString(vm)
    dom.snapshotCreateXML("<domainsnapshot><name>virt-manager-1</name>"
                          "<description>Zrobiony gdzie indziej</description></domainsnapshot>", 0)
    [snap] = snapshots.list_snapshots(conn, vm)
    assert (snap.id, snap.name, snap.description) == (
        "virt-manager-1", "virt-manager-1", "Zrobiony gdzie indziej")


def test_empty_name_gets_default(conn: LibvirtConnection, vm: str) -> None:
    snap_id = snapshots.create_snapshot(conn, vm, "  ")
    [snap] = snapshots.list_snapshots(conn, vm)
    assert snap.id == snap_id and snap_id.startswith("Snapshot-")
    assert snap.name.startswith("Snapshot ")


def test_missing_snapshot_reports_not_found(conn: LibvirtConnection, vm: str) -> None:
    with pytest.raises(MachineError) as info:
        snapshots.revert(conn, vm, "nie-ma")
    assert info.value.problem is MachineProblem.NOT_FOUND
