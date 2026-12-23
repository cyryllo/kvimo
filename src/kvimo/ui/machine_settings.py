"""Okno "Ustawienia" maszyny: lista stron po lewej, treść po prawej.

Strony: Ogólne, System (procesor i pamięć), Ekran (tryb grafiki), Dyski i napędy,
Sieć, USB, Foldery wspólne, Schowek. Większość stron to te same
widżety, które wcześniej były zakładkami i kartami panelu maszyny; okno główne
dalej obsługuje ich sygnały tak samo. Okno nie jest modalne: zmiany stanu maszyny
(zdarzenia libvirt) odświeżają je na bieżąco.
"""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QCoreApplication, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPlainTextEdit, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from kvimo.core import systems
from kvimo.core.builder import MAX_NAME, HostResources, name_problem, profile_for, resource_limits
from kvimo.core.machines import MachineDetails, MachineState
from kvimo.ui import icons, theme
from kvimo.ui.disks_card import DisksCard
from kvimo.ui.vm_summary import (
    PAGE_DISPLAY, PAGE_GENERAL, PAGE_GUEST, PAGE_NETWORK, PAGE_SHARES, PAGE_STORAGE, PAGE_SYSTEM,
    PAGE_USB, os_name,
)
from kvimo.ui.widgets import ZoneSlider, ignore_wheel

GIB_MIB = 1024


def _tr(text: str) -> str:
    return QCoreApplication.translate("machine_settings", text)


def _page(note: str = "") -> tuple[QWidget, QVBoxLayout]:
    """Strona z opcjonalnym opisem (tytuł i marginesy dokłada okno ustawień)."""
    page = QWidget()
    col = QVBoxLayout(page)
    col.setContentsMargins(0, 0, 0, 0)
    col.setSpacing(14)
    if note:
        label = QLabel(note, objectName="cardNote")
        label.setWordWrap(True)
        col.addWidget(label)
    return page, col


class GeneralPage(QWidget):
    """Nazwa (do zmiany przy wyłączonej maszynie), system, identyfikator i autostart."""

    rename_requested = pyqtSignal(str)
    autostart_requested = pyqtSignal(bool)
    note_requested = pyqtSignal(str)
    os_requested = pyqtSignal(str)       # identyfikator systemu; pusty: nieznany

    def __init__(self) -> None:
        super().__init__()
        page, col = _page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        # Nazwy innych maszyn (do sprawdzenia, czy nowa nie jest zajęta); ustawia okno główne.
        self.names: Callable[[], set[str]] = lambda: set()
        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(8)
        grid.addWidget(QLabel(_tr("Nazwa"), objectName="rowLabel"), 0, 0)
        name_row = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setMaxLength(MAX_NAME)
        self.name.textChanged.connect(self._update)
        self.name.returnPressed.connect(self._rename)
        self.b_rename = QPushButton(_tr("Zmień nazwę"))
        self.b_rename.clicked.connect(self._rename)
        name_row.addWidget(self.name, 1)
        name_row.addWidget(self.b_rename)
        grid.addLayout(name_row, 0, 1)
        self.name_note = QLabel(objectName="cardNote")
        self.name_note.setWordWrap(True)
        grid.addWidget(self.name_note, 1, 1)
        grid.addWidget(QLabel(_tr("System"), objectName="rowLabel"), 2, 0)
        self.os_box = QComboBox()
        ignore_wheel(self.os_box)
        self.os_box.setToolTip(_tr("Od tego zależy ikona maszyny i podpowiedzi. Nie zmienia "
                                   "niczego w samym systemie."))
        # activated, a nie currentIndexChanged: tylko wybór użytkownika.
        self.os_box.activated.connect(lambda _i: self.os_requested.emit(self.os_box.currentData()))
        grid.addWidget(self.os_box, 2, 1)
        self.values: dict[str, QLabel] = {}
        for i, (key, label) in enumerate((("uuid", _tr("Identyfikator (UUID)")),), start=3):
            grid.addWidget(QLabel(label, objectName="rowLabel"), i, 0)
            value = QLabel(objectName="rowValue")
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(value, i, 1)
            self.values[key] = value
        grid.setColumnStretch(1, 1)
        col.addLayout(grid)
        col.addSpacing(8)
        self.autostart = QCheckBox(_tr("Uruchamiaj maszynę razem z komputerem"))
        # clicked, a nie toggled: tylko kliknięcie użytkownika, nie odświeżenie danych.
        self.autostart.clicked.connect(self.autostart_requested)
        col.addWidget(self.autostart)
        self.autostart_note = QLabel(objectName="cardNote")
        self.autostart_note.setWordWrap(True)
        col.addWidget(self.autostart_note)
        col.addSpacing(8)
        col.addWidget(QLabel(_tr("Notatka"), objectName="rowLabel"))
        self.note = QPlainTextEdit(objectName="note")
        self.note.setPlaceholderText(_tr("np. do czego jest ta maszyna, login, adres"))
        self.note.setTabChangesFocus(True)
        self.note.setMaximumHeight(theme.METRICS.note_height)
        self.note.textChanged.connect(self._update_note)
        col.addWidget(self.note)
        note_row = QHBoxLayout()
        hint = QLabel(_tr("Nie wpisuj tu haseł: notatkę widzi każdy, kto zarządza maszynami "
                          "na tym komputerze."), objectName="cardNote")
        hint.setWordWrap(True)
        note_row.addWidget(hint, 1)
        self.b_note = QPushButton(_tr("Zapisz notatkę"))
        self.b_note.clicked.connect(self._save_note)
        note_row.addWidget(self.b_note)
        col.addLayout(note_row)
        self._saved_note = ""
        col.addStretch(1)
        self._details: MachineDetails | None = None

    def set_details(self, details: MachineDetails) -> None:
        changed = (self._details is None or self._details.info.uuid != details.info.uuid
                   or self._details.info.name != details.info.name)
        other_machine = self._details is None or self._details.info.uuid != details.info.uuid
        self._details = details
        if changed:
            self.name.setText(details.info.name)
        # Dane przychodzą co kilka sekund: nie nadpisujemy tego, co użytkownik właśnie pisze.
        if other_machine or self.note.toPlainText().strip() == self._saved_note:
            self._saved_note = details.note
            if self.note.toPlainText().strip() != details.note:
                self.note.setPlainText(details.note)
        elif self.note.toPlainText().strip() == details.note:
            self._saved_note = details.note   # właśnie zapisana
        self._update_note()
        self._show_os(details.os_id or "")
        self.values["uuid"].setText(details.info.uuid)
        self.autostart.setChecked(details.autostart)
        self.autostart.setEnabled(not details.info.template)
        self.autostart_note.setText(
            _tr("To szablon: służy tylko do tworzenia maszyn i się nie uruchamia.")
            if details.info.template else
            _tr("Maszyna włączy się sama po starcie komputera, także gdy "
                "Kvimo jest zamknięte. Możesz to zmienić w każdej chwili."))
        self._update()

    def _show_os(self, os_id: str) -> None:
        if self.os_box.count() and self.os_box.currentData() == os_id:
            return   # bez zmian: nie zamykamy listy, którą użytkownik właśnie rozwinął
        self.os_box.clear()
        self.os_box.addItem(os_name(None), "")
        for choice, name in systems.CHOICES:
            self.os_box.addItem(name, choice)
        if self.os_box.findData(os_id) < 0:
            self.os_box.addItem(os_name(os_id), os_id)   # np. "Debian 13" z numerem wersji
        self.os_box.setCurrentIndex(self.os_box.findData(os_id))

    def _update_note(self) -> None:
        self.b_note.setEnabled(self._details is not None
                               and self.note.toPlainText().strip() != self._saved_note)

    def _save_note(self) -> None:
        self.b_note.setEnabled(False)
        self.note_requested.emit(self.note.toPlainText().strip())

    def _problem(self) -> str:
        from kvimo.ui.wizard_new_vm import name_problem_text

        d = self._details
        others = {n for n in self.names() if d is None or n != d.info.name}
        return name_problem_text(name_problem(self.name.text(), others))

    def _update(self, _text: str = "") -> None:
        d = self._details
        off = d is not None and d.info.state is MachineState.SHUTOFF
        self.name.setEnabled(off)
        problem = self._problem() if off else ""
        changed = d is not None and self.name.text().strip() != d.info.name
        self.b_rename.setEnabled(off and changed and not problem)
        if not off and d is not None:
            self.name_note.setText(_tr("Wyłącz maszynę, żeby zmienić nazwę."))
        else:
            self.name_note.setText(problem or _tr("Pliki dysków zostają pod dotychczasowymi "
                                                  "nazwami; zmienia się tylko nazwa maszyny."))

    def _rename(self) -> None:
        if self.b_rename.isEnabled():
            self.b_rename.setEnabled(False)
            self.rename_requested.emit(self.name.text().strip())


def firmware_text(details: MachineDetails) -> str:
    """Sposób uruchamiania maszyny, np. "UEFI z Secure Boot"."""
    if not details.uefi:
        return "BIOS"
    return _tr("UEFI z Secure Boot") if details.secure_boot else "UEFI"


class SystemPage(QWidget):
    """Procesor i pamięć: suwaki jak w kreatorze, zapis tylko przy wyłączonej maszynie."""

    save_requested = pyqtSignal(int, int)   # (rdzenie, pamięć w MiB)
    tpm_requested = pyqtSignal(bool)

    def __init__(self) -> None:
        super().__init__()
        from kvimo.ui.vm_details import cores_text

        self._cores_text = cores_text
        page, col = _page(_tr("Liczba rdzeni i pamięć maszyny. Zielona strefa zostawia "
                              "komputerowi dość zasobów."))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        self.cpu = ZoneSlider(_tr("Procesor"), self._cpu_text)
        self.ram = ZoneSlider(_tr("Pamięć"), lambda v: f"{v} GB")
        for slider in (self.cpu, self.ram):
            slider.changed.connect(self._update)
            col.addWidget(slider)
        self.firmware = QLabel(objectName="cardNote")
        col.addWidget(self.firmware)
        self.state_note = QLabel(objectName="cardNote")
        self.state_note.setWordWrap(True)
        col.addWidget(self.state_note)
        row = QHBoxLayout()
        row.addStretch(1)
        self.save = QPushButton(icons.icon("check", on_accent=True), _tr("Zapisz"))
        self.save.setProperty("primary", True)
        self.save.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
        self.save.clicked.connect(self._save)
        row.addWidget(self.save)
        col.addLayout(row)
        col.addSpacing(8)
        self.tpm = QCheckBox(_tr("Moduł TPM 2.0"))
        # clicked, a nie toggled: tylko kliknięcie użytkownika, nie odświeżenie danych.
        self.tpm.clicked.connect(self.tpm_requested)
        col.addWidget(self.tpm)
        self.tpm_note = QLabel(objectName="cardNote")
        self.tpm_note.setWordWrap(True)
        col.addWidget(self.tpm_note)
        col.addStretch(1)
        self._host: HostResources | None = None
        self._details: MachineDetails | None = None
        self._loaded = (0, 0)       # (rdzenie, GB) pokazane po wczytaniu
        self._refresh()

    def _cpu_text(self, v: int) -> str:
        total = self._host.cpus if self._host else 0
        return _tr("{n} z {total}").format(n=v, total=self._cores_text(total))

    def set_host(self, host: HostResources) -> None:
        self._host = host
        self._refresh()

    def set_details(self, details: MachineDetails) -> None:
        changed = self._details is None or self._details.info.uuid != details.info.uuid
        self._details = details
        self._update_tpm()
        if changed or not self.save.isEnabled():
            self._refresh()
        else:
            self._update_state()

    def _refresh(self) -> None:
        d, host = self._details, self._host
        if d is None or host is None:
            self.cpu.setEnabled(False)
            self.ram.setEnabled(False)
            self.save.setEnabled(False)
            self.state_note.setText(_tr("Wczytuję dane komputera…") if d else "")
            return
        limits = resource_limits(host, profile_for(d.os_id))
        self.cpu.set_limits(limits.cpu, d.info.vcpus)
        self.ram.set_limits(limits.ram, round(d.info.memory_mib / GIB_MIB))
        self._loaded = (self.cpu.value(), self.ram.value())
        self.firmware.setText(_tr("Uruchamianie: {fw}").format(fw=firmware_text(d)))
        self._update_state()

    def _update_tpm(self) -> None:
        d = self._details
        if d is None:
            return
        # Windows 11 wymaga TPM, a BitLocker trzyma w nim klucz: nie dajemy go tam usunąć.
        needed = d.is_windows and d.tpm
        self.tpm.setChecked(d.tpm)
        self.tpm.setEnabled(self._off() and not needed)
        if needed:
            note = _tr("Windows używa tego modułu, więc nie można go usunąć.")
        elif not self._off():
            note = _tr("Wyłącz maszynę, żeby dodać albo usunąć moduł TPM.")
        else:
            note = _tr("Przechowuje klucze, np. do automatycznego odblokowania "
                       "zaszyfrowanego dysku.")
        self.tpm_note.setText(note)

    def _off(self) -> bool:
        return self._details is not None and self._details.info.state is MachineState.SHUTOFF

    def _update_state(self) -> None:
        off = self._off()
        self.cpu.setEnabled(off and self._host is not None)
        self.ram.setEnabled(off and self._host is not None)
        self.state_note.setText("" if off else _tr("Wyłącz maszynę, żeby zmienić procesor "
                                                    "albo pamięć."))
        self._update()

    def _update(self, _value: int = 0) -> None:
        self.save.setEnabled(self._off() and (self.cpu.value(), self.ram.value()) != self._loaded)

    def _save(self) -> None:
        d = self._details
        if d is None:
            return
        # Zapisujemy tylko to, co ruszono: pamięć spoza podziałki (np. 3 GB) zostaje.
        cpus = self.cpu.value() if self.cpu.value() != self._loaded[0] else d.info.vcpus
        ram_mib = (self.ram.value() * GIB_MIB if self.ram.value() != self._loaded[1]
                   else d.info.memory_mib)
        self.save.setEnabled(False)
        self.save_requested.emit(cpus, ram_mib)


class StoragePage(QWidget):
    """Dyski (dodawanie, powiększanie) i napędy CD/DVD: obie karty z panelu maszyny."""

    def __init__(self, disks_card: DisksCard, cd_card: QWidget) -> None:
        super().__init__()
        page, col = _page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        self.disks_card = disks_card
        col.addWidget(disks_card)
        col.addWidget(cd_card)
        col.addStretch(1)

    def set_details(self, details: MachineDetails) -> None:
        self.disks_card.set_details(details)


class MachineSettingsDialog(QDialog):
    """Ustawienia wybranej maszyny. `page_shown(klucz)`: użytkownik otworzył stronę."""

    page_shown = pyqtSignal(str)

    def __init__(self, parent: QWidget | None, pages: list[tuple[str, str, QWidget, str]]) -> None:
        """`pages`: (klucz, tytuł, widżet, ikona) dla każdej strony, w kolejności listy."""
        super().__init__(parent)
        self.setWindowTitle(_tr("Ustawienia maszyny"))
        self.resize(theme.METRICS.card_width + 560, 760)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        row = QHBoxLayout()
        row.setSpacing(0)
        self.nav = QListWidget(objectName="settingsNav")
        self.nav.setFixedWidth(theme.METRICS.settings_nav_width)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
        self.stack = QStackedWidget()
        self.keys: list[str] = []
        for key, title, widget, shape in pages:
            self.keys.append(key)
            # Te same ikony co w widoku Szczegóły: łatwiej trafić we właściwą stronę.
            QListWidgetItem(icons.icon(shape, accent=True), title, self.nav)
            body = QWidget(objectName="scrollBody")
            col = QVBoxLayout(body)
            col.setSpacing(12)
            col.addWidget(QLabel(title, objectName="cardTitle"))
            if isinstance(widget, QScrollArea):
                col.addWidget(widget, 1)
                # Strona sama się przewija (np. Sieć): bez drugiego przewijania dookoła,
                # które dawało poziomy pasek i ucinało prawą krawędź.
                col.setContentsMargins(24, 20, 12, 12)
                self.stack.addWidget(body)
                continue
            # Treść dostaje całą wysokość strony (lista USB nie podaje dobrze swojej
            # wysokości i bez tego wiersze nachodziły na siebie).
            col.addWidget(widget, 1)
            # Te same marginesy i tytuł dla każdej strony.
            col.setContentsMargins(24, 20, 24 + theme.METRICS.scroll_gap, 20)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.Shape.NoFrame)
            scroll.setWidget(body)
            self.stack.addWidget(scroll)
        self.nav.currentRowChanged.connect(self._on_row)
        row.addWidget(self.nav)
        row.addWidget(self.stack, 1)
        outer.addLayout(row, 1)
        # Bez przycisku "Zamknij": okno ma krzyżyk na pasku tytułu.

    def set_machine(self, name: str) -> None:
        self.setWindowTitle(_tr("Ustawienia maszyny „{name}”").format(name=name))

    def current_key(self) -> str:
        row = self.nav.currentRow()
        return self.keys[row] if 0 <= row < len(self.keys) else ""

    def open_page(self, key: str) -> None:
        """Pokazuje okno na stronie `key` (albo pierwszej, gdy klucz nieznany)."""
        row = self.keys.index(key) if key in self.keys else 0
        if self.nav.currentRow() == row:
            self.page_shown.emit(self.keys[row])
        self.nav.setCurrentRow(row)
        self.show()
        self.raise_()
        self.activateWindow()

    def _on_row(self, row: int) -> None:
        self.stack.setCurrentIndex(row)
        if 0 <= row < len(self.keys):
            self.page_shown.emit(self.keys[row])


ALL_PAGES = (PAGE_GENERAL, PAGE_SYSTEM, PAGE_DISPLAY, PAGE_STORAGE, PAGE_NETWORK, PAGE_USB,
             PAGE_SHARES, PAGE_GUEST)
