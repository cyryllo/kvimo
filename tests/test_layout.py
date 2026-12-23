"""Nowy układ panelu maszyny: widok Szczegóły i okno ustawień (jak w VirtualBoxie)."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from kvimo.core.builder import HostResources
from kvimo.core.machines import DiskInfo, MachineDetails, MachineInfo, MachineState, NetworkKind, NicInfo
from kvimo.core.shares import Share, ShareStatus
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
    assert "snapshots" not in s          # snapshoty mają własny widok, nie ramkę w Szczegółach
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


def test_summary_one_column_when_narrow(app: QApplication) -> None:
    from kvimo.ui.vm_summary import SummaryView

    view = SummaryView()
    view.resize(1400, 800)
    view.show()
    app.processEvents()
    grid = view._grid
    assert grid.getItemPosition(grid.indexOf(view.sections["system"]))[:2] == (1, 0)
    assert grid.getItemPosition(grid.indexOf(view.sections["storage"]))[:2] == (2, 1)
    view.resize(700, 800)
    app.processEvents()
    assert grid.getItemPosition(grid.indexOf(view.sections["storage"]))[:2] == (4, 0)
    assert all(grid.getItemPosition(grid.indexOf(w))[1] == 0
               for w in [view._preview, *view.sections.values()])
    view.resize(1400, 800)
    app.processEvents()
    assert grid.getItemPosition(grid.indexOf(view.sections["storage"]))[:2] == (2, 1)



def test_shares_hint_follows_system(app: QApplication) -> None:
    # Foldery bywają wczytane przed szczegółami maszyny; podpowiedź ma się poprawić
    # na Windows, gdy szczegóły przyjdą.
    from kvimo.ui.vm_details import VmDetails

    d = VmDetails()
    win = MachineDetails(MachineInfo("w", "Windows 11", MachineState.SHUTOFF, 4, 8192), (), (),
                         True, False, "http://microsoft.com/win/11", graphics=("spice",))
    d.set_info(win.info)
    d.set_shares("w", [ShareStatus(Share("/home/jan/Pobrane", "Pobrane", False), False)], False)
    assert "mount -t virtiofs" in d.shares_tab.hint.text()
    d.set_details(win)
    assert "WinFsp" in d.shares_tab.hint.text() and "„Pobrane”" in d.shares_tab.hint.text()


def test_wheel_does_not_switch_tabs(app: QApplication) -> None:
    from PyQt6.QtCore import QPoint, QPointF, Qt
    from PyQt6.QtGui import QWheelEvent
    from PyQt6.QtWidgets import QTabWidget

    from kvimo.ui.vm_details import VmDetails

    def wheel(tabs: QTabWidget, target: object) -> int:
        for _ in range(3):
            app.sendEvent(target, QWheelEvent(
                QPointF(10, 10), QPointF(10, 10), QPoint(), QPoint(0, -120),
                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase, False))
        return tabs.currentIndex()

    details = VmDetails()
    details.show()
    assert wheel(details.tabs, details.tabs.tabBar()) == 0
    assert wheel(details.tabs, details.summary.viewport()) == 0   # także na końcu przewijania
    details.tabs.setCurrentIndex(1)                               # kliknięcie działa dalej
    assert details.tabs.currentIndex() == 1


def test_wheel_does_not_change_values(app: QApplication) -> None:
    """Nieprzyjęte zdarzenie Qt oddaje rodzicowi, więc przewija się strona.

    Samego przewijania test nie sprawdza: Qt przekazuje dalej tylko zdarzenia z prawdziwej
    myszy (sprawdzone ręcznie na Xvfb z XTEST).
    """
    from PyQt6.QtCore import QPoint, QPointF, Qt
    from PyQt6.QtGui import QWheelEvent
    from PyQt6.QtWidgets import QComboBox, QSpinBox

    from kvimo.core.builder import SliderLimits
    from kvimo.ui.widgets import ZoneSlider, ignore_wheel

    slider = ZoneSlider("Pamięć", str)
    slider.set_limits(SliderLimits((4, 8, 12), 4, 12, 8, 8))
    combo, spin = QComboBox(), QSpinBox()
    combo.addItems(["a", "b", "c"])
    combo.setCurrentIndex(1)
    spin.setValue(5)
    ignore_wheel(combo)
    ignore_wheel(spin)
    for w in (slider.slider, combo, spin):
        event = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, -120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                            Qt.ScrollPhase.NoScrollPhase, False)
        app.sendEvent(w, event)
        assert not event.isAccepted(), type(w).__name__
    assert (slider.value(), combo.currentIndex(), spin.value()) == (8, 1, 5)
