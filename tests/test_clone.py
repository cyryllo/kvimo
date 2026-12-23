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

from kvimo.core import clone, machines, networks, storage  # noqa: E402
from kvimo.core.clone import (  # noqa: E402
    CloneBlocked, CloneInfo, CloneOptions, CloneProblem, NicChoice,
)
from kvimo.core.connection import LibvirtConnection  # noqa: E402
from kvimo.core.machines import (  # noqa: E402
    MachineDetails, MachineError, MachineInfo, MachineProblem, MachineState,
)
from kvimo.core.networks import NicTarget  # noqa: E402
from kvimo.core import templates  # noqa: E402
from kvimo.ui.clone_dialog import CloneDialog, CloneView, nic_targets  # noqa: E402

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


def test_options_change_only_the_copy(conn: LibvirtConnection,
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    grown: list[tuple[str, int]] = []     # sterownik testowy nie umie powiększać dysków
    monkeypatch.setattr(clone, "_grow", lambda _c, path, size: grown.append((path, size)))
    lab = NicTarget("network", "lab")
    options = CloneOptions(3, 2048, (NicChoice(0, lab), NicChoice(None, lab)), 2 * GIB)
    copy = clone.clone_machine(conn, _uuid(conn), "kvimo-test-k", options)
    info = machines.get_machine(conn, copy)
    assert (info.vcpus, info.memory_mib) == (3, 2048)
    assert [n.source for n in networks.list_nics(conn, copy)] == ["lab", "lab"]
    assert grown == [(f"/{POOL}/kvimo-test-k.qcow2", 2 * GIB)]
    assert [n.source for n in networks.list_nics(conn, _uuid(conn))] == ["default"]
    none = clone.clone_machine(conn, _uuid(conn), "kvimo-test-k2", CloneOptions(nics=()))
    assert networks.list_nics(conn, none) == []


def test_disk_never_shrinks(conn: LibvirtConnection) -> None:
    before = _volumes(conn)
    with pytest.raises(MachineError) as err:
        clone.clone_machine(conn, _uuid(conn), "kvimo-test-k", CloneOptions(disk_bytes=GIB // 2))
    assert err.value.problem is MachineProblem.NOT_SUPPORTED and _volumes(conn) == before


def test_vcpus_fix_topology() -> None:
    root = ET.fromstring("<domain><vcpu current='2'>4</vcpu><vcpus/><cpu><topology sockets='1' "
                         "dies='1' cores='2' threads='2'/></cpu><devices/></domain>")
    clone._apply_options(root, CloneOptions(vcpus=6))
    assert root.findtext("vcpu") == "6" and not root.find("vcpu").attrib
    assert root.find("./cpu/topology").attrib == {"sockets": "1", "cores": "6", "threads": "1"}


# --- szablony ---------------------------------------------------------------------

def test_template_mark_and_unmark(conn: LibvirtConnection) -> None:
    uuid = _uuid(conn)
    machines.set_autostart(conn, uuid, True)
    templates.set_template(conn, uuid, True)
    details = machines.get_details(conn, uuid)
    assert details.info.template and not details.autostart
    for action in (lambda: machines.start(conn, uuid),
                   lambda: machines.set_autostart(conn, uuid, True)):
        with pytest.raises(MachineError) as err:
            action()
        assert err.value.problem is MachineProblem.NOT_SUPPORTED
    copy = clone.clone_machine(conn, uuid, "kvimo-test-k")    # kopia to zwykła maszyna
    assert not machines.get_machine(conn, copy).template
    templates.set_template(conn, uuid, False)
    assert not machines.get_machine(conn, uuid).template
    machines.start(conn, uuid)
    with pytest.raises(MachineError) as err:                  # działającej nie oznaczamy
        templates.set_template(conn, uuid, True)
    assert err.value.problem is MachineProblem.WRONG_STATE
    machines.force_off(conn, uuid)


def test_template_in_window(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from kvimo.ui.dialogs import InfoDialog

    d = window.details
    window.machine_list.select("u1")
    assert not d.b_start.isHidden() and not d.b_clone.isHidden() and d.b_create.isHidden()
    window.pending.clear()
    monkeypatch.setattr(InfoDialog, "exec", lambda self: 0)   # rezygnacja: nic się nie dzieje
    window.run_action("u1", "make_template")
    assert not window.pending
    monkeypatch.setattr(InfoDialog, "exec", lambda self: 1)
    window.run_action("u1", "make_template")
    done, _ = window.pending.pop()
    done(MachineInfo("u1", "Debian", MachineState.SHUTOFF, 2, 2048, True))
    assert d.b_start.isHidden() and d.b_clone.isHidden() and not d.b_create.isHidden()
    assert d.state.text() == "Szablon" and window._tray_submenus == []
    ml = window.machine_list
    assert ml._templates.count() == 1 and not ml._templates_label.isHidden()
    ml.upsert(MachineInfo("a", "Zwykła", MachineState.SHUTOFF, 1, 1024))
    assert ml.first_uuid() == "a"
    window.run_action("u1", "unmake_template")                # cofnięcie bez pytania
    done, _ = window.pending.pop()
    done(MachineInfo("u1", "Debian", MachineState.SHUTOFF, 2, 2048))
    assert ml._templates.count() == 0 and ml._templates_label.isHidden()
    assert not d.b_start.isHidden()


# --- okno -----------------------------------------------------------------------

def _view(name: str = "Win", *, info: CloneInfo = CloneInfo(GIB, 9 * GIB, False, 40 * GIB),
          template: bool = False, os_id: str | None = None, source: str = "default") -> CloneView:
    from kvimo.core.builder import HostResources
    from kvimo.core.machines import NetworkKind
    from kvimo.core.networks import NetworkSummary, Nic
    from kvimo.hw.hostnet import HostInterface, IfaceKind

    machine = MachineInfo("u1", name, MachineState.SHUTOFF, 2, 4096, template)
    nets = [NetworkSummary("default", NetworkKind.NAT, True, True, "", True, ()),
            NetworkSummary("lab", NetworkKind.INTERNAL, True, True, "", True, ()),
            NetworkSummary("wyłączona", NetworkKind.NAT, False, False, "", True, ())]
    return CloneView(info, MachineDetails(machine, (), (), True, False, os_id),
                     HostResources(8, 32000, 9 * GIB), [Nic("m", "network", source, "virtio")],
                     nets, HostInterface("enp5s0", IfaceKind.ETHERNET, ()), "kvimobr0")


def test_dialog_name_and_notes(app: QApplication) -> None:
    tpm = CloneInfo(GIB, 9 * GIB, True)
    d = CloneDialog(None, _view(info=tpm, os_id="http://microsoft.com/win/11"),
                    {"Win", "Win – kopia"})
    assert d.new_name() == "Win – kopia (2)" and d.confirm.isEnabled()
    assert any("BitLocker" in n for n in d.notes) and not d.start_box.isChecked()
    d.name.setText("win")
    assert not d.confirm.isEnabled() and d.problem.text()
    d.name.setText("Inna")
    assert d.confirm.isEnabled() and not d.problem.text()
    full = CloneDialog(None, _view("x" * 50, info=CloneInfo(9 * GIB, GIB, False)), set())
    assert not full.confirm.isEnabled() and len(full.new_name()) <= 50
    assert len(full.notes) == 1


def test_dialog_options(app: QApplication) -> None:
    d = CloneDialog(None, _view(template=True), {"Win"})
    assert d.new_name() == "Win (2)" and d.start_box.isChecked()
    assert d.options() == CloneOptions()                  # nic nie ruszono: jak w szablonie
    assert d.disk.minimum() == 40 and d.disk.maximum() == 40 + 7
    d.cpu.set_value(4)
    d.ram.set_value(8)
    d.disk.setValue(45)
    d.nics.add_row(None, None)
    d.nics.rows[1][1].setCurrentIndex(1)
    lan = NicTarget("network", "lab")
    assert d.options() == CloneOptions(4, 8192, (NicChoice(0, NicTarget("network", "default")),
                                                 NicChoice(None, lan)), 45 * GIB)
    d.nics._remove(d.nics.rows[0])
    assert d.options().nics == (NicChoice(None, lan),)
    for _ in range(3):
        d.nics.add_row(None, None)
    assert not d.nics.add.isEnabled()                      # najwyżej 4 karty


def test_dialog_networks(app: QApplication) -> None:
    targets = [t for _text, t in nic_targets(_view())]
    # Bez wyłączonej sieci; most i karta fizyczna dostępne.
    assert targets == [NicTarget("network", "default"), NicTarget("network", "lab"),
                       NicTarget("bridge", "kvimobr0"), NicTarget("direct", "enp5s0")]
    d = CloneDialog(None, _view(source="wyłączona"), set())   # zostaje, jeśli tak miał oryginał
    assert d.nics.rows[0][1].currentData() == NicTarget("network", "wyłączona")
    assert d.options().nics is None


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
    ask(_view())
    assert w._cloning == "u1"
    return w.pending.pop()


COPY = MachineInfo("u2", "Debian – kopia", MachineState.SHUTOFF, 2, 2048)


def test_window_selects_copy(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    done, _ = _start_clone(window, monkeypatch)
    for action in ("start", "delete", "clone"):     # oryginał czeka na koniec kopiowania
        window.run_action("u1", action)
    assert window.infos == ["Trwa kopiowanie dysków"] * 3 and not window.pending
    done(COPY)
    assert window._cloning == "" and window.machine_list.current_uuid() == "u2"
    assert window.infos[-1] == "Maszyna „Win – kopia” jest gotowa"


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


# --- menu pod prawym przyciskiem ------------------------------------------------------

def test_right_click_menu(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from PyQt6.QtCore import QPoint
    from PyQt6.QtGui import QContextMenuEvent

    ml = window.machine_list
    ml.upsert(MachineInfo("r", "Działająca", MachineState.RUNNING, 1, 1024))
    ml.upsert(MachineInfo("t", "Wzorzec", MachineState.SHUTOFF, 1, 1024, True))

    def click(uuid: str) -> list[str]:
        QApplication.sendEvent(ml._items[uuid], QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, QPoint(5, 5), QPoint(5, 5)))
        assert ml.current_uuid() == uuid            # menu dotyczy maszyny wybranej na liście
        window._machine_menu.close()
        return [a.text() for a in window._machine_menu.actions() if a.text()]

    assert click("u1") == ["Uruchom", "Ustawienia…", "Klonuj…", "Eksportuj do plików…",
                           "Zmień w szablon…", "Usuń…"]
    assert click("t") == ["Utwórz maszynę…", "Ustawienia…", "Eksportuj do plików…",
                          "Zmień z powrotem w zwykłą maszynę", "Usuń…"]
    running = click("r")
    assert running[:5] == ["Otwórz ekran", "Wstrzymaj", "Restart", "Wyłącz", "Ustawienia…"]
    assert "Usuń…" not in running and "Uruchom" not in running
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(window, "run_action", lambda u, a: calls.append((u, a)))
    window._machine_menu.actions()[1].trigger()
    assert calls == [("r", "pause")]
    for state in MachineState:                      # każdy stan ma swoje menu
        window._build_machine_menu(MachineInfo("x", "X", state, 1, 1))


# --- wymuszenia, szukanie, notatka -------------------------------------------------------

def test_force_asks_first(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from kvimo.ui.dialogs import ConfirmDialog

    window.machine_list.upsert(MachineInfo("r", "Działa", MachineState.RUNNING, 1, 1024))
    window.pending.clear()
    answer, titles = [0], []
    monkeypatch.setattr(ConfirmDialog, "exec",
                        lambda self: titles.append(self.windowTitle()) or answer[0])
    for action in ("reset", "force_off"):
        window.run_action("r", action)
    assert len(titles) == 2 and not window.pending     # Anuluj: nic się nie dzieje
    window.run_action("r", "shutdown")                 # zwykłe wyłączenie bez pytania
    assert len(titles) == 2 and len(window.pending) == 1
    answer[0] = 1
    window.run_action("r", "force_off")
    assert len(window.pending) == 2


def test_search(window: Any) -> None:
    ml = window.machine_list
    ml.upsert(MachineInfo("w", "Windows 11", MachineState.SHUTOFF, 1, 1024))
    ml.upsert(MachineInfo("t", "Łódź wzorzec", MachineState.SHUTOFF, 1, 1024, True))

    def shown() -> set[str]:
        return {u for u in ml.uuids() if not ml._items[u].isHidden()}

    assert shown() == {"u1", "w", "t"}
    ml.search.setText(" WIN ")
    assert shown() == {"w"} and ml._templates_label.isHidden()
    ml.search.returnPressed.emit()
    assert ml.current_uuid() == "w"
    ml.upsert(MachineInfo("n", "Nowa", MachineState.SHUTOFF, 1, 1024))   # doszła w trakcie
    assert shown() == {"w"}
    ml.search.setText("łódź")
    assert shown() == {"t"} and not ml._templates_label.isHidden()
    ml.search.setText("xyz")
    assert shown() == set() and not ml._nothing.isHidden()
    ml.search.returnPressed.emit()
    assert ml.current_uuid() == "w"                    # nic nie znaleziono: wybór zostaje
    ml.select("n")                                     # program wybiera ukrytą: szukanie znika
    assert ml.search.text() == "" and len(shown()) == 4


def test_note_roundtrip(conn: LibvirtConnection) -> None:
    uuid = _uuid(conn)
    assert machines.get_details(conn, uuid).note == ""
    machines.set_note(conn, uuid, " Serwer <test> & \x1b\ndruga linia ")
    assert machines.get_details(conn, uuid).note == "Serwer <test> & \ndruga linia"
    dom = conn.raw.lookupByUUIDString(uuid)
    dom.create()
    machines.set_note(conn, uuid, "nowa")              # także na działającej, od razu widoczna
    assert machines.get_details(conn, uuid).note == "nowa"
    dom.destroy()
    assert machines.get_details(conn, uuid).note == "nowa"
    machines.set_note(conn, uuid, "")
    assert machines.get_details(conn, uuid).note == ""


def test_note_editor_keeps_unsaved_text(window: Any) -> None:
    window._on_selected("u1")
    info = window.machine_list.info("u1")
    page = window.details.general_page
    saved: list[str] = []
    window.details.note_requested.disconnect()
    window.details.note_requested.connect(saved.append)

    def refresh(note: str) -> None:
        window.details.set_details(MachineDetails(info, (), (), True, False, None, note=note))

    refresh("stara")
    assert page.note.toPlainText() == "stara" and not page.b_note.isEnabled()
    page.note.setPlainText("w trakcie pisania")
    refresh("stara")                                   # odświeżenie co 5 s nie kasuje tekstu
    assert page.note.toPlainText() == "w trakcie pisania" and page.b_note.isEnabled()
    page.b_note.click()
    assert saved == ["w trakcie pisania"]
    refresh("w trakcie pisania")
    assert not page.b_note.isEnabled()
    general = window.details.summary.sections["general"]
    assert "w trakcie pisania" in general.values()
    refresh("a\nb\nc\nd\ne")
    assert "a\nb\nc\nd…" in general.values()            # długa skrócona w Szczegółach
