"""Podpowiedź przed otwarciem ekranu maszyny: jak mysz i klawiatura przechodzą
do maszyny i jak z niej wrócić.

Skróty pochodzą z kvimo.core.console (te same wartości trafiają do virt-viewer
w --hotkeys), więc okno nie może rozjechać się z rzeczywistością.
"""

from __future__ import annotations

from PyQt6.QtCore import QCoreApplication, QSize, Qt
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from kvimo.core import console
from kvimo.ui import icons, theme

_KEY_NAMES = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "end": "End", "del": "Del"}


def _tr(text: str) -> str:
    return QCoreApplication.translate("console_tips", text)


def key_names(combo: str) -> list[str]:
    """"ctrl+alt" -> ["Ctrl", "Alt"]; "shift+f11" -> ["Shift", "F11"]."""
    return [_KEY_NAMES.get(k, k.upper()) for k in combo.split("+")]


def keys_text(combo: str) -> str:
    return "+".join(key_names(combo))


def keycaps(combo: str) -> QWidget:
    """Skrót narysowany jak klawisze: [Ctrl] + [Alt]."""
    row_widget = QWidget()
    row = QHBoxLayout(row_widget)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    for i, name in enumerate(key_names(combo)):
        if i:
            row.addWidget(QLabel("+", objectName="muted"))
        row.addWidget(QLabel(name, objectName="key"))
    row.addStretch(1)
    row_widget.setAccessibleName(keys_text(combo))
    return row_widget


class ConsoleTipsDialog(QDialog):
    """Okno z podpowiedzią. `dont_show_again()` mówi, czy zapamiętać wyłączenie."""

    def __init__(self, parent: QWidget | None, machine: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(_tr("Ekran maszyny"))
        self.setMinimumWidth(theme.METRICS.card_width)
        col = QVBoxLayout(self)
        col.setContentsMargins(28, 24, 28, 20)
        col.setSpacing(14)

        title = QLabel(_tr("Ekran maszyny „{name}”").format(name=machine), objectName="cardTitle")
        title.setTextFormat(Qt.TextFormat.PlainText)
        col.addWidget(title)
        intro = QLabel(_tr("Ekran otworzy się w osobnym oknie. Gdy w nie klikniesz, mysz "
                           "i klawiatura zaczną działać w maszynie, a skróty klawiszowe "
                           "trafią do jej systemu, nie do Twojego komputera."), objectName="cardBody")
        intro.setWordWrap(True)
        col.addWidget(intro)

        grid = QGridLayout()
        grid.setHorizontalSpacing(20)
        grid.setVerticalSpacing(12)
        rows = (
            (console.RELEASE_KEYS,
             _tr("Wracasz do swojego komputera: mysz i klawiatura zostają zwolnione. "
                 "Użyj lewych klawiszy Ctrl i Alt, naciśniętych razem.")),
            (console.FULLSCREEN_KEYS, _tr("Włącza i wyłącza pełny ekran.")),
            (console.CTRL_ALT_DEL_KEYS,
             _tr("Wysyła do maszyny Ctrl+Alt+Del, np. do ekranu logowania Windows.")),
        )
        for i, (combo, text) in enumerate(rows):
            grid.addWidget(keycaps(combo), i, 0, Qt.AlignmentFlag.AlignTop)
            label = QLabel(text)
            label.setWordWrap(True)
            grid.addWidget(label, i, 1)
        grid.setColumnStretch(1, 1)
        col.addLayout(grid)

        note = QLabel(_tr("Zamknięcie okna ekranu nie wyłącza maszyny. Maszynę wyłączysz "
                          "przyciskiem „Wyłącz” w Kvimo albo z jej systemu."), objectName="cardNote")
        note.setWordWrap(True)
        col.addWidget(note)

        self.dont_show = QCheckBox(_tr("Nie pokazuj więcej tej informacji"))
        col.addWidget(self.dont_show)

        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        buttons.addStretch(1)
        cancel = QPushButton(icons.icon("close"), _tr("Anuluj"))
        cancel.clicked.connect(self.reject)
        ok = QPushButton(icons.icon("monitor", on_accent=True), _tr("Otwórz ekran"))
        for b in (cancel, ok):
            b.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
        ok.setProperty("primary", True)
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(ok)
        col.addSpacing(6)
        col.addLayout(buttons)

    def dont_show_again(self) -> bool:
        return self.dont_show.isChecked()
