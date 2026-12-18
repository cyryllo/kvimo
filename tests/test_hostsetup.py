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


def test_no_group(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hostsetup.grp, "getgrnam", lambda n: (_ for _ in ()).throw(KeyError(n)))
    assert hostsetup.group_state("jan", [1000]) is GroupState.NO_GROUP


def test_only_system_uri_needs_group() -> None:
    assert hostsetup.needs_group_check("qemu:///system")
    assert not hostsetup.needs_group_check("test:///default")
    assert not hostsetup.needs_group_check("qemu:///session")


def test_changes_preview() -> None:
    change = hostsetup.add_to_group_change("jan")
    assert change.preview() == "pkexec usermod -aG libvirt jan"
    assert change.undo_preview() == "pkexec gpasswd -d jan libvirt"
    service = hostsetup.start_service_change()
    assert service.preview() == "pkexec systemctl enable --now libvirtd.service"
    assert "disable" in service.undo_preview()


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
    w = _window(monkeypatch, GroupState.NEEDS_RELOGIN)
    w.connect_libvirt()
    assert w._thread is None and w._fix_action == "relaunch"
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
