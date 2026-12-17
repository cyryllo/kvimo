"""Zasobnik systemowy: zamknięcie okna chowa program albo go kończy, zależnie od ustawienia."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtWidgets import QApplication

from kvimo.core import settings
from kvimo.ui.main_window import MainWindow


class FakeTray:
    """Udawany zasobnik (w trybie bez ekranu Qt nie ma prawdziwego)."""

    def __init__(self) -> None:
        self.visible, self.messages = True, []

    def isVisible(self) -> bool: return self.visible  # noqa: N802, E704
    def hide(self) -> None: self.visible = False  # noqa: E704
    def showMessage(self, *args: object) -> None: self.messages.append(args)  # noqa: N802, E704


def _window(close_to_tray: bool) -> MainWindow:
    w = MainWindow(autoconnect=False)
    w.settings.close_to_tray = close_to_tray
    w.tray = FakeTray()
    w.show()
    return w


def test_close_hides_to_tray(app: QApplication) -> None:
    w = _window(True)
    w.close()
    assert not w.isVisible()
    assert w.tray.visible                      # program żyje w zasobniku
    assert len(w.tray.messages) == 1           # podpowiedź tylko za pierwszym razem
    w.show_from_tray()
    assert w.isVisible()
    w.close()
    assert len(w.tray.messages) == 1


def test_close_quits_when_disabled(app: QApplication) -> None:
    w = _window(False)
    w.close()
    assert not w.isVisible()
    assert not w.tray.visible                  # ikona znika razem z programem


def test_quit_from_tray_closes_for_real(app: QApplication) -> None:
    w = _window(True)
    w.quit_app()
    assert not w.isVisible() and not w.tray.visible


def test_settings_keep_close_to_tray(tmp_path: Path) -> None:
    path = tmp_path / "settings.toml"
    assert settings.load(path).close_to_tray is True          # domyślnie: do zasobnika
    settings.save(settings.Settings(close_to_tray=False), path)
    assert settings.load(path).close_to_tray is False


def test_settings_dialog(app: QApplication) -> None:
    from kvimo.ui.settings_dialog import SettingsDialog
    s = settings.Settings(show_console_tips=False)
    dialog = SettingsDialog(None, s, tray_available=True)
    assert dialog.close_to_tray.isChecked() and not dialog.console_tips.isChecked()
    dialog.close_to_tray.setChecked(False)
    dialog.console_tips.setChecked(True)
    dialog.apply_to(s)
    assert s.close_to_tray is False and s.show_console_tips is True
    no_tray = SettingsDialog(None, settings.Settings(), tray_available=False)
    assert not no_tray.close_to_tray.isEnabled()


def test_settings_language(tmp_path: Path, app: QApplication) -> None:
    from kvimo.ui.settings_dialog import SettingsDialog
    path = tmp_path / "settings.toml"
    assert settings.load(path).language == ""                 # domyślnie: jak w systemie
    s = settings.Settings(language="en")
    settings.save(s, path)
    assert settings.load(path).language == "en"
    path.write_text('language = "xx"\n', encoding="utf-8")   # nieznany: jak w systemie
    assert settings.load(path).language == ""

    dialog = SettingsDialog(None, s, tray_available=True)
    assert dialog.language.currentData() == "en"
    dialog.language.setCurrentIndex(dialog.language.findData("pl"))
    dialog.apply_to(s)
    assert s.language == "pl"
