"""Testy programów z Windows: agent, lista, przygotowanie, portfel, skróty i FreeRDP."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from kvimo.core import agent, rdp, settings, shortcuts, wallet, winapps, winsession
from kvimo.core.machines import MachineError, MachineProblem
from kvimo.core.wallet import Login
from kvimo.core.winapps import WindowsApp

UUID = "11111111-2222-3333-4444-555555555555"
CAD = WindowsApp("FreeCAD", r"C:\Program Files\FreeCAD\freecad.exe", "", "FreeCAD", b"PNG")


# --- agent ------------------------------------------------------------------------

class FakeAgent:
    """Udaje qemuAgentCommand: zapisuje pytania i oddaje przygotowany wynik."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, **result: Any) -> None:
        self.asked: list[dict[str, Any]] = []
        self.result = {"exited": True, "exitcode": 0, **result}
        self.waits = 1
        monkeypatch.setitem(sys.modules, "libvirt_qemu",
                            SimpleNamespace(qemuAgentCommand=self.command))
        monkeypatch.setattr(agent, "lookup", lambda _conn, _uuid: object())
        monkeypatch.setattr(agent, "call", lambda _what, action, quiet=False: action())
        monkeypatch.setattr(agent, "POLL_S", 0)

    def command(self, _dom: object, text: str, _timeout: int, _flags: int) -> str:
        request = json.loads(text)
        self.asked.append(request)
        if request["execute"] == "guest-exec":
            return json.dumps({"return": {"pid": 7}})
        if request["execute"] == "guest-exec-status" and self.waits:
            self.waits -= 1
            return json.dumps({"return": {"exited": False}})
        return json.dumps({"return": self.result})


def _b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def test_powershell_sends_data_outside_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeAgent(monkeypatch, **{"out-data": _b64("\ufeffzażółć\r\n")})
    assert agent.powershell(None, UUID, "'x'", {"password": "tajne'\"ą"}) == "zażółć"
    args = fake.asked[0]["arguments"]
    script = base64.b64decode(args["arg"][-1]).decode("utf-16-le")
    assert script.endswith("'x'") and "tajne" not in script
    assert json.loads(base64.b64decode(args["input-data"])) == {"password": "tajne'\"ą"}
    assert base64.b64decode(args["input-data"]).isascii()


def test_powershell_error_is_readable(monkeypatch: pytest.MonkeyPatch) -> None:
    xml = '#< CLIXML\r\n<Objs><S S="Error">Nie &lt;ma&gt;_x000D__x000A_</S><S S="Error">pliku</S></Objs>'
    FakeAgent(monkeypatch, exitcode=1, **{"err-data": _b64(xml)})
    with pytest.raises(agent.ScriptFailed, match="^Nie <ma>\npliku$"):
        agent.powershell(None, UUID, "x")


def test_powershell_gives_up_after_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeAgent(monkeypatch).waits = 10**9
    with pytest.raises(agent.ScriptFailed):
        agent.powershell(None, UUID, "x", timeout=0)


def test_agent_not_answering(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeAgent(monkeypatch)

    def broken(*_args: object, **_kwargs: object) -> None:
        raise MachineError(MachineProblem.UNKNOWN, "agent is not connected")

    monkeypatch.setattr(agent, "call", broken)
    assert not agent.ready(None, UUID)


# --- programy i przygotowanie --------------------------------------------------------

def _answers(monkeypatch: pytest.MonkeyPatch, *answers: str) -> list[tuple[str, dict[str, Any]]]:
    calls: list[tuple[str, dict[str, Any]]] = []
    queue = list(answers)

    def powershell(_conn: object, _uuid: str, script: str,
                   data: dict[str, Any] | None = None, timeout: float = 60) -> str:
        calls.append((script, data or {}))
        return queue.pop(0)

    monkeypatch.setattr(winapps.agent, "powershell", powershell)
    return calls


def _state(account: str = "", own: bool = False, edition: str = "Professional") -> str:
    return json.dumps({"edition": edition, "rdp": True, "account": account, "own": own})


def test_parse_apps_sorts_and_removes_duplicates() -> None:
    def item(name: str, path: str, icon: str = "") -> dict[str, str]:
        return {"name": name, "folder": "", "path": path, "args": "", "icon": icon}

    apps = winapps.parse_apps(json.dumps([
        item("Regedit", r"C:\WINDOWS\regedit.exe"), item("Word", r"C:\Office\word.exe", _b64("P")),
        item("Word", r"C:\Office\WORD.EXE"), item("Atom", r"C:\Atom\atom.exe", "%zepsute%")]))
    assert [a.name for a in apps] == ["Atom", "Word", "Regedit"]
    assert (apps[0].icon, apps[1].icon) == (b"", b"P")
    assert winapps.parse_apps("") == []


def test_command_quotes_the_path() -> None:
    assert CAD.command == r'"C:\Program Files\FreeCAD\freecad.exe"'
    assert WindowsApp("E", r"C:\e.exe", "--a b").command == r'"C:\e.exe" --a b'


def test_store_app_is_opened_by_name() -> None:
    app = WindowsApp("Paint", "shell:AppsFolder\\Microsoft.Paint_8wekyb3d8bbwe!App")
    assert app.command == app.path


def test_windows_scripts_fit_together() -> None:
    scripts = winsession.START_SCRIPT + winsession.SESSION_SCRIPT
    assert scripts.isascii()                    # VBScript czyta plik według strony kodowej
    assert "{DIR}" not in scripts and r"C:\ProgramData\Kvimo\session.ps1" in scripts
    assert f"Left(cmd, {len(winsession.PACKAGED)})" in winsession.START_SCRIPT
    # Kod, po którym start.vbs wylogowuje, musi być tym, którym kończy się session.ps1.
    assert "code <> 7" in winsession.START_SCRIPT
    assert winsession.SESSION_SCRIPT.rstrip().endswith("exit 7")


def test_home_edition_has_no_rdp(monkeypatch: pytest.MonkeyPatch) -> None:
    _answers(monkeypatch, _state(edition="Core"), _state())
    assert not winapps.state(None, UUID).supports_rdp
    assert winapps.state(None, UUID).supports_rdp


def test_prepare_new_and_own_account(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _answers(monkeypatch, _state(), "OK", _state(), "OK")
    winapps.prepare(None, UUID, password="sekret")
    assert calls[1][1]["password"] == "sekret" and calls[1][1]["account"] == "kvimo"
    winapps.prepare(None, UUID, "Jan", "sekret", own=True)
    # Cudzego hasła nie zmieniamy, więc w ogóle go nie wysyłamy.
    assert "password" not in calls[3][1]


def test_prepare_other_account_undoes_the_old_one(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _answers(monkeypatch, _state("kvimo"), "OK", "OK", _state("JAN", True), "OK")
    winapps.prepare(None, UUID, "Jan", own=True)
    assert [c[0] for c in calls] == [winapps._STATE, winapps._UNDO, winapps._PREPARE]
    winapps.prepare(None, UUID, "Jan", own=True)   # to samo konto: bez cofania
    assert calls[-1][0] == winapps._PREPARE


@pytest.mark.parametrize(("answer", "error"), [("NO_ACCOUNT", winapps.AccountMissing),
                                               ("TAKEN", winapps.AccountTaken)])
def test_prepare_problems(monkeypatch: pytest.MonkeyPatch, answer: str,
                          error: type[Exception]) -> None:
    _answers(monkeypatch, _state(), answer)
    with pytest.raises(error):
        winapps.prepare(None, UUID, password="x")


def test_choose(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _answers(monkeypatch, "OK aa:bb", "ADDED aa:bb", "BUSY Jan Kowalski", "OTHER kvimo")
    assert winapps.choose(None, UUID, CAD.command) == ("aa:bb", False)
    assert winapps.choose(None, UUID, CAD.command, connected=True) == ("aa:bb", True)
    assert [c[1]["connected"] for c in calls] == [False, True]
    # Każde otwarcie niesie bieżące skrypty: nowa wersja Kvimo działa bez ponownego przygotowania.
    assert calls[0][1]["start"] == winsession.START_SCRIPT
    with pytest.raises(winapps.DesktopBusy, match="Jan Kowalski"):
        winapps.choose(None, UUID, CAD.command)
    with pytest.raises(winapps.OtherAppOpen):
        winapps.choose(None, UUID, CAD.command)


def test_new_password_is_random_and_complex() -> None:
    first, second = winapps.new_password(), winapps.new_password()
    assert first != second and len(first) == 28
    assert any(c.isdigit() for c in first) and any(c.isupper() for c in first)


# --- portfel ------------------------------------------------------------------------

def test_wallet_keeps_password_out_of_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    stored: dict[str, str] = {}
    commands: list[list[str]] = []

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        commands.append(cmd)
        key = cmd[-1]
        if cmd[1] == "store":
            stored[key] = kwargs["input"]
        elif cmd[1] == "clear":
            stored.pop(key, None)
        return subprocess.CompletedProcess(cmd, 0 if key in stored else 1, stored.get(key, ""), "")

    monkeypatch.setattr(wallet.subprocess, "run", run)
    wallet.save(UUID, "Windows 11", Login("Jan", 'ha"sło'))
    assert wallet.load(UUID) == Login("Jan", 'ha"sło')
    wallet.forget(UUID)
    assert wallet.load(UUID) is None
    assert not any("sło" in part for cmd in commands for part in cmd)
    assert "sło" not in repr(Login("Jan", 'ha"sło'))


def test_wallet_problem(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wallet.subprocess, "run", lambda cmd, **_k:
                        subprocess.CompletedProcess(cmd, 1, "", "no such service"))
    with pytest.raises(wallet.WalletUnavailable):
        wallet.load(UUID)
    with pytest.raises(wallet.WalletUnavailable):
        wallet.save(UUID, "x", Login("a", "b"))


# --- skróty -------------------------------------------------------------------------

@pytest.fixture()
def data_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(shortcuts.shutil, "which", lambda _name: "/usr/bin/kvimo")
    return tmp_path


def test_shortcut_round_trip(data_home: Path) -> None:
    saved = shortcuts.remember(UUID, CAD)
    assert shortcuts.load(saved.id) == saved
    assert not shortcuts.in_menu(saved.id)
    shortcuts.add_to_menu(saved, "Windows 11")
    text = shortcuts.desktop_path(saved.id).read_text(encoding="utf-8")
    assert f"Exec=/usr/bin/kvimo --open-app {saved.id}\n" in text
    assert "Name=FreeCAD\n" in text and f"Icon={shortcuts.icon_path(saved.id)}\n" in text
    assert shortcuts.remove_machine("inna") == 0 and shortcuts.in_menu(saved.id)
    assert shortcuts.remove_machine(UUID) == 1
    assert not shortcuts.in_menu(saved.id) and shortcuts.load(saved.id) is None


def test_shortcut_name_cannot_add_lines(data_home: Path) -> None:
    saved = shortcuts.remember(UUID, WindowsApp("Zły\nExec=rm \\", r"C:\x.exe"))
    lines = shortcuts.desktop_entry(saved, "W").splitlines()
    assert "Name=Zły Exec=rm \\\\" in lines
    assert len([line for line in lines if line.startswith("Exec=")]) == 1


@pytest.mark.parametrize("bad", ["", "../../etc/passwd", "x" * 16])
def test_shortcut_rejects_strange_ids(data_home: Path, bad: str) -> None:
    assert shortcuts.load(bad) is None


# --- FreeRDP i ustawienia --------------------------------------------------------------

def test_freerdp_arguments() -> None:
    args = rdp.freerdp_arguments(rdp.Session("10.0.0.5", Login("Jan", "a b\n/v:zly"), "aa:bb",
                                             "FreeCAD", "kvimo-app-1", (800, 600), "/home/j/Moje"))
    assert "/cert:deny,fingerprint:sha256:aa:bb" in args and "/size:800x600" in args
    assert "/drive:Linux,/home/j/Moje" in args and "/wm-class:kvimo-app-1" in args
    assert not any("\n" in a for a in args)


def test_open_session_gives_password_by_stdin(tmp_path: Path,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "xfreerdp3"
    fake.write_text('#!/bin/sh\necho "polecenie: $*"\ncat\nexit 134\n')
    fake.chmod(0o755)
    monkeypatch.setattr(rdp.shutil, "which", lambda _name: str(fake))
    proc = rdp.open_session(rdp.Session("10.0.0.5", Login("Jan", "tajne")))
    assert proc.stdout is not None
    first, *rest = proc.stdout.read().splitlines()
    assert first == "polecenie: /args-from:stdin" and "/p:tajne" in rest
    assert rdp.end_problem(proc.wait()) is rdp.SessionProblem.LOGIN
    monkeypatch.setattr(rdp.shutil, "which", lambda _name: None)
    with pytest.raises(rdp.ClientMissing):
        rdp.open_session(rdp.Session("10.0.0.5", Login("Jan", "tajne")))


def test_end_problem() -> None:
    assert [rdp.end_problem(c) for c in (0, 12, -15)] == [None] * 3
    assert rdp.end_problem(143) is rdp.SessionProblem.CERTIFICATE
    assert rdp.end_problem(147) is rdp.SessionProblem.CONNECTION
    assert rdp.end_problem(200) is rdp.SessionProblem.OTHER


def test_preferred_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rdp.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert rdp.client_command("h", "remmina")[0] == "/usr/bin/remmina"
    assert rdp.client_command("h")[0] == "/usr/bin/krdc"
    assert rdp.installed_clients() == ["krdc", "remmina", "xfreerdp3"]


def test_settings_keep_rdp_client_and_folder(tmp_path: Path) -> None:
    path = tmp_path / "s.toml"
    folder = '/home/jan/Moje "ważne" \\ pliki'
    settings.save(settings.Settings(rdp_client="xfreerdp3", apps_folder=folder), path)
    read = settings.load(path)
    assert (read.rdp_client, read.apps_folder) == ("xfreerdp3", folder)
    path.write_text('rdp_client = "rm"\napps_folder = 5\n')
    assert (settings.load(path).rdp_client, settings.load(path).apps_folder) == ("", None)
