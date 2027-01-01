"""Podpowiedź przed otwarciem ekranu maszyny: jak mysz i klawiatura przechodzą
do maszyny i jak z niej wrócić.

Skróty pochodzą z kvimo.core.console (te same wartości trafiają do virt-viewer
w --hotkeys), więc okno nie może rozjechać się z rzeczywistością.
"""

from __future__ import annotations

from html import escape
from pathlib import Path

from PyQt6.QtCore import QCoreApplication, QSize, Qt
from PyQt6.QtGui import QIcon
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


# Przyciski na pasku okna virt-viewer (od lewej), z nazwami ikon z jego pliku
# interfejsu (virt-viewer.ui). virt-viewer nie ma przy nich podpowiedzi
# (poza "Change CD"), więc wyjaśniamy je tutaj, z tymi samymi ikonami.
def viewer_buttons() -> list[tuple[str, str, str]]:
    """(nazwa ikony, nazwa przycisku, opis) dla przycisków paska virt-viewer, od lewej.

    Funkcja, nie stała: teksty muszą przejść przez tłumaczenie w chwili użycia.
    """
    return [
        ("preferences-desktop-keyboard-shortcuts-symbolic",
         _tr("Wyślij kombinację klawiszy"),
         _tr("Skróty, których nie da się nacisnąć normalnie, bo przejmuje je ten komputer, "
             "np. Ctrl+Alt+Del albo Ctrl+Alt+F2.")),
        ("audio-card-symbolic",
         _tr("Urządzenia USB"),
         _tr("Przekierowanie USB przez okno ekranu. W Kvimo urządzenia podłączasz w zakładce "
             "„USB”; ten przycisk działa tylko w maszynach z przekierowaniem USB.")),
        ("computer-symbolic",
         _tr("Maszyna"),
         _tr("Menu: wstrzymaj, uruchom ponownie, wyłącz (to samo co przyciski w Kvimo).")),
        ("view-fullscreen-symbolic",
         _tr("Pełny ekran"),
         _tr("Włącza pełny ekran. Powrót: ten sam przycisk albo Shift+F11.")),
        ("open-menu-symbolic",
         _tr("Menu okna"),
         _tr("Zrzut ekranu, powiększenie, dopasowanie rozmiaru, ustawienia okna.")),
    ]


_ICON_DIRS = (Path("/usr/share/icons/Adwaita/symbolic"), Path("/usr/share/icons/Adwaita"))


def theme_icon(name: str) -> QIcon:
    """Ikona z motywu systemu tak, jak szuka jej GTK (virt-viewer): najpierw pełna
    nazwa, potem bez "-symbolic", na końcu motyw Adwaita."""
    for candidate in (name, name.removesuffix("-symbolic")):
        icon = QIcon.fromTheme(candidate)
        if not icon.isNull():
            return icon
    for base in _ICON_DIRS:
        for path in base.rglob(f"{name}.svg") if base.is_dir() else ():
            return QIcon(str(path))
    return QIcon()


class ConsoleTipsDialog(QDialog):
    """Okno z podpowiedzią. `dont_show_again()` mówi, czy zapamiętać wyłączenie.

    `info_only=True`: sama pomoc (z menu "⋯"), tylko przycisk "Zamknij".
    """

    def __init__(self, parent: QWidget | None, machine: str, info_only: bool = False) -> None:
        super().__init__(parent)
        self._info_only = info_only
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

        col.addSpacing(4)
        col.addWidget(QLabel(_tr("Przyciski na pasku okna ekranu"), objectName="cardHeading"))
        bar = QGridLayout()
        bar.setHorizontalSpacing(14)
        bar.setVerticalSpacing(10)
        size = theme.METRICS.icon_size + 6
        for i, (icon_name, title, text) in enumerate(viewer_buttons()):
            icon = QLabel()
            pixmap = theme_icon(icon_name).pixmap(size, size)
            icon.setPixmap(pixmap)
            icon.setFixedSize(size, size)
            bar.addWidget(icon, i, 0, Qt.AlignmentFlag.AlignTop)
            label = QLabel(f"<b>{escape(title)}</b>: {escape(text)}")
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setWordWrap(True)
            bar.addWidget(label, i, 1)
        bar.setColumnStretch(1, 1)
        col.addLayout(bar)

        note = QLabel(_tr("Zamknięcie okna ekranu nie wyłącza maszyny. Maszynę wyłączysz "
                          "przyciskiem „Wyłącz” w Kvimo albo z jej systemu."), objectName="cardNote")
        note.setWordWrap(True)
        col.addWidget(note)

        self.dont_show = QCheckBox(_tr("Nie pokazuj więcej tej informacji"))
        self.dont_show.setVisible(not info_only)
        col.addWidget(self.dont_show)

        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        buttons.addStretch(1)
        if info_only:
            close = QPushButton(icons.icon("check", on_accent=True), _tr("Zamknij"))
            close.setProperty("primary", True)
            close.setDefault(True)
            close.clicked.connect(self.accept)
            close.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
            buttons.addWidget(close)
        else:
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
        # DLACZEGO ręcznie: przy pierwszym pokazaniu okno nie pyta zawijanych opisów o wysokość
        # przy swojej szerokości, więc były ucięte. Liczymy ją z układu.
        width = theme.METRICS.card_width
        self.setMinimumHeight(col.totalHeightForWidth(width))

    def dont_show_again(self) -> bool:
        return not self._info_only and self.dont_show.isChecked()
