"""Klonowanie maszyny: core na sterowniku testowym libvirt, okno i zachowanie w trakcie.

Na prawdziwym libvirt (11.3, QEMU 10.0) sprawdzone na maszynach kvimo-test-*:
kopia startuje obok oryginału, także z UEFI, TPM i snapshotami w oryginale.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterator
from typing import Any

import pytest
from PyQt6.QtWidgets import QApplication

pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")

from kvimo.core import clone, machines, storage  # noqa: E402
from kvimo.core.clone import CloneBlocked, CloneInfo, CloneProblem  # noqa: E402
from kvimo.core.connection import LibvirtConnection  # noqa: E402
from kvimo.core.machines import (  # noqa: E402
    MachineDetails, MachineError, MachineInfo, MachineProblem, MachineState,
)

POOL = "kvimo-test-klony"
NAME = "kvimo-test-oryginał"
GIB = 1024 ** 3


def _xml(disk: str = f"/{POOL}/org.qcow2") -> str:
    return f"""<domain type='test'><name>{NAME}</name><title>Mój tytuł</title><memory>1024</memory>
<os><type>hvm</type><loader readonly='yes' type='pflash'>/kvimo-test/OVMF.fd</loader>
<nvram>/{POOL}/org_VARS.qcow2</nvram></os>
<devices>
<disk type='file' device='disk'><source file='{disk}'/><target dev='vda'/></disk>
<disk type='file' device='disk'><source file='/{POOL}/dane.qcow2'/><target dev='vdb'/></disk>
<disk type='file' device='cdrom'><source file='/{POOL}/płyta.iso'/><target dev='hdc'/><readonly/></disk>
<interface type='network'><mac address='52:54:00:11:22:33'/><source network='default'/></interface>
</devices></domain>"""


def _clean(raw: Any) -> None:
    for name in raw.listDefinedDomains():
        if name.startswith("kvimo-test-"):
            raw.lookupByName(name).undefine()
    if POOL in raw.listStoragePools() + raw.listDefinedStoragePools():
        pool = raw.storagePoolLookupByName(POOL)
        if pool.isActive():
            for vol in pool.listAllVolumes(0):
                vol.delete(0)
            pool.destroy()
        pool.undefine()


@pytest.fixture
def conn() -> Iterator[LibvirtConnection]:
    with LibvirtConnection.open("test:///default") as c:
        try:
            pool = c.raw.storagePoolDefineXML(storage.pool_xml(POOL, f"/{POOL}"), 0)
            pool.create(0)
            for name in ("org.qcow2", "dane.qcow2", "org_VARS.qcow2", "płyta.iso"):
                pool.createXML(f"<volume><name>{name}</name><capacity unit='bytes'>{GIB}</capacity>"
                               "<target><format type='qcow2'/></target></volume>", 0)
            c.raw.defineXML(_xml())
            yield c
        finally:
            _clean(c.raw)


def _uuid(conn: LibvirtConnection) -> str:
    return conn.raw.lookupByName(NAME).UUIDString()


def _volumes(conn: LibvirtConnection) -> set[str]:
    return set(conn.raw.storagePoolLookupByName(POOL).listVolumes())


# --- core -----------------------------------------------------------------------

def test_clone_has_own_disks_and_identity(conn: LibvirtConnection) -> None:
    before = conn.raw.lookupByName(NAME).XMLDesc(2)
    uuid = clone.clone_machine(conn, _uuid(conn), " kvimo-test-kopia 1 ")
    dom = conn.raw.lookupByUUIDString(uuid)
    root = ET.fromstring(dom.XMLDesc(2))
    assert dom.name() == "kvimo-test-kopia 1" and uuid != _uuid(conn)
    files = [s.get("file") for s in root.findall("./devices/disk/source")]
    # Dyski własne, płyta wspólna (tylko do odczytu).
    assert files == [f"/{POOL}/kvimo-test-kopia-1.qcow2", f"/{POOL}/kvimo-test-kopia-1-2.qcow2",
                     f"/{POOL}/płyta.iso"]
    assert root.findtext("./os/nvram") == f"/{POOL}/kvimo-test-kopia-1_VARS.qcow2"
    assert root.find("./devices/interface/mac").get("address") != "52:54:00:11:22:33"
    assert root.find("title") is None
    assert conn.raw.lookupByName(NAME).XMLDesc(2) == before   # oryginał bez zmian


def test_clone_refuses_taken_name_before_copying(conn: LibvirtConnection) -> None:
    before = _volumes(conn)
    with pytest.raises(MachineError) as err:
        clone.clone_machine(conn, _uuid(conn), NAME.upper())
    assert err.value.problem is MachineProblem.ALREADY_EXISTS
    assert _volumes(conn) == before


def test_clone_refuses_running(conn: LibvirtConnection) -> None:
    dom = conn.raw.lookupByName(NAME)
    dom.create()
    try:
        for action in (lambda: clone.clone_info(conn, dom.UUIDString()),
                       lambda: clone.clone_machine(conn, dom.UUIDString(), "kvimo-test-k")):
            with pytest.raises(MachineError) as err:
                action()
            assert err.value.problem is MachineProblem.WRONG_STATE
    finally:
        dom.destroy()


def test_clone_refuses_disk_outside_pool(conn: LibvirtConnection) -> None:
    conn.raw.lookupByName(NAME).undefine()
    conn.raw.defineXML(_xml("/gdzie-indziej/x.qcow2"))
    with pytest.raises(CloneBlocked) as err:
        clone.clone_info(conn, _uuid(conn))
    assert err.value.problem is CloneProblem.DISK_OUTSIDE_POOL
    assert err.value.detail == "/gdzie-indziej/x.qcow2"


def test_clone_checks_space(conn: LibvirtConnection, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clone, "_space", lambda _v: (10, 5))
    assert not clone.clone_info(conn, _uuid(conn)).fits
    before = _volumes(conn)
    with pytest.raises(MachineError) as err:
        clone.clone_machine(conn, _uuid(conn), "kvimo-test-k")
    assert err.value.problem is MachineProblem.NO_SPACE and _volumes(conn) == before


def test_failed_clone_leaves_no_files(conn: LibvirtConnection,
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(_root: ET.Element, _name: str) -> None:
        raise RuntimeError("błąd po skopiowaniu dysków")

    monkeypatch.setattr(clone, "_new_identity", broken)
    before = _volumes(conn)
    with pytest.raises(RuntimeError):
        clone.clone_machine(conn, _uuid(conn), "kvimo-test-k")
    assert _volumes(conn) == before


def test_new_identity_removes_leftovers() -> None:
    root = ET.fromstring("""<domain><name>a</name><uuid>1</uuid><genid>2</genid>
<sysinfo type='smbios'><system><entry name='uuid'>1</entry><entry name='serial'>s</entry></system></sysinfo>
<devices><vsock><cid auto='yes' address='3'/></vsock>
<channel type='unix'><source mode='bind' path='/var/lib/libvirt/qemu/channel/a/agent'/></channel>
<channel type='unix'><source mode='bind' path='/moje/gniazdo'/></channel></devices></domain>""")
    clone._new_identity(root, "b")
    assert root.findtext("name") == "b" and root.find("uuid") is None
    assert root.find("genid").text is None
    assert [e.get("name") for e in root.iter("entry")] == ["serial"]
    assert root.find("./devices/vsock/cid").get("address") is None
    assert [s.get("path") for s in root.iter("source")] == ["/moje/gniazdo"]


# --- okno -----------------------------------------------------------------------

def test_dialog_name_and_notes(app: QApplication) -> None:
    from kvimo.ui.clone_dialog import CloneDialog

    d = CloneDialog(None, "Win", CloneInfo(GIB, 9 * GIB, True), True, {"Win", "Win – kopia"})
    assert d.new_name() == "Win – kopia (2)" and d.confirm.isEnabled()
    assert any("BitLocker" in n for n in d.notes)
    d.name.setText("win")
    assert not d.confirm.isEnabled() and d.problem.text()
    d.name.setText("Inna")
    assert d.confirm.isEnabled() and not d.problem.text()
    full = CloneDialog(None, "x" * 50, CloneInfo(9 * GIB, GIB, False), False, set())
    assert not full.confirm.isEnabled() and len(full.new_name()) <= 50
    assert len(full.notes) == 1


@pytest.fixture
def window(app: QApplication, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Okno z jedną wyłączoną maszyną; zadania w tle czekają na liście `pending`."""
    from kvimo.ui.dialogs import InfoDialog
    from kvimo.ui.main_window import MainWindow

    w = MainWindow(autoconnect=False)
    info = MachineInfo("u1", "Debian", MachineState.SHUTOFF, 2, 2048)
    w._connection = object()
    w.pending = []
    w.infos = []
    monkeypatch.setattr(w, "run_task", lambda fn, done=None, err=None: w.pending.append((done, err)))
    monkeypatch.setattr(w, "_refresh_screens", lambda: None)
    monkeypatch.setattr(InfoDialog, "exec", lambda self: w.infos.append(self.windowTitle()) or 1)
    w.machine_list.set_machines([info])
    w.show()
    yield w
    w._connection = None
    w._cloning = ""
    w._quitting = True
    w.close()


def _start_clone(w: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any]:
    from kvimo.ui import clone_dialog

    monkeypatch.setattr(clone_dialog.CloneDialog, "exec", lambda self: 1)
    w.pending.clear()
    w.run_action("u1", "clone")
    ask, _ = w.pending.pop()
    details = MachineDetails(w.machine_list.info("u1"), (), (), True, False, None)
    ask((CloneInfo(1, 2, False), details))
    assert w._cloning == "u1"
    return w.pending.pop()


COPY = MachineInfo("u2", "Debian – kopia", MachineState.SHUTOFF, 2, 2048)


def test_window_selects_copy(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    done, _ = _start_clone(window, monkeypatch)
    for action in ("start", "delete", "clone"):     # oryginał czeka na koniec kopiowania
        window.run_action("u1", action)
    assert window.infos == ["Trwa klonowanie"] * 3 and not window.pending
    done(COPY)
    assert window._cloning == "" and window.machine_list.current_uuid() == "u2"
    assert window.infos[-1] == "Kopia „Debian – kopia” jest gotowa"


def test_quit_waits_for_clone(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    done, _ = _start_clone(window, monkeypatch)
    quits: list[bool] = []
    window.quit_app()
    assert not window.isVisible() and window._connection is not None   # jeszcze pracuje
    monkeypatch.setattr(window, "quit_app", lambda: quits.append(True))
    done(COPY)
    assert quits == [True]


def test_coming_back_cancels_quit(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    done, _ = _start_clone(window, monkeypatch)
    window.quit_app()
    window.show_from_tray()
    assert not window._quit_after_clone and not window._quitting
    done(COPY)
    assert window.isVisible()


def test_failed_clone_unlocks(window: Any, monkeypatch: pytest.MonkeyPatch,
                              shown_errors: list[tuple[str, str]]) -> None:
    _, failed = _start_clone(window, monkeypatch)
    failed(CloneBlocked(CloneProblem.SAVED_STATE))
    failed_again = MachineError(MachineProblem.NO_SPACE, "x")
    window._clone_failed(failed_again)
    assert window._cloning == "" and len(shown_errors) == 2


# --- menu w zasobniku -------------------------------------------------------------

def _menu(w: Any) -> dict[str, list[str]]:
    return {s.title(): [a.text() for a in s.actions()] for s in w._tray_submenus}


def test_tray_menu_follows_machines(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    window.machine_list.upsert(MachineInfo("a", "A & B", MachineState.RUNNING, 1, 1024))
    window.machine_list.upsert(MachineInfo("p", "Pauza", MachineState.PAUSED, 1, 1024))
    window.machine_list.upsert(MachineInfo("z", "Zła", MachineState.OTHER, 1, 1024))
    window._update_right()
    assert _menu(window) == {
        "A && B (Działa)": ["Otwórz ekran", "Wyłącz"],
        "Debian (Wyłączona)": ["Uruchom"],
        "Pauza (Wstrzymana)": ["Wznów", "Otwórz ekran"],
        "Zła (Wymaga uwagi)": [],
    }
    assert not window._tray_submenus[3].isEnabled()
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(window, "run_action", lambda u, a: calls.append((u, a)))
    window._tray_submenus[0].actions()[1].trigger()
    window._tray_submenus[1].actions()[0].trigger()
    assert calls == [("a", "shutdown"), ("u1", "start")]
    top = [a.text() for a in window.tray_menu.actions() if a.text()]
    assert top[0] == "Pokaż Kvimo" and top[-1] == "Zakończ" and len(top) == 6
    window._connection = None      # bez połączenia zostają tylko Pokaż i Zakończ
    window.refresh_tray_menu()
    assert [a.text() for a in window.tray_menu.actions() if a.text()] == ["Pokaż Kvimo", "Zakończ"]


# --- start razem z komputerem -------------------------------------------------------

def test_autostart_roundtrip(conn: LibvirtConnection) -> None:
    uuid = _uuid(conn)
    assert machines.get_details(conn, uuid).autostart is False
    machines.set_autostart(conn, uuid, True)
    assert machines.get_details(conn, uuid).autostart is True
    copy = clone.clone_machine(conn, uuid, "kvimo-test-k")   # kopia sama nie startuje
    assert machines.get_details(conn, copy).autostart is False
    machines.set_autostart(conn, uuid, False)
    assert machines.get_details(conn, uuid).autostart is False


def test_autostart_checkbox(window: Any) -> None:
    window._on_selected("u1")
    info = window.machine_list.info("u1")
    asked: list[bool] = []
    window.details.autostart_requested.disconnect()
    window.details.autostart_requested.connect(asked.append)
    box = window.details.general_page.autostart
    window.details.set_details(MachineDetails(info, (), (), True, False, None, autostart=True))
    assert box.isChecked() and asked == []       # odświeżenie danych to nie kliknięcie
    assert "Tak" in window.details.summary.sections["general"].values()
    box.click()
    assert asked == [False]
