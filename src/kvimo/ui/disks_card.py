"""Karta "Dyski" na stronie "Dyski i napędy" i okno wyboru rozmiaru dysku.

CO: lista dysków maszyny z przyciskami "Powiększ…" i "Odłącz" przy każdym
i "Dodaj dysk" na dole. Samo dodawanie i powiększanie robi okno główne (window/devices.py)
w wątku tła; ta karta tylko pokazuje dane i zgłasza prośby sygnałami.
"""

from __future__ import annotations

from PyQt6.QtCore import QCoreApplication, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from kvimo.core.machines import MachineDetails, MachineState
from kvimo.ui import icons, theme
from kvimo.ui.dialogs import _Dialog
from kvimo.ui.widgets import ignore_wheel

GIB = 1024 ** 3


def _tr(text: str) -> str:
    return QCoreApplication.translate("disks", text)


def _button(text: str, shape: str, primary: bool = False) -> QPushButton:
    b = QPushButton(icons.icon(shape, on_accent=primary), text)
    b.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
    if primary:
        b.setProperty("primary", True)
    return b


def partition_hint(windows: bool, new_disk: bool) -> str:
    """Co zrobić w systemie maszyny, żeby użyć nowego albo powiększonego dysku.

    DLACZEGO osobno dla Windows i Linuksa: programy do partycji mają tam inne
    nazwy, a użytkownik nie musi wiedzieć, czym jest tablica partycji.
    """
    if windows:
        if new_disk:
            return _tr("W Windows otwórz „Zarządzanie dyskami” (prawy przycisk na menu Start), "
                       "zainicjuj nowy dysk i utwórz na nim nowy wolumin.")
        return _tr("Dysk jest większy, ale partycja w Windows ma jeszcze stary rozmiar. "
                   "Otwórz „Zarządzanie dyskami” (prawy przycisk na menu Start), kliknij "
                   "prawym przyciskiem dysk C: i wybierz „Rozszerz wolumin”. Jeśli ta opcja "
                   "jest szara, za dyskiem C: leży partycja odzyskiwania: kliknij "
                   "„Pokaż, jak to zrobić”.")
    if new_disk:
        return _tr("W systemie maszyny utwórz na nowym dysku partycję, np. programem "
                   "„Dyski” (GNOME), „Menedżer partycji KDE” albo GParted.")
    return _tr("Dysk jest większy, ale partycja w systemie maszyny ma jeszcze stary rozmiar. "
               "Powiększ ją w maszynie, np. programem „Dyski” (GNOME), „Menedżer partycji KDE” "
               "albo GParted.")


def windows_grow_warning() -> str:
    """Uwaga w oknie powiększania dla Windows, zanim użytkownik coś zmieni."""
    return _tr("W Windows 11 za dyskiem C: zwykle leży partycja odzyskiwania, więc żeby "
               "powiększyć C:, trzeba potem wpisać kilka poleceń (program je pokaże). "
               "Prościej dodać nowy dysk.")


def windows_recovery_steps() -> str:
    """Kroki odblokowania „Rozszerz wolumin” w Windows (partycja odzyskiwania za C:).

    DLACZEGO tak: Windows rozszerza wolumin tylko o wolne miejsce tuż za nim.
    reagentc /disable przenosi narzędzia odzyskiwania na C:, potem partycję
    można usunąć, a reagentc /enable włącza je z powrotem już z dysku C:.
    Sprawdzone na Windows 11 w Kvimo (19.12.2026).
    """
    return _tr(
        "Zrób najpierw snapshot maszyny w Kvimo (na wszelki wypadek).\n"
        "\n"
        "1. W Windows: prawy przycisk na menu Start → „Terminal (Administrator)”.\n"
        "\n"
        "2. Przenieś narzędzia odzyskiwania na dysk C:\n"
        "   reagentc /disable\n"
        "\n"
        "3. Usuń partycję odzyskiwania:\n"
        "   diskpart\n"
        "   select disk 0\n"
        "   list partition\n"
        "   (znajdź partycję typu „Odzyskiwanie”, ok. 1 GB, i wpisz jej numer zamiast N)\n"
        "   select partition N\n"
        "   delete partition override\n"
        "   exit\n"
        "\n"
        "4. Włącz narzędzia odzyskiwania z powrotem i sprawdź (ma być „Enabled”):\n"
        "   reagentc /enable\n"
        "   reagentc /info\n"
        "\n"
        "5. „Zarządzanie dyskami” → prawy przycisk na C: → „Rozszerz wolumin”.")


class DisksCard(QWidget):
    """Karta "Dyski": rozmiar każdego dysku, powiększanie i dodawanie."""

    add_requested = pyqtSignal()
    grow_requested = pyqtSignal(str)   # nazwa dysku w maszynie, np. "vda"
    remove_requested = pyqtSignal(str)
    attach_requested = pyqtSignal()    # podłącz istniejący plik z magazynu (okno "Dyski")

    def __init__(self) -> None:
        super().__init__()
        from kvimo.ui.vm_details import card   # tu, bo vm_details ładuje ten moduł

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame, col = card(_tr("Dyski"))
        outer.addWidget(frame)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(10)
        col.addLayout(self._rows)
        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        add = _button(_tr("Dodaj nowy dysk"), "plus")
        add.clicked.connect(self.add_requested)
        attach = _button(_tr("Podłącz istniejący…"), "drive")
        attach.setToolTip(_tr("Podłącz dysk, który już jest w magazynie, np. odłączony "
                              "wcześniej od innej maszyny."))
        attach.clicked.connect(self.attach_requested)
        buttons.addWidget(add)
        buttons.addWidget(attach)
        buttons.addStretch(1)
        col.addLayout(buttons)

    def set_details(self, details: MachineDetails) -> None:
        from kvimo.ui.vm_details import size_text

        while self._rows.count():
            widget = self._rows.takeAt(0).widget()
            if widget is not None:
                # DLACZEGO hide(): deleteLater usuwa dopiero w następnym obiegu pętli,
                # a do tego czasu stary wiersz nachodził na nowy.
                widget.hide()
                widget.deleteLater()
        shown = [d for d in details.disks if d.device == "disk"]
        running = details.info.state in (MachineState.RUNNING, MachineState.PAUSED)
        if not shown:
            self._rows.addWidget(QLabel(_tr("Maszyna nie ma dysku."), objectName="muted"))
        for index, disk in enumerate(shown):
            row_widget = QWidget()
            row = QHBoxLayout(row_widget)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            if disk.capacity_bytes:
                size = size_text(disk.capacity_bytes)
                if disk.allocation_bytes:
                    size = _tr("{size} (zajęte {used})").format(
                        size=size, used=size_text(disk.allocation_bytes))
            else:
                size = "—"
            label = QLabel(_tr("Dysk {name}: {size}").format(name=disk.target, size=size))
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setToolTip(disk.path)
            label.setWordWrap(True)
            row.addWidget(label, 1)
            grow = _button(_tr("Powiększ…"), "grow")
            grow.setAccessibleName(_tr("Powiększ dysk {name}").format(name=disk.target))
            grow.clicked.connect(lambda _=False, t=disk.target: self.grow_requested.emit(t))
            row.addWidget(grow)
            remove = QPushButton(icons.icon("trash"), "")
            remove.setAccessibleName(_tr("Odłącz dysk {name}").format(name=disk.target))
            # DLACZEGO te blokady: dysk systemowy jest potrzebny do startu, a dysk
            # wyjęty spod działającego systemu grozi utratą danych.
            if index == 0:
                remove.setEnabled(False)
                remove.setToolTip(_tr("To dysk z systemem maszyny. Jeśli maszyna nie jest "
                                      "potrzebna, usuń całą maszynę."))
            elif running:
                remove.setEnabled(False)
                remove.setToolTip(_tr("Wyłącz maszynę, żeby odłączyć dysk."))
            else:
                remove.setToolTip(_tr("Odłącz dysk"))
            remove.clicked.connect(lambda _=False, t=disk.target: self.remove_requested.emit(t))
            row.addWidget(remove)
            self._rows.addWidget(row_widget)


class DiskSizeDialog(_Dialog):
    """Wybór rozmiaru w GB (nowy dysk albo nowy rozmiar przy powiększaniu)."""

    def __init__(self, parent: QWidget | None, title: str, body: str, *, minimum: int,
                 maximum: int, value: int, confirm_text: str, note: str = "") -> None:
        super().__init__(parent, title, body)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(QLabel(_tr("Rozmiar")))
        self.spin = QSpinBox()
        ignore_wheel(self.spin)
        self.spin.setRange(minimum, maximum)
        self.spin.setValue(max(minimum, min(value, maximum)))
        self.spin.setSuffix(" GB")
        self.spin.setAccessibleName(_tr("Rozmiar dysku w GB"))
        row.addWidget(self.spin)
        row.addWidget(QLabel(_tr("od {low} do {high} GB").format(low=minimum, high=maximum),
                             objectName="muted"))
        row.addStretch(1)
        self._layout.addLayout(row)
        if note:
            text = QLabel(note, objectName="cardNote")
            text.setWordWrap(True)
            text.setTextFormat(Qt.TextFormat.PlainText)
            self._layout.addWidget(text)
        cancel = QPushButton(icons.icon("close"), _tr("Anuluj"))
        cancel.clicked.connect(self.reject)
        confirm = _button(confirm_text, "check", primary=True)
        confirm.setDefault(True)
        confirm.clicked.connect(self.accept)
        self._buttons.addWidget(cancel)
        self._buttons.addWidget(confirm)
        self._finish_layout()

    def value_gib(self) -> int:
        return self.spin.value()
