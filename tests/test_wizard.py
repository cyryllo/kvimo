"""Test kreatora nowej maszyny na sterowniku testowym (bez prawdziwych maszyn i plików)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication

from kvimo.core import builder, storage
from kvimo.core.builder import HostResources
from kvimo.ui.main_window import MainWindow
from tests.test_main_window import wait_until

libvirt = pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")
GIB = 1024 ** 3


@pytest.fixture
def window(app: QApplication) -> Iterator[MainWindow]:
    w = MainWindow(uri="test:///default")
    w.show()
    assert wait_until(app, lambda: w.connection is not None and w.machine_list.count() > 0)
    yield w
    w.close()


def _wizard(app: QApplication, window: MainWindow, host: HostResources,
            monkeypatch: pytest.MonkeyPatch):  # noqa: ANN202
    from kvimo.ui.wizard_new_vm import NewMachineWizard
    monkeypatch.setattr(builder, "host_resources", lambda conn, pool_name="default": host)
    wizard = NewMachineWizard(window)
    wizard.show()
    assert wait_until(app, lambda: wizard.host is not None)
    return wizard


def test_wizard_creates_machine(app: QApplication, window: MainWindow, tmp_path: Path,
                                monkeypatch: pytest.MonkeyPatch,
                                shown_errors: list[tuple[str, str]]) -> None:
    host = HostResources(cpus=12, memory_mib=32 * 1024, free_disk_bytes=410 * GIB)
    nvram: list[str] = []

    def fake_nvram(conn, name, template, pool_name="default"):  # noqa: ANN001, ANN202
        # Sterownik testowy nie umie wgrywać plików: NVRAM udajemy zwykłym dyskiem.
        path = storage.create_disk(conn, f"{name}-nvram", 1, pool_name=pool_name)
        nvram.append(path)
        return path

    monkeypatch.setattr(storage, "create_nvram", fake_nvram)
    # Katalog tymczasowy pytest ma prawa 700, więc kreator chciałby kopiować ISO,
    # a sterownik testowy nie umie wgrywać plików.
    monkeypatch.setattr(builder, "iso_needs_copy", lambda path: False)
    wizard = _wizard(app, window, host, monkeypatch)

    # Krok 1: Windows 11, nazwa proponowana z systemu.
    win11 = [b for b in wizard._profiles.buttons() if b.property("profile") == "windows11"][0]
    win11.click()
    assert wizard.name_edit.text() == "Windows 11"
    assert wizard.b_next.isEnabled()
    wizard.b_next.click()

    # Krok 2: plik ISO.
    assert not wizard.b_next.isEnabled()
    iso = tmp_path / "Win11_24H2_Polish_x64.iso"
    iso.write_bytes(b"x")
    wizard.set_iso(str(iso))
    assert "bez kopiowania" in wizard.iso_note.text()
    wizard.b_next.click()

    # Krok 3: propozycja jak w makiecie i blokada strefy zabronionej.
    assert (wizard.cpu.value(), wizard.ram.value(), wizard.disk.value()) == (4, 8, 80)
    wizard.cpu.slider.setValue(11)          # 12 rdzeni: zablokowane
    assert wizard.cpu.value() == 10
    wizard.disk.slider.setValue(5)          # 500 GB przy 410 wolnych: zablokowane
    assert wizard.disk.value() == 320
    wizard.disk.set_value(80)
    wizard.lock.setChecked(True)
    wizard.b_next.click()

    # Krok 4: podsumowanie i utworzenie (bez uruchamiania).
    assert wizard.b_next.text() == "Utwórz maszynę"
    wizard.start_box.setChecked(False)
    wizard.b_next.click()
    assert wait_until(app, lambda: bool(wizard.created_uuid) or bool(shown_errors), timeout=10)
    assert not shown_errors
    uuid = wizard.created_uuid
    try:
        dom = window.connection.raw.lookupByUUIDString(uuid)
        assert dom.name() == "Windows 11"
        assert dom.info()[3] == 10                     # vCPU
        assert dom.maxMemory() == 8 * 1024 * 1024      # KiB
        assert "<locked/>" in dom.XMLDesc(0)
        assert wait_until(app, lambda: window.machine_list.info(uuid) is not None)
    finally:
        from kvimo.core import machines
        disks = [d.path for d in machines.get_details(window.connection, uuid).disks
                 if d.device == "disk"]
        machines.delete(window.connection, uuid)
        for path in disks + nvram:
            storage.delete_disk(window.connection, path)


def test_wizard_blocks_too_small_host(app: QApplication, window: MainWindow, tmp_path: Path,
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    host = HostResources(cpus=2, memory_mib=6 * 1024, free_disk_bytes=30 * GIB)
    wizard = _wizard(app, window, host, monkeypatch)
    [b for b in wizard._profiles.buttons() if b.property("profile") == "windows11"][0].click()
    wizard.b_next.click()
    iso = tmp_path / "x.iso"
    iso.write_bytes(b"x")
    wizard.set_iso(str(iso))
    wizard.b_next.click()
    assert not wizard.b_next.isEnabled()
    assert "za mało pamięci" in wizard.res_error.text()
    wizard.reject()


def test_taken_name_is_refused(app: QApplication, window: MainWindow,
                               monkeypatch: pytest.MonkeyPatch) -> None:
    host = HostResources(cpus=8, memory_mib=16 * 1024, free_disk_bytes=100 * GIB)
    wizard = _wizard(app, window, host, monkeypatch)
    wizard.name_edit.setText("test")       # wbudowana maszyna sterownika testowego
    wizard._on_name_edited("test")
    assert not wizard.b_next.isEnabled()
    assert wizard.name_error.text() == "Maszyna o tej nazwie już jest."
    wizard.reject()


def test_drivers_box_only_for_windows(app: QApplication, window: MainWindow, tmp_path: Path,
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    host = HostResources(cpus=8, memory_mib=16 * 1024, free_disk_bytes=200 * GIB)
    monkeypatch.setattr(builder, "find_virtio_win", lambda conn=None: "")
    wizard = _wizard(app, window, host, monkeypatch)
    wizard.b_next.click()                                   # Linux -> krok 2
    assert not wizard.drivers_box.isVisibleTo(wizard)
    wizard.b_back.click()
    [b for b in wizard._profiles.buttons() if b.property("profile") == "windows11"][0].click()
    wizard.b_next.click()
    assert wizard.drivers_box.isVisibleTo(wizard)
    assert wizard.drivers_link.isVisibleTo(wizard)          # nie znaleziono: link do pobrania
    drivers = tmp_path / "virtio-win-0.1.271.iso"
    drivers.write_bytes(b"x")
    wizard._set_drivers(str(drivers))
    assert wizard.spec().drivers_iso == str(drivers)
    wizard.reject()
