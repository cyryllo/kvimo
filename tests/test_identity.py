"""Nazwa komputera i klucze SSH w kopii: zapis przy maszynie, agent, zachowanie okna.

Skrypt sprawdzony na prawdziwym Debianie 13 (maszyna kvimo-test-*): nowa nazwa, nowe
klucze, działający serwer SSH i identyfikator trwały po restarcie.
"""

from __future__ import annotations

import base64
from collections.abc import Iterator
from typing import Any

import pytest
from PyQt6.QtWidgets import QApplication

libvirt = pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")

from kvimo.core import identity, machines  # noqa: E402
from kvimo.core.connection import LibvirtConnection  # noqa: E402
from kvimo.core.identity import IdentityError, IdentityProblem, Outcome  # noqa: E402
from kvimo.core.machines import MachineDetails, MachineInfo, MachineState  # noqa: E402


@pytest.mark.parametrize("name, host", [
    ("Mój Serwer (2)", "moj-serwer-2"), ("Żółw Łoś", "zolw-los"), ("$(rm -rf /)", "rm-rf"),
    ("–––", "maszyna"), ("a" * 80, "a" * 63)])
def test_hostname(name: str, host: str) -> None:
    assert identity.hostname_for(name) == host


@pytest.fixture
def machine() -> Iterator[tuple[LibvirtConnection, str]]:
    with LibvirtConnection.open("test:///default") as conn:
        dom = conn.raw.defineXML("<domain type='test'><name>kvimo-test-id</name>"
                                 "<memory>1024</memory><os><type>hvm</type></os></domain>")
        yield conn, dom.UUIDString()
        dom.undefine()


def _agent(monkeypatch: pytest.MonkeyPatch, code: int = 0, out: str = "") -> list[Any]:
    calls: list[Any] = []

    def fake(_dom: Any, command: str, **kw: Any) -> Any:
        calls.append((command, kw))
        if command == "guest-exec":
            return {"pid": 7}
        return {"exited": True, "exitcode": code,
                "out-data": base64.b64encode(out.encode()).decode()}

    monkeypatch.setattr(identity, "_agent", fake)
    return calls


def _pending(conn: LibvirtConnection, uuid: str) -> str:
    return machines.pending_hostname(conn.raw.lookupByUUIDString(uuid))


def test_apply_once(machine: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    conn, uuid = machine
    calls = _agent(monkeypatch, out="kvimo-restart\n")
    assert identity.apply(conn, uuid) is None and not calls     # nikt o to nie prosił
    identity.request(conn, uuid, "nowa")
    assert machines.get_details(conn, uuid).new_hostname == "nowa"
    assert not machines.is_template(conn.raw.lookupByUUIDString(uuid))
    assert identity.apply(conn, uuid) is Outcome.DONE_RESTART
    assert calls[0][1]["arg"][-1] == "nowa" and "nowa" not in calls[0][1]["arg"][1]
    assert _pending(conn, uuid) == ""


def test_apply_failures(machine: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    conn, uuid = machine
    identity.request(conn, uuid, "nowa")
    _agent(monkeypatch, code=1)
    with pytest.raises(IdentityError) as caught:
        identity.apply(conn, uuid)
    assert caught.value.problem is IdentityProblem.FAILED and _pending(conn, uuid) == ""

    def refuse(text: str) -> None:
        def fake(*_a: Any, **_k: Any) -> Any:
            raise libvirt.libvirtError(text)
        monkeypatch.setattr(identity, "_agent", fake)

    identity.request(conn, uuid, "nowa")
    refuse("Guest agent is not responding")
    with pytest.raises(libvirt.libvirtError):
        identity.apply(conn, uuid)
    assert _pending(conn, uuid) == "nowa"                      # spróbujemy przy kolejnym starcie
    refuse("The command guest-exec has been disabled for this instance")
    with pytest.raises(IdentityError) as caught:
        identity.apply(conn, uuid)
    assert caught.value.problem is IdentityProblem.NOT_ALLOWED and _pending(conn, uuid) == ""


def test_window(app: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    from kvimo.core.guest import AGENT_CHANNEL
    from kvimo.ui.dialogs import InfoDialog
    from kvimo.ui.main_window import MainWindow
    from kvimo.ui.window.clone import IDENTITY_WAIT_CHECKS

    w = MainWindow(autoconnect=False)
    w._connection = object()
    tasks: list[Any] = []
    banners: list[str] = []
    dialogs: list[str] = []
    monkeypatch.setattr(w, "run_task", lambda fn, done=None, err=None: tasks.append((done, err)))
    monkeypatch.setattr(w.details, "show_info", lambda _u, text, **_k: banners.append(text))
    monkeypatch.setattr(InfoDialog, "exec", lambda self: dialogs.append(self.windowTitle()) or 1)

    def seen(agent: str, state: MachineState = MachineState.RUNNING, name: str = "nowa") -> None:
        w._apply_identity(MachineDetails(MachineInfo("u", "Nowa", state, 1, 1024), (), (), True,
                                         False, None, {AGENT_CHANNEL: agent}, new_hostname=name))

    seen("connected", name="")
    assert not tasks
    for _ in range(IDENTITY_WAIT_CHECKS + 3):
        seen("disconnected")
    assert not tasks and len(banners) == 1                     # jedna podpowiedź o agencie
    seen("connected")
    seen("connected")
    assert len(tasks) == 1                                     # jedna próba na uruchomienie
    tasks.pop()[0](Outcome.DONE_RESTART)
    assert "nowa" in banners[-1] and "ponownie" in banners[-1]
    tasks.clear()
    seen("", MachineState.SHUTOFF)
    seen("connected")
    tasks.pop()[1](IdentityError(IdentityProblem.NOT_ALLOWED, "x"))
    assert len(dialogs) == 1
    w._connection = None
    w._quitting = True
    w.close()
