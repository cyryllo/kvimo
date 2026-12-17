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
