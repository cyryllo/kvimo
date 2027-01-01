"""Testy otwierania programów z Windows: przebieg, zakładka "Programy" i małe okno."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

import pytest
from PyQt6.QtWidgets import QApplication

from kvimo.core import openapp, rdp, settings, shortcuts, winapps
from kvimo.core.machines import MachineError, MachineInfo, MachineProblem, MachineState
from kvimo.core.openapp import AppsView, Step
from kvimo.core.shortcuts import SavedApp
from kvimo.core.wallet import Login, WalletUnavailable
from kvimo.core.winapps import WindowsApp, WindowsState
from kvimo.ui import apps_text
from kvimo.ui.app_launcher import AppLauncher
from kvimo.ui.apps_page import AppsPage, LoginDialog

UUID = "11111111-2222-3333-4444-555555555555"
WIN = "http://microsoft.com/win/11"
CAD = WindowsApp("FreeCAD", r"C:\FreeCAD\freecad.exe")
REGEDIT = WindowsApp("Registry Editor", r"C:\WINDOWS\regedit.exe")
SAVED = SavedApp("0" * 16, UUID, "FreeCAD", CAD.command)
READY = AppsView(True, WindowsState("Professional", True, "kvimo", False), True, (CAD, REGEDIT))


# --- przebieg otwierania ----------------------------------------------------------------

@pytest.fixture()
def flow(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Udawana maszyna: zapisuje kolejność kroków."""
    f = SimpleNamespace(steps=[], state=MachineState.SHUTOFF, agent=[False, True], session=None,
                        login=Login("kvimo", "h"))
    monkeypatch.setattr(openapp, "POLL_S", 0)
    monkeypatch.setattr(openapp.wallet, "available", lambda: True)
    monkeypatch.setattr(openapp.wallet, "load", lambda _u: f.login)
    monkeypatch.setattr(openapp.machines, "lookup", lambda _c, _u: None)
    monkeypatch.setattr(openapp.machines, "domain_state", lambda _d: f.state)
    monkeypatch.setattr(openapp.machines, "start", lambda _c, _u: f.steps.append("start"))
    monkeypatch.setattr(openapp.agent, "ready",
                        lambda _c, _u: f.agent.pop(0) if len(f.agent) > 1 else f.agent[0])
    monkeypatch.setattr(openapp.rdp, "check", lambda _c, _u: rdp.RdpCheck("10.0.0.5"))
    monkeypatch.setattr(openapp.winapps, "choose",
                        lambda _c, _u, command, now: f.steps.append(command) or ("aa", now))
    f.connected = False      # czy okno z programami jest już otwarte
    monkeypatch.setattr(openapp.krdc, "connected", lambda _address, _table: f.connected)
    monkeypatch.setattr(openapp.winapps, "fingerprint", lambda _c, _u: "bb")
    monkeypatch.setattr(openapp.rdp, "open_session",
                        lambda session: setattr(f, "session", session) or "proces")
    return f


def test_open_app_starts_machine_and_connects(flow: SimpleNamespace) -> None:
    seen: list[Step] = []
    assert openapp.open_app(None, SAVED, (800, 600), "/f", seen.append) == "proces"
    assert flow.steps == ["start", CAD.command]
    assert seen == [Step.STARTING, Step.WAITING, Step.CONNECTING]
    assert (flow.session.address, flow.session.fingerprint, flow.session.folder) == (
        "10.0.0.5", "aa", "/f")
    assert flow.session.window_class == shortcuts.window_class(SAVED.id)


def test_open_running_machine_does_not_start_it(flow: SimpleNamespace) -> None:
    flow.state = MachineState.RUNNING
    openapp.open_app(None, SAVED, (800, 600))
    assert flow.steps == [CAD.command]


@pytest.mark.parametrize("client", ["", "krdc"])
def test_next_program_joins_the_open_window(flow: SimpleNamespace, client: str) -> None:
    flow.state, flow.connected = MachineState.RUNNING, True
    assert openapp.open_app(None, SAVED, (800, 600), client=client) is None
    assert flow.steps == [CAD.command] and flow.session is None


def test_desktop_does_not_use_the_kvimo_account(flow: SimpleNamespace) -> None:
    desktop = shortcuts.desktop_session(UUID)
    with pytest.raises(openapp.NoLogin):
        openapp.open_app(None, desktop, (800, 600))
    openapp.open_app(None, desktop, (800, 600), login=Login("Jan", "x"))
    assert flow.session.login.account == "Jan" and flow.session.fingerprint == "bb"
    assert CAD.command not in flow.steps
    flow.login = Login("Ola", "x")   # własne konto z portfela wystarcza
    openapp.open_app(None, desktop, (800, 600))
    assert flow.session.login.account == "Ola"


def test_open_app_problems(flow: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(openapp, "WINDOWS_TIMEOUT_S", -1)
    flow.agent = [False]
    with pytest.raises(openapp.WindowsSilent):
        openapp.open_app(None, SAVED, (1, 1))
    with pytest.raises(openapp.Cancelled):
        openapp.open_app(None, SAVED, (1, 1), cancelled=lambda: True)
    flow.agent = [True]
    monkeypatch.setattr(openapp, "RDP_TIMEOUT_S", -1)
    monkeypatch.setattr(openapp.rdp, "check", lambda _c, _u: rdp.RdpCheck())
    with pytest.raises(openapp.NoRdp):
        openapp.open_app(None, SAVED, (1, 1))
    flow.login = None
    with pytest.raises(openapp.NoLogin):
        openapp.open_app(None, SAVED, (1, 1))


def test_view(flow: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    flow.agent = [False]
    assert openapp.view(None, UUID) == AppsView(False)
    flow.agent = [True]
    monkeypatch.setattr(openapp.winapps, "state", lambda _c, _u: READY.state)
    monkeypatch.setattr(openapp.winapps, "list_apps", lambda _c, _u, _a: [CAD])
    assert openapp.view(None, UUID).prepared
    # Konto w portfelu inne niż przygotowane w Windows: trzeba przygotować od nowa.
    flow.login = Login("Jan", "x")
    assert not openapp.view(None, UUID).prepared


def test_prepare_does_not_touch_windows_without_wallet(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object) -> None:
        raise WalletUnavailable("brak")

    prepared: list[object] = []
    monkeypatch.setattr(openapp.wallet, "save", broken)
    monkeypatch.setattr(openapp.winapps, "prepare", lambda *a, **_k: prepared.append(a))
    with pytest.raises(WalletUnavailable):
        openapp.prepare_kvimo_account(None, UUID, "Windows 11")
    assert not prepared


# --- zakładka ------------------------------------------------------------------------

def test_page_states(app: QApplication) -> None:
    page = AppsPage()
    page.set_off()
    assert not page.b_start.isHidden() and page.scroll.isHidden()
    page.set_view(AppsView(False), lambda _a: False)
    assert not page.b_refresh.isHidden() and page.b_prepare.isHidden()
    page.set_view(AppsView(True, WindowsState("Core", False, "", False)), lambda _a: False)
    assert page.b_prepare.isHidden() and page.b_own.isHidden()
    page.set_view(AppsView(True, WindowsState("Professional", True, "", False)), lambda _a: False)
    assert not page.b_prepare.isHidden() and not page.b_own.isHidden()


def test_page_list(app: QApplication) -> None:
    page = AppsPage()
    page.set_view(READY, lambda a: a == CAD)
    assert page.visible_names() == ["FreeCAD"]      # narzędzia Windows są schowane
    page.search.setText("regis")
    assert page.visible_names() == ["Registry Editor"]
    page.search.clear()
    page.tools.setChecked(True)
    assert len(page.visible_names()) == 2
    menu: list[tuple[str, bool]] = []
    opened: list[str] = []
    page.menu_requested.connect(lambda a, add: menu.append((a.name, add)))
    page.open_requested.connect(lambda a: opened.append(a.name))
    for row in page._rows:
        row.b_menu.click()
        row.b_open.click()
    assert menu == [("FreeCAD", False), ("Registry Editor", True)]
    assert opened == ["FreeCAD", "Registry Editor"]


def test_login_dialog_needs_a_password(app: QApplication) -> None:
    dialog = LoginDialog(None, "opis")
    dialog.account.setText(" Jan ")
    assert not dialog.b_ok.isEnabled()
    dialog.password.setText(" h ")
    assert dialog.b_ok.isEnabled() and dialog.login() == Login("Jan", " h ")


@pytest.mark.parametrize("exc", [
    rdp.ClientMissing(), WalletUnavailable("x"), openapp.WindowsSilent(), openapp.NoLogin(),
    openapp.NoRdp(rdp.RdpCheck()), winapps.AccountMissing("Jan"), winapps.AccountTaken("kvimo"),
    winapps.DesktopBusy("Jan"), winapps.OtherAppOpen("kvimo")])
def test_every_problem_has_a_sentence(exc: Exception) -> None:
    text = apps_text.describe(exc)
    assert text is not None and all(text) and "{" not in "".join(text)


def test_libvirt_errors_use_the_common_text() -> None:
    assert apps_text.describe(MachineError(MachineProblem.NOT_FOUND, "x")) is None


# --- okno główne -----------------------------------------------------------------------

@pytest.fixture()
def window(app: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Any:
    from kvimo.ui.main_window import MainWindow

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    w = MainWindow(autoconnect=False)
    w._connection = object()
    monkeypatch.setattr(w, "run_task", lambda work, done=None, error=None: _now(work, done, error))
    yield w
    w._connection = None
    w._quitting = True
    w.close()


def _now(work: Any, done: Any, error: Any) -> None:
    try:
        result = work()
    except Exception as exc:  # noqa: BLE001
        error(exc)
    else:
        if done is not None:
            done(result)


def test_tab_only_for_windows(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(openapp, "view", lambda _c, _u: READY)
    details = window.details
    tab = details.tabs.indexOf(details.apps_page)
    details.set_info(MachineInfo("l", "Debian", MachineState.RUNNING, 2, 2048))
    assert not details.tabs.isTabVisible(tab)
    details.set_info(MachineInfo(UUID, "Win", MachineState.RUNNING, 2, 2048, os_id=WIN))
    assert details.tabs.isTabVisible(tab)
    details.tabs.setCurrentWidget(details.apps_page)
    assert details.apps_page.visible_names() == ["FreeCAD"]
    details.set_info(MachineInfo(UUID, "Win", MachineState.SHUTOFF, 2, 2048, os_id=WIN))
    assert not details.apps_page.b_start.isHidden()


def test_menu_and_open_buttons(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from kvimo.ui.window import apps

    monkeypatch.setattr(openapp, "view", lambda _c, _u: READY)
    window.details.set_info(MachineInfo(UUID, "Win", MachineState.RUNNING, 2, 2048, os_id=WIN))
    app_id = shortcuts.app_id(UUID, CAD)
    window._apps_menu(CAD, True)
    assert shortcuts.in_menu(app_id)
    window._apps_menu(CAD, False)
    assert not shortcuts.in_menu(app_id)
    started: list[list[str]] = []
    monkeypatch.setattr(apps.console, "start_detached", started.append)
    monkeypatch.setattr(apps.rdp, "installed_clients", lambda: [rdp.FREERDP])
    window._apps_open(CAD)
    assert started[0][-2:] == ["--open-app", app_id]


def test_rdp_button_uses_chosen_client(window: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from kvimo.ui.window import actions

    started: list[list[str]] = []
    opened: list[tuple[str, str]] = []
    monkeypatch.setattr(actions.console, "start_detached", started.append)
    monkeypatch.setattr(actions.rdp, "open_client", lambda a, c="": opened.append((a, c)))
    monkeypatch.setattr(actions.rdp, "installed_clients", lambda: ["krdc", rdp.FREERDP])
    window.settings = settings.Settings()
    window._launch_rdp(UUID, "10.0.0.5", "")
    assert opened == [("10.0.0.5", "")] and not started
    window.settings.rdp_client = rdp.FREERDP
    window._launch_rdp(UUID, "10.0.0.5", "")
    assert started[0][-2:] == ["--open-desktop", UUID]


# --- małe okno -------------------------------------------------------------------------

def _run_launcher(monkeypatch: pytest.MonkeyPatch, code: int | None) -> list[str]:
    import subprocess

    from kvimo.ui import app_launcher

    shown: list[str] = []
    monkeypatch.setattr(app_launcher.LibvirtConnection, "open", lambda _uri: None)
    monkeypatch.setattr(app_launcher, "ADDED_MS", 0)
    monkeypatch.setattr(app_launcher.openapp, "open_app", lambda *_a: None if code is None else subprocess.Popen(
        [sys.executable, "-c", f"raise SystemExit({code})"], stdout=subprocess.PIPE, text=True))
    monkeypatch.setattr(app_launcher, "ErrorDialog", lambda _p, title, _h, _d="": SimpleNamespace(
        exec=lambda: shown.append(title)))
    launcher = AppLauncher(SAVED, "test:///default")
    done: list[bool] = []
    monkeypatch.setattr(launcher, "_quit", lambda: done.append(True))
    launcher.start()
    application = QApplication.instance()
    for _ in range(300):
        application.processEvents()
        if done:
            break
        launcher._tasks.wait(20)
    assert done
    launcher.hide()
    return shown


def test_launcher_ends_quietly_after_logoff(app: QApplication,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run_launcher(monkeypatch, 12) == []


def test_launcher_ends_when_program_joined_the_open_window(
        app: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run_launcher(monkeypatch, None) == []


def test_launcher_shows_login_problem(app: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    assert len(_run_launcher(monkeypatch, 134)) == 1


def test_settings_dialog_saves_rdp_and_folder(app: QApplication) -> None:
    from kvimo.ui.settings_dialog import SettingsDialog

    saved = settings.Settings()
    dialog = SettingsDialog(None, saved, True, ["krdc"])
    dialog.apply_to(saved)
    assert (saved.rdp_client, saved.apps_folder) == ("", None)        # zostaje folder domyślny
    dialog.share_folder.setChecked(False)
    dialog.apply_to(saved)
    assert saved.apps_folder == ""
    assert saved.apps_client == ""
    dialog.apps_client.setCurrentIndex(dialog.apps_client.findData("krdc"))
    dialog.rdp_client.setCurrentIndex(dialog.rdp_client.findData("xfreerdp3"))
    dialog.share_folder.setChecked(True)
    dialog.folder.setText("/home/jan/Projekty")
    dialog.apply_to(saved)
    assert (saved.rdp_client, saved.apps_folder) == ("xfreerdp3", "/home/jan/Projekty")
    settings.save(saved)
    assert saved.apps_client == settings.load().apps_client == "krdc"


def test_exchange_folder_is_ready_from_the_start() -> None:
    fresh = settings.load()
    folder = settings.ensure_shared_folder(fresh)
    assert folder == settings.default_apps_folder() and settings.usable_folder(folder)
    for choice in ("", "/nie/ma/takiego"):       # wyłączony; wybrany, ale go nie ma
        settings.save(settings.Settings(apps_folder=choice))
        assert settings.ensure_shared_folder(settings.load()) == choice
    assert not settings.usable_folder("/nie/ma/takiego")


def test_folder_row_on_apps_page(app: QApplication) -> None:
    page = AppsPage()
    page.set_folder("/dane/Druk")
    page.set_view(READY, lambda _a: False)
    assert all(t in page.folder.text() for t in ("/dane/Druk", "Ten komputer"))
    assert not page._folder.isHidden() and not page.b_folder_open.isHidden()
    page.set_folder("")
    assert page.b_folder_open.isHidden() and not page.b_folder_pick.isHidden()
    page.set_off()
    assert page._folder.isHidden()


def test_folder_chosen_on_apps_page_is_saved(app: QApplication, tmp_path: Any,
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    from kvimo.ui.main_window import MainWindow
    window = MainWindow("test:///default")
    page = window.details.apps_page
    assert settings.default_apps_folder() in page.folder.text()
    monkeypatch.setattr("kvimo.ui.window.apps.QFileDialog.getExistingDirectory",
                        lambda *_a: str(tmp_path))
    page.b_folder_pick.click()
    assert settings.load().apps_folder == str(tmp_path) and str(tmp_path) in page.folder.text()
    page.b_folder_off.click()
    assert settings.load().apps_folder == ""
    window.close()
