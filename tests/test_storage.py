"""Testy magazynu dysków na sterowniku testowym (magazyn "default-pool", bez prawdziwych plików)."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest

from kvimo.core import storage
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, MachineProblem
from kvimo.core.storage import PoolStatus

TEST_POOL = "default-pool"

# --- bez libvirt -------------------------------------------------------------


@pytest.mark.parametrize(("name", "expected"), [
    ("Debian 13", "Debian-13"),
    ("../etc/passwd", "etc-passwd"),
    ("Windows_11.x", "Windows_11.x"),
    ("...", "maszyna"),
])
def test_safe_file_base(name: str, expected: str) -> None:
    assert storage.safe_file_base(name) == expected


def test_service_can_read(tmp_path: Path) -> None:
    f = tmp_path / "a.iso"
    f.write_bytes(b"x")
    f.chmod(0o644)
    for parent in [tmp_path, *tmp_path.parents]:
        if parent == Path("/"):
            break
    # Katalog bez prawa przejścia dla innych (jak domowy z prawami 700) blokuje dostęp.
    tmp_path.chmod(0o700)
    assert not storage.service_can_read(str(f))
    tmp_path.chmod(0o755)
    expected = all(p.stat().st_mode & stat.S_IXOTH for p in tmp_path.parents)
    assert storage.service_can_read(str(f)) == expected
    f.chmod(0o600)
    assert not storage.service_can_read(str(f))


# --- sterownik testowy -------------------------------------------------------

pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")


@pytest.fixture
def conn() -> Iterator[LibvirtConnection]:
    with LibvirtConnection.open("test:///default") as c:
        yield c


def test_pool_info(conn: LibvirtConnection) -> None:
    info = storage.pool_info(conn, TEST_POOL)
    assert info.status is PoolStatus.READY
    assert info.free_bytes > 0
    assert storage.pool_info(conn, "kvimo-test-nie-ma").status is PoolStatus.MISSING


def test_prepare_pool_creates_and_starts(conn: LibvirtConnection) -> None:
    name = "kvimo-test-pool"
    try:
        storage.prepare_pool(conn, name, "/kvimo-test-pool")
        assert storage.pool_info(conn, name).status is PoolStatus.READY
        storage.prepare_pool(conn, name, "/kvimo-test-pool")  # drugi raz nic nie psuje
    finally:
        pool = conn.raw.storagePoolLookupByName(name)
        if pool.isActive():
            pool.destroy()
        pool.undefine()


def test_create_and_delete_disk(conn: LibvirtConnection) -> None:
    path = storage.create_disk(conn, "kvimo-test disk", 1, pool_name=TEST_POOL)
    assert path.endswith("kvimo-test-disk.qcow2")
    # Druga maszyna o tej samej nazwie dostaje osobny plik.
    path2 = storage.create_disk(conn, "kvimo-test disk", 1, pool_name=TEST_POOL)
    assert path2.endswith("kvimo-test-disk-2.qcow2")
    storage.delete_disk(conn, path)
    storage.delete_disk(conn, path2)
    with pytest.raises(storage.DiskNotManaged):
        storage.delete_disk(conn, path)


def test_create_disk_larger_than_free_space(conn: LibvirtConnection) -> None:
    free = storage.pool_info(conn, TEST_POOL).free_bytes
    with pytest.raises(MachineError) as info:
        storage.create_disk(conn, "kvimo-test-big", free // storage.GIB + 10, pool_name=TEST_POOL)
    assert info.value.problem is MachineProblem.NO_SPACE


def test_disk_outside_pool_is_not_deleted(conn: LibvirtConnection) -> None:
    with pytest.raises(storage.DiskNotManaged):
        storage.delete_disk(conn, "/home/ktos/dysk.qcow2")


# --- kopiowanie ISO: sterownik testowy nie obsługuje virStorageVolUpload, ---
# --- więc magazyn, plik i strumień są udawane. Prawdziwe QEMU sprawdzone ręcznie. ---

class _FakeVol:
    def __init__(self, pool: "_FakePool", name: str, capacity: int) -> None:
        self.pool, self._name, self.capacity, self.data = pool, name, capacity, bytearray()

    def name(self) -> str: return self._name  # noqa: E704
    def path(self) -> str: return f"/pool/{self._name}"  # noqa: E704
    def info(self) -> list[int]: return [0, self.capacity, len(self.data)]  # noqa: E704
    def upload(self, stream: "_FakeStream", offset: int, length: int, flags: int) -> int:
        stream.target = self
        return 0

    def delete(self, flags: int) -> int:
        del self.pool.vols[self._name]
        return 0


class _FakePool:
    def __init__(self) -> None:
        self.vols: dict[str, _FakeVol] = {}

    def isActive(self) -> int: return 1  # noqa: N802, E704
    def info(self) -> list[int]: return [2, 10 * storage.GIB, 0, 10 * storage.GIB]  # noqa: E704
    def listAllVolumes(self, flags: int) -> list[_FakeVol]: return list(self.vols.values())  # noqa: N802, E704

    def storageVolLookupByName(self, name: str) -> _FakeVol:  # noqa: N802
        import libvirt
        if name not in self.vols:
            raise libvirt.libvirtError("no vol")
        return self.vols[name]

    def createXML(self, xml: str, flags: int) -> _FakeVol:  # noqa: N802
        import xml.etree.ElementTree as ET
        root = ET.fromstring(xml)
        vol = _FakeVol(self, root.findtext("name"), int(root.findtext("capacity")))
        self.vols[vol.name()] = vol
        return vol


class _FakeStream:
    target: _FakeVol | None = None
    aborted = False

    def send(self, data: bytes) -> int:
        chunk = data[:1000]  # oddaje mniej, niż dostał: kod musi dosyłać resztę
        self.target.data.extend(chunk)
        return len(chunk)

    def finish(self) -> int: return 0  # noqa: E704

    def abort(self) -> int:
        self.aborted = True
        return 0


@pytest.fixture
def fake_pool(monkeypatch: pytest.MonkeyPatch) -> tuple[LibvirtConnection, _FakePool]:
    pool = _FakePool()
    raw = type("Raw", (), {"newStream": lambda self, flags: _FakeStream()})()
    monkeypatch.setattr(storage, "_active_pool", lambda conn, name: pool)
    return LibvirtConnection(raw, None), pool


def test_copy_iso_to_pool(fake_pool, tmp_path: Path) -> None:  # noqa: ANN001
    conn, pool = fake_pool
    iso = tmp_path / "kvimo-test.iso"
    content = os.urandom(3 * 1024 * 1024 + 123)
    iso.write_bytes(content)
    seen: list[tuple[int, int]] = []
    path = storage.copy_iso_to_pool(conn, str(iso), progress=lambda d, t: seen.append((d, t)))
    assert path == "/pool/kvimo-test.iso"
    assert bytes(pool.vols["kvimo-test.iso"].data) == content
    assert seen[-1] == (len(content), len(content))
    # Ten sam plik drugi raz: bez kopiowania, ta sama ścieżka.
    assert storage.copy_iso_to_pool(conn, str(iso)) == path
    assert len(pool.vols) == 1


def test_cancelled_copy_leaves_nothing(fake_pool, tmp_path: Path) -> None:  # noqa: ANN001
    conn, pool = fake_pool
    iso = tmp_path / "kvimo-test-cancel.iso"
    iso.write_bytes(b"\0" * 1024)
    with pytest.raises(InterruptedError):
        storage.copy_iso_to_pool(conn, str(iso), cancelled=lambda: True)
    assert pool.vols == {}
