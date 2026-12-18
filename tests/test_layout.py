"""Nowy układ panelu maszyny: widok Szczegóły i okno ustawień (jak w VirtualBoxie)."""

from __future__ import annotations

from datetime import datetime

from PyQt6.QtWidgets import QApplication

from kvimo.core.builder import HostResources
from kvimo.core.machines import DiskInfo, MachineDetails, MachineInfo, MachineState, NetworkKind, NicInfo
from kvimo.core.shares import Share, ShareStatus
from kvimo.core.snapshots import SnapshotInfo
from kvimo.ui.vm_summary import os_name

GIB = 1024 ** 3


def _details(state: MachineState = MachineState.SHUTOFF, uuid: str = "u1") -> MachineDetails:
    return MachineDetails(
        MachineInfo(uuid, "Debian", state, 4, 4096),
        (DiskInfo("vda", "disk", "/pool/d.qcow2", 20 * GIB, 7 * GIB),),
        (NicInfo(NetworkKind.NAT, "default", "52:54:00:00:00:01"),),
        True, False, "http://debian.org/debian/13", graphics=("spice",))


def test_os_name() -> None:
    assert os_name("http://debian.org/debian/13") == "Debian 13"
    assert os_name("http://microsoft.com/win/11") == "Windows 11"
    assert os_name("http://libosinfo.org/linux/2022") == "Linux"
    assert os_name(None) == "nieznany"


def test_summary_shows_parameters(app: QApplication) -> None:
    from kvimo.ui.vm_details import VmDetails

    d = VmDetails()
    details = _details()
    d.set_info(details.info)
    d.set_details(details)
    s = d.summary.sections
    assert "Debian 13" in s["general"].values()
    assert s["system"].values()[:3] == ["4 rdzenie", "4 GB", "UEFI"]
    assert s["storage"].values()[0].startswith("20 GB")
    assert "Jak przez router (NAT) (default)" in s["network"].values()

    d.set_drives("u1", [type("D", (), {"target": "sda", "path": "/iso/debian.iso"})()])
    assert s["storage"].values()[-1] == "debian.iso"
    d.set_addresses("u1", ["192.168.122.10"])
    assert "192.168.122.10" in s["network"].values()
    d.set_shares("u1", [ShareStatus(Share("/home/jan/Pobrane", "Pobrane", True), False)], False)
    assert s["shares"].values() == ["/home/jan/Pobrane (tylko do odczytu)"]
    d.set_snapshots("u1", [SnapshotInfo("a", "Przed aktualizacją", "", datetime(2026, 12, 1, 10, 0),
                                        False, True)])
    assert s["snapshots"].values()[0] == "1"
    # Druga maszyna: wiersze się podmieniają, nie dokładają (bez nakładania napisów).
    other = _details(uuid="u2")
    d.set_info(other.info)
    d.set_details(other)
    assert len(s["system"].rows) == 3


def test_change_opens_settings_on_page(app: QApplication) -> None:
    from kvimo.ui.vm_details import VmDetails

    d = VmDetails()
    details = _details()
    d.set_info(details.info)
    d.set_details(details)
    shown = []
    d.network_shown.connect(lambda: shown.append("network"))
    d.summary.sections["network"].button.click()
    assert d.settings_dialog.isVisible() and d.settings_dialog.current_key() == "network"
    assert shown == ["network"] and d.network_visible()
    # "Pokaż…" przy snapshotach przechodzi do widoku Snapshoty, nie do ustawień.
    d.summary.sections["snapshots"].button.click()
    assert d.tabs.currentWidget() is d.snapshots_tab
    d.summary.sections["general"].button.click()          # Ogólne: zmiana nazwy
    assert d.settings_dialog.current_key() == "general"
    d.settings_dialog.close()


def test_system_page_saves_only_changes(app: QApplication) -> None:
    from kvimo.ui.machine_settings import SystemPage

    page = SystemPage()
    saved = []
    page.save_requested.connect(lambda c, m: saved.append((c, m)))
    page.set_details(_details())
    page.set_host(HostResources(cpus=16, memory_mib=32 * 1024, free_disk_bytes=500 * GIB))
    assert page.cpu.value() == 4 and page.ram.value() == 4
    assert not page.save.isEnabled()                 # nic nie ruszono
    page.cpu.set_value(6)
    page.cpu.changed.emit(6)
    assert page.save.isEnabled()
    page.save.click()
    assert saved == [(6, 4096)]                      # pamięci nie ruszano: zostaje dokładna

    running = SystemPage()
    running.set_host(HostResources(cpus=16, memory_mib=32 * 1024, free_disk_bytes=0))
    running.set_details(_details(MachineState.RUNNING))
    assert not running.cpu.isEnabled() and "Wyłącz maszynę" in running.state_note.text()
