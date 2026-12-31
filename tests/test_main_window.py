"""Testy okna głównego: stany połączenia i lista maszyn na sterowniku testowym."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator

import pytest
from PyQt6.QtWidgets import QApplication

from kvimo.core.connection import ConnectionFailed, ConnectionInfo, ConnectionProblem
from kvimo.core.machines import MachineState
from kvimo.ui.main_window import MainWindow


def wait_until(app: QApplication, condition: Callable[[], bool], timeout: float = 5.0) -> bool:
    """Obsługuje zdarzenia Qt, aż warunek będzie spełniony (zadania w tle, zdarzenia libvirt)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


def test_connected_state_shows_qemu_version(app: QApplication) -> None:
    window = MainWindow(autoconnect=False)
    window.show_connected(ConnectionInfo("qemu:///system", "QEMU", "9.2.0", "11.3.0"))
    assert window._status_text.text() == "Połączono z libvirt"
    assert "QEMU 9.2.0" in window._body.text()
    assert window._retry_button.isHidden()


@pytest.mark.parametrize("problem", list(ConnectionProblem))
def test_every_problem_has_message(app: QApplication, problem: ConnectionProblem,
                                   monkeypatch: pytest.MonkeyPatch) -> None:
    # Stan grupy libvirt jak u konta już w grupie: inaczej wynik zależy od komputera
    # z testami (konto spoza grupy dostaje stronę z dodaniem do grupy).
    from kvimo.core import hostsetup
    monkeypatch.setattr(hostsetup, "group_state", lambda *a, **k: hostsetup.GroupState.MEMBER)
    window = MainWindow(autoconnect=False)
    window.show_failed(ConnectionFailed(problem, "szczegóły techniczne"))
    assert window._title.text()
    assert window._status_text.text() == "Brak połączenia"
    assert not window._retry_button.isHidden()
    assert window._details.toPlainText() == "szczegóły techniczne"


# --- sterownik testowy -------------------------------------------------------

libvirt = pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")


@pytest.fixture
def window(app: QApplication) -> Iterator[MainWindow]:
    w = MainWindow(uri="test:///default")
    w.show()
    assert wait_until(app, lambda: w.connection is not None and w.machine_list.count() > 0)
    yield w
    w.close()


@pytest.fixture
def vm(window: MainWindow) -> Iterator[str]:
    raw = window.connection.raw
    xml = ("<domain type='test'><name>kvimo-test-window</name><memory unit='MiB'>256</memory>"
           "<vcpu>3</vcpu><os><type>hvm</type></os></domain>")
    uuid = raw.defineXML(xml).UUIDString()
    yield uuid
    try:
        dom = raw.lookupByUUIDString(uuid)
    except libvirt.libvirtError:
        return
    if dom.isActive():
        dom.destroy()
    dom.undefine()


def test_list_follows_events(app: QApplication, window: MainWindow, vm: str,
                             monkeypatch: pytest.MonkeyPatch) -> None:
    # Nowa maszyna pojawia się na liście sama, ze zdarzenia "dodano".
    assert wait_until(app, lambda: window.machine_list.info(vm) is not None)
    window.machine_list.select(vm)
    system = window.details.summary.sections["system"]
    assert wait_until(app, lambda: "3 rdzenie" in system.values())
    assert window.details.b_start.isVisibleTo(window)

    window.details.action_requested.emit("start")
    assert wait_until(app, lambda: window.machine_list.info(vm).state is MachineState.RUNNING)
    assert window.details.b_pause.isVisibleTo(window)
    assert not window.details.b_start.isVisibleTo(window)
    # Miniatura ekranu: sterownik testowy oddaje obrazek PNG.
    assert wait_until(app, lambda: window.details.summary.screen.pixmap() is not None
                      and not window.details.summary.screen.pixmap().isNull())

    # Wymuszenie najpierw pyta; w teście odpowiadamy „tak”.
    monkeypatch.setattr("kvimo.ui.window.actions.ConfirmDialog.exec",
                        lambda dialog: dialog.DialogCode.Accepted)
    window.details.action_requested.emit("force_off")
    assert wait_until(app, lambda: window.machine_list.info(vm).state is MachineState.SHUTOFF)


def test_force_off_warns_about_card_from_host(app: QApplication, window: MainWindow, vm: str,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    from PyQt6.QtWidgets import QLabel
    assert wait_until(app, lambda: window.machine_list.info(vm) is not None)
    window.machine_list.select(vm)
    assert wait_until(app, lambda: "3 rdzenie" in window.details.summary.sections["system"].values())
    seen: list[str] = []

    def answer(dialog):  # noqa: ANN001, ANN202
        seen.append(" ".join(label.text() for label in dialog.findChildren(QLabel)))
        return dialog.DialogCode.Rejected

    monkeypatch.setattr("kvimo.ui.window.actions.ConfirmDialog.exec", answer)
    window.details.action_requested.emit("force_off")
    window.details.host_cards = ("Radeon RX 570",)
    window.details.action_requested.emit("force_off")
    window.details.action_requested.emit("reset")
    assert ["Radeon RX 570" in text for text in seen] == [False, True, True]


def test_removed_machine_disappears(app: QApplication, window: MainWindow, vm: str) -> None:
    assert wait_until(app, lambda: window.machine_list.info(vm) is not None)
    window.connection.raw.lookupByUUIDString(vm).undefine()
    assert wait_until(app, lambda: window.machine_list.info(vm) is None)


def test_snapshots_shown_for_selected_machine(app: QApplication, window: MainWindow, vm: str) -> None:
    from kvimo.core import snapshots
    snapshots.create_snapshot(window.connection, vm, "Czysta instalacja")
    assert wait_until(app, lambda: window.machine_list.info(vm) is not None)
    window.machine_list.select(vm)
    tab = window.details.snapshots_tab
    assert wait_until(app, lambda: tab.list.count() == 1)
    assert tab.list.item(0).text().startswith("Czysta instalacja")
    window.connection.raw.lookupByUUIDString(vm).snapshotLookupByName("Czysta-instalacja").delete(0)


def test_relative_time() -> None:
    from datetime import datetime, timedelta

    from kvimo.ui.snapshots_tab import relative_time
    now = datetime(2026, 12, 17, 20, 0)
    assert relative_time(now - timedelta(seconds=10), now) == "przed chwilą"
    assert relative_time(now - timedelta(minutes=1), now) == "1 minutę temu"
    assert relative_time(now - timedelta(minutes=3), now) == "3 minuty temu"
    assert relative_time(now - timedelta(minutes=25), now) == "25 minut temu"
    assert relative_time(now - timedelta(hours=3), now) == "dzisiaj, 17:00"
    assert relative_time(now - timedelta(days=1), now) == "wczoraj"
    assert relative_time(now - timedelta(days=3), now) == "3 dni temu"


def test_network_banner(app: QApplication, window: MainWindow) -> None:
    from kvimo.core import networks
    net = window.connection.raw.networkLookupByName("default")
    was_active, was_autostart = net.isActive(), net.autostart()
    try:
        if net.isActive():
            net.destroy()
        window.check_network()
        # Czekamy na tekst, nie na samą widoczność: pasek mógł być widoczny już
        # wcześniej (sieć testowa nie ma automatycznego startu), z innym tekstem.
        assert wait_until(app, lambda: "wyłączona" in window._network_text.text())
        assert window._network_banner.isVisibleTo(window)
        networks.enable_network(window.connection)
        window.check_network()
        assert wait_until(app, lambda: not window._network_banner.isVisibleTo(window))
    finally:
        net.setAutostart(was_autostart)
        if was_active and not net.isActive():
            net.create()
