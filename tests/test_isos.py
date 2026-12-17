"""Biblioteka obrazów i napędy CD/DVD: XML napędów, wolna nazwa napędu, karta w oknie.

Zmiana płyty na żywo, dodawanie/usuwanie napędu i ochrona używanych obrazów
sprawdzone na QEMU 10.0 (sterownik testowy nie obsługuje tych wywołań).
"""

from __future__ import annotations

import pytest
from PyQt6.QtWidgets import QApplication, QPushButton

from kvimo.core import isos

XML = """<domain><devices>
<disk type='file' device='disk'><source file='/p/d.qcow2'/><target dev='vda' bus='virtio'/></disk>
<disk type='file' device='cdrom'><source file='/p/win.iso'/><target dev='sdb' bus='sata'/></disk>
<disk type='file' device='cdrom'><target dev='sdc' bus='sata'/></disk>
</devices></domain>"""


def test_cd_sources() -> None:
    assert isos._cd_sources(XML) == [isos.CdDrive("sdb", "sata", "/p/win.iso"),
                                     isos.CdDrive("sdc", "sata", "")]


def test_cdrom_xml() -> None:
    assert "<source file='/p/x&apos;s.iso'/>" in isos.cdrom_xml("sdb", "sata", "/p/x's.iso")
    assert "<source" not in isos.cdrom_xml("sdb", "sata", "")     # pusty napęd


def test_free_target() -> None:
    assert isos._free_target({"sdb", "vda"}) == "sda"
    assert isos._free_target({"sda", "sdb"}) == "sdc"


def test_cd_card(app: QApplication) -> None:
    from kvimo.ui.iso_library import CdDrivesCard
    card = CdDrivesCard()
    asked: list[str] = []
    card.change_requested.connect(asked.append)
    card.set_drives([isos.CdDrive("sdb", "sata", "/p/win.iso"), isos.CdDrive("sdc", "sata", "")])
    texts = [b.text() for b in card.findChildren(QPushButton)]
    assert "Zmień płytę…" in texts and "Włóż płytę…" in texts and "Wysuń" in texts
    next(b for b in card.findChildren(QPushButton) if b.text() == "Włóż płytę…").click()
    assert asked == ["sdc"]


libvirt = pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")


def test_list_images_without_pool() -> None:
    from kvimo.core.connection import LibvirtConnection
    with LibvirtConnection.open("test:///default") as conn:
        assert isos.list_images(conn, "kvimo-test-nie-ma") == []
