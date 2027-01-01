"""Wspólne przygotowanie testów: Qt ustawione tak samo jak w programie.

DLACZEGO: Qt i pętla zdarzeń libvirt nie mogą dzielić głównej pętli GLib
(szczegóły w kvimo.main.prepare_qt_environment). Testy muszą mieć to samo
ustawienie, inaczej zdarzenia libvirt nie przychodzą.
"""

from __future__ import annotations

import os

import pytest

# Bez ekranu (CI, ssh): Qt rysuje w pamięci.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from kvimo.main import prepare_qt_environment  # noqa: E402

prepare_qt_environment()

from PyQt6.QtWidgets import QApplication  # noqa: E402

from kvimo.ui import theme  # noqa: E402

_app = QApplication.instance() or QApplication([])
theme.apply(_app)


@pytest.fixture(scope="session")
def app() -> QApplication:
    return _app


@pytest.fixture(autouse=True)
def shown_errors(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Okna błędów nie blokują testów: zamiast exec() zapisujemy (tytuł, szczegóły).

    DLACZEGO: modalne okno w trybie bez ekranu czekałoby na kliknięcie bez końca.
    """
    from kvimo.ui import dialogs

    errors: list[tuple[str, str]] = []

    def fake_exec(self: dialogs.ErrorDialog) -> int:
        errors.append((self.windowTitle(), self._details.toPlainText()))
        return 0

    monkeypatch.setattr(dialogs.ErrorDialog, "exec", fake_exec)
    return errors


@pytest.fixture(autouse=True)
def isolated_config(tmp_path_factory: pytest.TempPathFactory,
                    monkeypatch: pytest.MonkeyPatch) -> None:
    """Ustawienia programu w katalogu tymczasowym, nigdy w ~/.config użytkownika."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("config")))
    # Domyślny folder wymiany plików zakłada się sam, więc w testach nie w katalogu domowym.
    exchange = str(tmp_path_factory.mktemp("dom") / "Kvimo")
    monkeypatch.setattr("kvimo.core.settings.default_apps_folder", lambda: exchange)
