"""Testy okna ekranu: polecenie virt-viewer, ustawienia i okno z podpowiedzią."""

from __future__ import annotations

from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication, QLabel

from kvimo.core import console, settings
from kvimo.ui.console_tips import ConsoleTipsDialog, key_names, keys_text


def test_viewer_command_sets_hotkeys() -> None:
    cmd = console.viewer_command("qemu:///system", "abc")
    assert cmd[0] == "virt-viewer"
    assert "--attach" in cmd and cmd[-2:] == ["--uuid", "abc"]
    hotkeys = next(a for a in cmd if a.startswith("--hotkeys="))
    assert "release-cursor=ctrl+alt" in hotkeys
    assert "toggle-fullscreen=shift+f11" in hotkeys
    assert "secure-attention=ctrl+alt+end" in hotkeys


def test_key_names() -> None:
    assert key_names("ctrl+alt") == ["Ctrl", "Alt"]
    assert keys_text("shift+f11") == "Shift+F11"


def test_settings_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "kvimo" / "settings.toml"
    assert settings.load(path).show_console_tips is True   # brak pliku: domyślne
    settings.save(settings.Settings(show_console_tips=False), path)
    assert "show_console_tips = false" in path.read_text(encoding="utf-8")
    assert settings.load(path).show_console_tips is False


def test_broken_settings_file_gives_defaults(tmp_path: Path) -> None:
    path = tmp_path / "settings.toml"
    path.write_text("to nie jest = = toml", encoding="utf-8")
    assert settings.load(path).show_console_tips is True


def test_settings_go_to_xdg_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert settings.settings_path() == tmp_path / "kvimo" / "settings.toml"


def test_tips_dialog_shows_release_keys(app: QApplication) -> None:
    dialog = ConsoleTipsDialog(None, "Debian 13")
    keys = [label.text() for label in dialog.findChildren(QLabel) if label.objectName() == "key"]
    assert keys[:2] == ["Ctrl", "Alt"]
    assert not dialog.dont_show_again()
    dialog.dont_show.setChecked(True)
    assert dialog.dont_show_again()


def test_tips_shown_until_switched_off(app: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from kvimo.ui.main_window import MainWindow

    opened: list[str] = []
    shown: list[str] = []
    monkeypatch.setattr(console, "open_viewer", lambda uri, uuid, spice_gl=False: opened.append(uuid))

    def fake_exec(self: ConsoleTipsDialog) -> int:
        shown.append("tips")
        self.dont_show.setChecked(True)   # użytkownik zaznacza "Nie pokazuj więcej"
        return ConsoleTipsDialog.DialogCode.Accepted

    monkeypatch.setattr(ConsoleTipsDialog, "exec", fake_exec)
    window = MainWindow(autoconnect=False)
    conn = SimpleNamespace(info=SimpleNamespace(uri="qemu:///system"))
    window._open_screen(conn, "u1")
    window._open_screen(conn, "u2")
    assert shown == ["tips"]               # drugi raz już bez okna
    assert opened == ["u1", "u2"]
    assert settings.load().show_console_tips is False   # zapisane (w katalogu testowym)


def test_cancel_in_tips_does_not_open(app: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from kvimo.ui.main_window import MainWindow

    opened: list[str] = []
    monkeypatch.setattr(console, "open_viewer", lambda uri, uuid, spice_gl=False: opened.append(uuid))
    monkeypatch.setattr(ConsoleTipsDialog, "exec", lambda self: ConsoleTipsDialog.DialogCode.Rejected)
    window = MainWindow(autoconnect=False)
    window._open_screen(SimpleNamespace(info=SimpleNamespace(uri="x")), "u1")
    assert opened == []


def test_tips_explain_viewer_buttons(app: QApplication) -> None:
    from kvimo.ui.console_tips import viewer_buttons
    dialog = ConsoleTipsDialog(None, "Windows 11")
    text = " ".join(label.text() for label in dialog.findChildren(QLabel))
    for _icon, title, _desc in viewer_buttons():
        assert title in text
    assert "Przyciski na pasku okna ekranu" in text


@pytest.mark.parametrize("info_only", [False, True])
def test_tips_are_not_cut(app: QApplication, info_only: bool) -> None:
    dialog = ConsoleTipsDialog(None, "Windows 11", info_only)
    dialog.show()
    app.processEvents()
    assert not [label.text() for label in dialog.findChildren(QLabel)
                if label.wordWrap() and label.height() < label.heightForWidth(label.width())]
    dialog.close()


def test_info_only_dialog(app: QApplication) -> None:
    dialog = ConsoleTipsDialog(None, "Windows 11", info_only=True)
    assert dialog.dont_show.isHidden()
    dialog.dont_show.setChecked(True)
    assert not dialog.dont_show_again()       # pomoc z menu nie wyłącza podpowiedzi


def test_viewer_process_is_reaped(monkeypatch: pytest.MonkeyPatch) -> None:
    # Zamiast virt-viewer program, który od razu się kończy. Po zamknięciu okna
    # Kvimo ma odebrać kod wyjścia, żeby nie zostawał proces <defunct>.
    import time
    from kvimo.core import console
    monkeypatch.setattr(console.shutil, "which", lambda _name: "/bin/true")
    proc = console.open_viewer("test:///default", "1234567890")
    end = time.time() + 5
    while proc.returncode is None and time.time() < end:
        time.sleep(0.05)
    assert proc.returncode == 0


def test_viewer_env_wayland() -> None:
    from kvimo.core.console import viewer_env
    wayland = {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":1", "XDG_SESSION_TYPE": "wayland"}
    # Zwykła maszyna na Waylandzie: okno przez Xwayland (właściwa rozdzielczość pełnego ekranu).
    assert viewer_env(False, wayland)["GDK_BACKEND"] == "x11"
    # Starsze ustawienie 3D (OpenGL w SPICE): zostaje na Waylandzie (przez Xwayland się sypało).
    assert "GDK_BACKEND" not in viewer_env(True, wayland)
    # Bez Xwayland albo w sesji X11: bez zmian.
    assert "GDK_BACKEND" not in viewer_env(False, {"WAYLAND_DISPLAY": "wayland-0"})
    assert "GDK_BACKEND" not in viewer_env(False, {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"})
    # Wybór użytkownika ma pierwszeństwo.
    assert viewer_env(False, {**wayland, "GDK_BACKEND": "wayland"})["GDK_BACKEND"] == "wayland"
