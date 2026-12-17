"""Pomocnik instalatora Windows: rozpoznawanie ekranu "Press any key" i warunek uruchomienia.

Obrazy w tests/data/boot to prawdziwe zrzuty z maszyny z płytą Windows 11
i OVMF z Debiana 13 (QEMU 10.0).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QApplication

from kvimo.core import machines
from kvimo.core.machines import DiskInfo, MachineDetails, MachineInfo, MachineState
from kvimo.ui.boot_helper import is_cd_prompt

DATA = Path(__file__).parent / "data" / "boot"


@pytest.mark.parametrize(("name", "prompt"), [
    ("press-any-key.png", True),
    ("firmware-start.png", False),       # 640x480, firmware jeszcze startuje
    ("logo.png", False),                 # logo TianoCore (start firmware albo Windows)
    ("no-bootable-device.png", False),   # komunikat + błąd firmware: klawisz otworzyłby menu
    ("windows-setup.png", False),        # instalator już działa: nie wolno nic naciskać
])
def test_is_cd_prompt(app: QApplication, name: str, prompt: bool) -> None:
    image = QImage(str(DATA / name))
    assert not image.isNull()
    assert is_cd_prompt(image) is prompt


def _details(os_id: str | None, disks: tuple[DiskInfo, ...]) -> MachineDetails:
    return MachineDetails(MachineInfo("u", "m", MachineState.SHUTOFF, 2, 4096), disks, (),
                          True, False, os_id)


WIN = "http://microsoft.com/win/11"
EMPTY = DiskInfo("sda", "disk", "/p/w.qcow2", 80 * 1024 ** 3, 200 * 1024)
INSTALLED = DiskInfo("sda", "disk", "/p/w.qcow2", 80 * 1024 ** 3, 25 * 1024 ** 3)
CD = DiskInfo("sdb", "cdrom", "/p/win.iso", None)
NO_CD = DiskInfo("sdb", "cdrom", "", None)


@pytest.mark.parametrize(("os_id", "disks", "pending"), [
    (WIN, (EMPTY, CD), True),
    (WIN, (INSTALLED, CD), False),        # Windows już zainstalowany
    (WIN, (EMPTY, NO_CD), False),         # brak płyty
    ("http://libosinfo.org/linux/2022", (EMPTY, CD), False),   # Linux nie pyta o klawisz
    (WIN, (DiskInfo("sda", "disk", "/p/w.qcow2", None, None), CD), False),   # nieznany rozmiar
])
def test_installer_pending(os_id: str, disks: tuple, pending: bool) -> None:
    assert machines.installer_pending(_details(os_id, disks)) is pending
