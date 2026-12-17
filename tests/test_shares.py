"""Wspólne foldery: XML maszyny, nazwy, zabronione katalogi i zapis na sterowniku testowym."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from kvimo.core import shares
from kvimo.core.shares import Share, ShareProblem

BASE = """<domain type='kvm'><name>x</name>
<metadata><libosinfo:libosinfo xmlns:libosinfo="http://libosinfo.org/xmlns/libvirt/domain/1.0">
<libosinfo:os id="http://libosinfo.org/linux/2022"/></libosinfo:libosinfo></metadata>
<memory unit='KiB'>1048576</memory><currentMemory unit='KiB'>1048576</currentMemory>
<os><type>hvm</type></os><devices/></domain>"""


def test_with_share_adds_shared_memory_and_keeps_metadata() -> None:
    xml = shares.with_share(BASE, Share("/home/jan/Pobrane", "Pobrane", False))
    assert shares.has_shared_memory(xml)
    assert "memfd" in xml
    assert 'xmlns:libosinfo="http://libosinfo.org/xmlns/libvirt/domain/1.0"' in xml
    assert shares.parse_shares(xml) == [Share("/home/jan/Pobrane", "Pobrane", False)]
    xml2 = shares.with_share(xml, Share("/srv/dane", "dane", True))
    assert xml2.count("<memoryBacking>") == 1
    assert [s.tag for s in shares.parse_shares(xml2)] == ["Pobrane", "dane"]
    assert shares.parse_shares(shares.without_share(xml2, "Pobrane")) == [Share("/srv/dane", "dane", True)]


def test_existing_memory_backing_is_extended() -> None:
    xml = BASE.replace("<os>", "<memoryBacking><locked/></memoryBacking><os>")
    out = shares.with_share(xml, Share("/x", "x", False))
    assert "<locked />" in out or "<locked/>" in out
    assert shares.has_shared_memory(out)


@pytest.mark.parametrize(("path", "taken", "tag"), [
    ("/home/jan/Dokumenty/projekty", set(), "projekty"),
    ("/home/jan/Zdjęcia z wakacji", set(), "Zdjecia-z-wakacji"),
    ("/home/jan/Pobrane", {"Pobrane"}, "Pobrane-2"),
    ("/home/jan/" + "a" * 60, set(), "a" * 33),
])
def test_make_tag(path: str, taken: set[str], tag: str) -> None:
    assert shares.make_tag(path, taken) == tag
    assert len(tag) <= shares.MAX_TAG


def test_check_path(tmp_path: Path) -> None:
    assert shares.check_path(str(tmp_path)) == os.path.realpath(tmp_path)
    with pytest.raises(ShareProblem) as info:
        shares.check_path("/etc")
    assert info.value.reason == "system"
    with pytest.raises(ShareProblem) as info:
        shares.check_path(str(tmp_path / "nie-ma"))
    assert info.value.reason == "missing"


libvirt = pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")


def test_add_and_remove_on_test_driver(tmp_path: Path) -> None:
    from kvimo.core.connection import LibvirtConnection
    with LibvirtConnection.open("test:///default") as conn:
        xml = ("<domain type='test'><name>kvimo-test-shares</name><memory unit='MiB'>256</memory>"
               "<vcpu>1</vcpu><os><type>hvm</type></os></domain>")
        uuid = conn.raw.defineXML(xml).UUIDString()
        try:
            assert shares.add_share(conn, uuid, str(tmp_path)) is False   # wyłączona: od razu
            [status] = shares.share_status(conn, uuid)
            assert status.share.source == str(tmp_path) and not status.pending
            with pytest.raises(ShareProblem):
                shares.add_share(conn, uuid, str(tmp_path))                 # drugi raz ten sam
            assert shares.remove_share(conn, uuid, status.share.tag) is False
            assert shares.list_shares(conn, uuid) == []
        finally:
            conn.raw.lookupByUUIDString(uuid).undefine()
