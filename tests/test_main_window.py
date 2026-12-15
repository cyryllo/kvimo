"""Test dymny okna głównego: stany połączenia bez prawdziwego libvirt."""

from __future__ import annotations

import os

import pytest

# Bez ekranu (CI, ssh): Qt rysuje w pamięci.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from kvimo.core.connection import ConnectionFailed, ConnectionInfo, ConnectionProblem  # noqa: E402
from kvimo.ui import theme  # noqa: E402
from kvimo.ui.main_window import MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def app() -> QApplication:
    instance = QApplication.instance() or QApplication([])
    theme.apply(instance)
    return instance


def test_connected_state_shows_qemu_version(app: QApplication) -> None:
    window = MainWindow(autoconnect=False)
    window.show_connected(ConnectionInfo("qemu:///system", "QEMU", "9.2.0", "11.3.0"))
    assert window._status_text.text() == "Połączono z libvirt"
    assert "QEMU 9.2.0" in window._body.text()
    assert window._retry_button.isHidden()


@pytest.mark.parametrize("problem", list(ConnectionProblem))
def test_every_problem_has_message(app: QApplication, problem: ConnectionProblem) -> None:
    window = MainWindow(autoconnect=False)
    window.show_failed(ConnectionFailed(problem, "szczegóły techniczne"))
    assert window._title.text()
    assert window._status_text.text() == "Brak połączenia"
    assert not window._retry_button.isHidden()
    assert window._details.toPlainText() == "szczegóły techniczne"
