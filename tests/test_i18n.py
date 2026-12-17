"""Tłumaczenia: każdy tekst interfejsu ma przekład angielski, a .qm zgadza się z .ts."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from PyQt6.QtCore import QCoreApplication, QTranslator
from PyQt6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("kvimo_i18n_tool", ROOT / "tools" / "i18n.py")
i18n = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(i18n)


def test_every_ui_text_has_english_translation() -> None:
    missing = i18n.missing("en")
    assert not missing, ("Brak tłumaczeń (uruchom: python tools/i18n.py update, "
                         f"przetłumacz, potem release): {missing[:5]}")


def test_extract_finds_all_kinds_of_calls() -> None:
    contexts = {c for c, _t in i18n.extract()}
    # self.tr w klasie, _tr w module, tr("kontekst", …) wprost
    assert {"MainWindow", "wizard", "machine"} <= contexts


@pytest.fixture
def english(app: QApplication):  # noqa: ANN201
    translator = QTranslator()
    assert translator.load(str(ROOT / "src" / "kvimo" / "i18n" / "kvimo_en.qm"))
    QCoreApplication.installTranslator(translator)
    yield translator
    QCoreApplication.removeTranslator(translator)


def test_qm_matches_ts(english: QTranslator) -> None:
    expected = i18n.read_ts(i18n.I18N / "kvimo_en.ts")
    # QCoreApplication.translate, jak w programie (QTranslator.translate w PyQt6
    # koduje tekst do ASCII i nie przyjmuje polskich znaków).
    stale = [key for key, text in expected.items() if QCoreApplication.translate(*key) != text]
    assert not stale, f"kvimo_en.qm jest nieaktualny (python tools/i18n.py release): {stale[:3]}"


def test_windows_are_translated(english: QTranslator) -> None:
    from kvimo.ui.main_window import MainWindow
    from kvimo.ui.vm_details import cores_text

    window = MainWindow(autoconnect=False)
    assert window.b_new.text() == "New machine"
    assert window.details.tabs.tabText(0) == "Overview"
    assert cores_text(1) == "1 core" and cores_text(4) == "4 cores" and cores_text(12) == "12 cores"


def test_texts_in_window_parts_are_translated(english: QTranslator) -> None:
    # Części okna (ui/window/*) tłumaczą przez _tr() z kontekstem "MainWindow",
    # tak jak przed wydzieleniem z main_window.py.
    from kvimo.ui.window import actions, devices, network, snapshots, tray
    assert network._tr("Włącz sieć") == "Enable network"
    assert tray._tr("Zakończ") == "Quit"
    assert actions._tr("Usuń maszynę") == "Delete machine"
    assert devices._tr("Nie udało się podpiąć urządzenia") == "Could not attach the device"
    assert snapshots._tr("Usuń snapshot") == "Delete snapshot"
