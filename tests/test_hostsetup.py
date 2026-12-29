"""Pierwsze uruchomienie: grupa libvirt, usługa, kopia /etc/group, ponowne uruchomienie."""

from __future__ import annotations

import grp
import pwd
import sys
from pathlib import Path

import pytest

from kvimo.core import hostsetup
from kvimo.core.hostsetup import Change, GroupState, SetupError

GID = 4242


@pytest.fixture
def fake_group(monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    """Grupa libvirt z podanymi członkami; konto "jan" z własną grupą główną."""
    members: list[str] = []

    def getgrnam(name: str) -> grp.struct_group:
        if name != "libvirt":
            raise KeyError(name)
        return grp.struct_group(("libvirt", "x", GID, members))

    monkeypatch.setattr(hostsetup.grp, "getgrnam", getgrnam)
    monkeypatch.setattr(hostsetup.pwd, "getpwnam",
                        lambda n: pwd.struct_passwd((n, "x", 1000, 1000, "", "/home/" + n, "/bin/sh")))
    return members


def test_group_states(fake_group: list[str]) -> None:
    assert hostsetup.group_state("jan", [1000]) is GroupState.NOT_MEMBER
    fake_group.append("jan")
    assert hostsetup.group_state("jan", [1000]) is GroupState.NEEDS_RELOGIN   # sesja sprzed zmiany
    assert hostsetup.group_state("jan", [1000, GID]) is GroupState.MEMBER


def test_group_from_sg_counts(fake_group: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    # Po `sg libvirt` grupa jest główną grupą procesu, a nie ma jej w getgroups().
    fake_group.append("jan")
    monkeypatch.setattr(hostsetup.os, "getgroups", lambda: [1000])
    monkeypatch.setattr(hostsetup.os, "getegid", lambda: GID)
    assert hostsetup.group_state("jan") is GroupState.MEMBER
    monkeypatch.setattr(hostsetup.os, "getegid", lambda: 1000)
    assert hostsetup.group_state("jan") is GroupState.NEEDS_RELOGIN


def test_no_group(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hostsetup.grp, "getgrnam", lambda n: (_ for _ in ()).throw(KeyError(n)))
    assert hostsetup.group_state("jan", [1000]) is GroupState.NO_GROUP


def test_only_system_uri_needs_group() -> None:
    assert hostsetup.needs_group_check("qemu:///system")
    assert not hostsetup.needs_group_check("test:///default")
    assert not hostsetup.needs_group_check("qemu:///session")


def _fake_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    """Programy pod stałymi ścieżkami, niezależnie od komputera z testami."""
    monkeypatch.setattr(hostsetup, "admin_tool", lambda name: f"/usr/sbin/{name}")


def test_changes_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_tools(monkeypatch)
    change = hostsetup.add_to_group_change("jan")
    assert change.preview() == "pkexec /usr/sbin/usermod -aG libvirt jan"
    assert change.undo_preview() == "pkexec /usr/sbin/gpasswd -d jan libvirt"
    service = hostsetup.start_service_change()
    assert service.preview() == "pkexec /usr/sbin/systemctl enable --now libvirtd.service"
    assert "disable" in service.undo_preview()


def test_admin_tool_finds_sbin_outside_path(tmp_path: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    # Zwykłe konto Debiana nie ma /usr/sbin w PATH; pkexec z samą nazwą kończy się kodem 127.
    sbin = tmp_path / "sbin"
    sbin.mkdir()
    tool = sbin / "usermod"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setattr(hostsetup, "_ADMIN_DIRS", (str(sbin),))
    assert hostsetup.admin_tool("usermod") == str(tool)
    assert hostsetup.admin_tool("sh").startswith("/")          # z PATH, pełna ścieżka
    assert hostsetup.admin_tool("nie-ma-takiego") == "nie-ma-takiego"


def test_backup_group_file(tmp_path: Path) -> None:
    source = tmp_path / "group"
    source.write_text("libvirt:x:4242:jan\n")
    backup = hostsetup.backup_group_file(source)
    assert backup.read_text() == "libvirt:x:4242:jan\n"
    assert backup.parent == hostsetup.backup_folder()      # ~/.config/kvimo/kopie (izolowane w testach)


def test_run_results() -> None:
    hostsetup._run(Change(("true",), ("true",)))                      # sukces: bez wyjątku
    with pytest.raises(SetupError) as err:
        hostsetup._run(Change(("sh", "-c", "exit 126"), ("true",)))  # zamknięte okno hasła
    assert err.value.cancelled
    with pytest.raises(SetupError) as err:
        hostsetup._run(Change(("sh", "-c", "echo zle >&2; exit 1"), ("true",)))
    assert not err.value.cancelled and "zle" in err.value.details
    with pytest.raises(SetupError) as err:                          # błąd pkexec, nie anulowanie
        hostsetup._run(Change(("sh", "-c", "echo 'Cannot run program usermod' >&2; exit 127"),))
    assert not err.value.cancelled and "Cannot run program" in err.value.details


def test_relaunch_command() -> None:
    assert hostsetup.relaunch_command(["/usr/bin/kvimo", "--debug"]) == [
        "sg", "libvirt", "-c", "/usr/bin/kvimo --debug"]
    # Z kodu źródłowego (python -m kvimo): argv[0] to ścieżka do __main__.py.
    cmd = hostsetup.relaunch_command(["/src/kvimo/__main__.py", "--uri", "qemu:///system"])
    assert cmd[:3] == ["sg", "libvirt", "-c"]
    assert cmd[3] == f"{sys.executable} -m kvimo --uri qemu:///system"


# --- okno: strona połączenia -------------------------------------------------------

def _window(monkeypatch: pytest.MonkeyPatch, state: GroupState, pkexec: bool = True):  # noqa: ANN202
    from kvimo.ui.main_window import MainWindow
    monkeypatch.setattr(hostsetup, "group_state", lambda *a, **k: state)
    monkeypatch.setattr(hostsetup, "pkexec_available", lambda: pkexec)
    monkeypatch.setattr(hostsetup, "current_user", lambda: "jan")
    return MainWindow(uri="qemu:///system", autoconnect=False)


def test_not_member_shows_fix_before_connecting(app, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    w = _window(monkeypatch, GroupState.NOT_MEMBER)
    w.connect_libvirt()
    assert w._thread is None                                   # nie łączy (bez pytania o hasło)
    assert "grupy libvirt" in w._body.text() and "jan" in w._body.text()
    assert w._fix_button.isVisibleTo(w) and w._fix_action == "group"
    assert w._retry_force                                      # "Połącz mimo to"


def test_needs_relogin_offers_relaunch(app, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    from kvimo.core.connection import ConnectionFailed, ConnectionProblem
    w = _window(monkeypatch, GroupState.NEEDS_RELOGIN)
    # Najpierw próba połączenia: polkit na Debianie wpuszcza członka z /etc/group.
    assert not w._group_blocks_connection()
    # Dopiero odmowa dostępu pokazuje ponowne uruchomienie.
    w.show_failed(ConnectionFailed(ConnectionProblem.PERMISSION_DENIED, "odmowa"))
    assert w._fix_action == "relaunch"
    assert not w._retry_button.isVisibleTo(w)


def test_without_pkexec_only_instructions(app, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    w = _window(monkeypatch, GroupState.NOT_MEMBER, pkexec=False)
    w.connect_libvirt()
    assert not w._fix_button.isVisibleTo(w)
    assert "sudo usermod -aG libvirt jan" in w._hint.text()


def test_service_fix_after_failure(app, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    from kvimo.core.connection import ConnectionFailed, ConnectionProblem
    w = _window(monkeypatch, GroupState.MEMBER)
    w.show_failed(ConnectionFailed(ConnectionProblem.SERVICE_UNAVAILABLE, "brak gniazda"))
    assert w._fix_action == "service" and w._fix_button.isVisibleTo(w)
    w.show_connecting()                                        # nowa próba chowa przycisk
    assert not w._fix_button.isVisibleTo(w)


# --- start maszyny bez dostępu do KVM -------------------------------------------------

QEMU_ERROR = ("internal error: QEMU unexpectedly closed the monitor (vm='x'): qemu-system-x86_64: "
              "-accel kvm: Could not access KVM kernel module: No such file or directory\n"
              "qemu-system-x86_64: -accel kvm: failed to initialize kvm: No such file or directory")


def test_kvm_error_is_recognized(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from kvimo.core import machines
    from kvimo.ui.dialogs import describe_error

    class FakeError(Exception):
        def get_error_code(self) -> int:
            return 1

        def get_error_message(self) -> str:
            return QEMU_ERROR

    monkeypatch.setattr(machines, "_libvirt", lambda: SimpleNamespace(
        libvirtError=FakeError, VIR_ERR_INTERNAL_ERROR=1))

    def start() -> None:
        raise FakeError

    with pytest.raises(machines.MachineError) as caught:
        machines.call("Start", start)
    assert caught.value.problem is machines.MachineProblem.KVM_UNAVAILABLE
    assert "KVM" in describe_error(caught.value)[0]


def test_kvm_repair_flow(app, monkeypatch: pytest.MonkeyPatch,  # noqa: ANN001
                         shown_errors: list[tuple[str, str]]) -> None:
    from kvimo.core import hardware
    from kvimo.core.machines import MachineError, MachineProblem
    from kvimo.hw.probe import KvmState
    from kvimo.ui.dialogs import ConfirmDialog

    _fake_tools(monkeypatch)
    w = _window(monkeypatch, GroupState.MEMBER)
    w._connection = object()
    states: list[KvmState] = []
    ran: list[str] = []
    starts: list[int] = []
    answer = [1]
    monkeypatch.setattr(w, "run_task", lambda fn, done=None, err=None: done(fn()))
    monkeypatch.setattr(hardware, "kvm_state", lambda _c: states.pop(0))
    monkeypatch.setattr(hostsetup, "apply_kvm_repair", lambda c: ran.append(c.preview()))
    monkeypatch.setattr(ConfirmDialog, "exec", lambda self: answer[0])
    exc = MachineError(MachineProblem.KVM_UNAVAILABLE, QEMU_ERROR)

    def explain(*found: KvmState) -> None:
        states[:] = found
        w._explain_kvm(w._connection, exc, lambda: starts.append(1))

    explain(KvmState.DENIED, KvmState.OK)                       # naprawa i ponowny start
    assert ran == ["pkexec /usr/sbin/udevadm trigger --action=add --settle /dev/kvm"] and starts == [1]
    explain(KvmState.DENIED, KvmState.DENIED)                   # system nie przywrócił praw
    assert len(ran) == 2 and starts == [1] and len(shown_errors) == 1
    answer[0] = 0
    explain(KvmState.DENIED)                                    # bez zgody nic się nie dzieje
    assert len(ran) == 2 and len(shown_errors) == 1
    explain(KvmState.MISSING)
    explain(KvmState.OK)
    assert len(ran) == 2 and starts == [1] and len(shown_errors) == 3
    monkeypatch.setattr(hostsetup, "pkexec_available", lambda: False)
    explain(KvmState.DENIED)
    assert len(ran) == 2 and len(shown_errors) == 4             # samo polecenie do wpisania
    w._connection = None
    w.close()
