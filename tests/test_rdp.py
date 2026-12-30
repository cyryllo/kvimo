"""Testy RDP: szukanie adresu, polecenie klienta, menu i okna z podpowiedzią."""

from __future__ import annotations

import socket
from types import SimpleNamespace
from typing import Any

import pytest
from PyQt6.QtWidgets import QApplication, QLabel

from kvimo.core import rdp
from kvimo.core.machines import MachineInfo, MachineState
from kvimo.core.networks import Nic

WIN = "http://microsoft.com/win/11"


def _nics(monkeypatch: pytest.MonkeyPatch, *nics: Nic) -> None:
    monkeypatch.setattr(rdp.networks, "list_nics", lambda _conn, _uuid: list(nics))


def test_answers_only_when_port_is_open() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert rdp.answers("127.0.0.1", port, 1)
    assert not rdp.answers("127.0.0.1", port, 1)


def test_check_takes_the_address_that_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    _nics(monkeypatch, Nic("m1", "network", "default", "virtio", ("10.0.0.5", "10.0.0.6")),
          Nic("m2", "direct", "enp1s0", "virtio", ("10.0.0.6",)))
    monkeypatch.setattr(rdp, "answers", lambda address: address == "10.0.0.6")
    assert rdp.check(None, "u") == rdp.RdpCheck("10.0.0.6", ("10.0.0.5", "10.0.0.6"), False)


def test_check_without_address(monkeypatch: pytest.MonkeyPatch) -> None:
    _nics(monkeypatch)
    assert rdp.check(None, "u") == rdp.RdpCheck("", (), False)
    _nics(monkeypatch, Nic("m", "direct", "enp1s0", "virtio"))
    assert rdp.check(None, "u").direct_only


def test_client_command(monkeypatch: pytest.MonkeyPatch) -> None:
    installed = {"krdc": "/usr/bin/krdc", "remmina": "/usr/bin/remmina"}
    monkeypatch.setattr(rdp.shutil, "which", installed.get)
    assert rdp.client_command("10.0.0.5") == ["/usr/bin/krdc", "rdp://10.0.0.5"]
    del installed["krdc"]
    assert rdp.client_command("10.0.0.5") == ["/usr/bin/remmina", "-c", "rdp://10.0.0.5"]
    installed.clear()
    with pytest.raises(rdp.ClientMissing):
        rdp.client_command("10.0.0.5")


# --- okno główne ------------------------------------------------------------------

@pytest.fixture()
def window(app: QApplication, monkeypatch: pytest.MonkeyPatch) -> Any:
    from kvimo.ui.main_window import MainWindow

    w = MainWindow(autoconnect=False)
    # Zadania od razu, bez wątku: test sprawdza, co okno robi z wynikiem.
    monkeypatch.setattr(w, "run_task", lambda fn, done=None, error=None: done(fn()))
    return w


INFO = MachineInfo("w", "Windows 11", MachineState.RUNNING, 4, 8192, os_id=WIN)


def test_menu_only_for_running_windows(window: Any) -> None:
    def in_menu(info: MachineInfo) -> bool:
        window.details.set_info(info)
        texts = [a.text() for a in window._build_machine_menu(info).actions()]
        shown = window.details.a_rdp.isVisible()
        assert shown == ("Otwórz przez RDP" in texts)   # oba menu mówią to samo
        return shown

    assert in_menu(INFO)
    assert not in_menu(MachineInfo("w", "W", MachineState.SHUTOFF, 4, 8192, os_id=WIN))
    assert not in_menu(MachineInfo("w", "W", MachineState.PAUSED, 4, 8192, os_id=WIN))
    assert not in_menu(MachineInfo("d", "D", MachineState.RUNNING, 4, 8192,
                                   os_id="http://debian.org/debian/13"))
    assert not in_menu(MachineInfo("x", "X", MachineState.RUNNING, 4, 8192))


def test_opens_client_when_rdp_answers(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(rdp, "check", lambda _c, _u: rdp.RdpCheck("10.0.0.5", ("10.0.0.5",)))
    monkeypatch.setattr(rdp, "installed_clients", lambda: ["krdc"])
    monkeypatch.setattr(rdp, "open_client", lambda address, _client: opened.append(address))
    window._open_rdp(SimpleNamespace(), INFO)
    assert opened == ["10.0.0.5"]


def test_instructions_then_retry(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from kvimo.ui.dialogs import InfoDialog

    results = [rdp.RdpCheck("", ("10.0.0.5",)), rdp.RdpCheck("", ()),
               rdp.RdpCheck("", (), True), rdp.RdpCheck("10.0.0.5", ("10.0.0.5",))]
    shown: list[str] = []
    opened: list[str] = []

    def accept(self: InfoDialog) -> int:
        shown.append(" ".join(label.text() for label in self.findChildren(QLabel)))
        return InfoDialog.DialogCode.Accepted

    monkeypatch.setattr(InfoDialog, "exec", accept)
    monkeypatch.setattr(rdp, "check", lambda _c, _u: results.pop(0))
    monkeypatch.setattr(rdp, "installed_clients", lambda: ["krdc"])
    monkeypatch.setattr(rdp, "open_client", lambda address, _client: opened.append(address))
    window._open_rdp(SimpleNamespace(), INFO)
    assert "10.0.0.5" in shown[0] and "nie zna adresu" in shown[1] and "NAT" in shown[2]
    assert all("Pulpit zdalny" in text and "Windows Pro" in text for text in shown)
    assert opened == ["10.0.0.5"]


def test_missing_client_says_what_to_install(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from kvimo.ui.dialogs import ErrorDialog

    shown: list[str] = []
    monkeypatch.setattr(ErrorDialog, "exec", lambda self: shown.append(
        " ".join(label.text() for label in self.findChildren(QLabel))))
    monkeypatch.setattr(rdp.shutil, "which", lambda _name: None)
    window._launch_rdp("w", "10.0.0.5", "błąd")
    assert "apt install krdc" in shown[0] and "remmina-plugin-rdp" in shown[0]
