"""Widok "Szczegóły" maszyny: zwarta lista parametrów w sekcjach.

Każda sekcja ma przycisk "Zmień…", który otwiera okno ustawień na właściwej
stronie (`settings_requested(strona)`). Obok jest mały podgląd ekranu. Snapshoty
mają własny widok obok Szczegółów.
Widok tylko pokazuje dane; nie woła core.
"""

from __future__ import annotations

import os

from PyQt6.QtCore import QCoreApplication, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from kvimo.core import systems
from kvimo.core.machines import MachineDetails, MachineInfo, MachineState
from kvimo.ui import icons, theme
from kvimo.ui.widgets import IconLabel

# Strony okna ustawień (klucze wspólne z ui/machine_settings.py).
PAGE_GENERAL = "general"
PAGE_SYSTEM = "system"
PAGE_DISPLAY = "display"
PAGE_STORAGE = "storage"
PAGE_NETWORK = "network"
PAGE_USB = "usb"
PAGE_SHARES = "shares"
PAGE_GUEST = "guest"
PAGE_GPU = "gpu"          # etap 4B: karta graficzna oddana maszynie

NOTE_LINES, NOTE_CHARS = 4, 200   # ile notatki widać w Szczegółach; cała jest w ustawieniach


def _tr(text: str) -> str:
    return QCoreApplication.translate("summary", text)


def firmware_text(details: MachineDetails) -> str:
    """Sposób uruchamiania maszyny, np. "UEFI z Secure Boot"."""
    if not details.uefi:
        return "BIOS"
    return _tr("UEFI z Secure Boot") if details.secure_boot else "UEFI"


def os_name(os_id: str | None) -> str:
    """Nazwa systemu z identyfikatora libosinfo, np. "http://debian.org/debian/13" -> "Debian 13"."""
    return systems.label(os_id) or _tr("nieznany")


class _Section(QFrame):
    """Sekcja w osobnej ramce: ikona, nazwa, przycisk "Zmień…" i wiersze "etykieta: wartość".

    DLACZEGO ramki: same nagłówki nad wierszami zlewały się w jedną długą listę.
    """

    def __init__(self, title: str, action: str = "", shape: str = "") -> None:
        super().__init__(objectName="summarySection")
        col = QVBoxLayout(self)
        col.setContentsMargins(16, 12, 16, 14)
        col.setSpacing(8)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        if shape:
            head.addWidget(IconLabel(icons.icon(shape, accent=True), theme.METRICS.icon_size))
        head.addWidget(QLabel(title, objectName="cardHeading"))
        head.addStretch(1)
        self.button: QPushButton | None = None
        if action:
            self.button = QPushButton(action, objectName="linkButton")
            self.button.setCursor(Qt.CursorShape.PointingHandCursor)
            head.addWidget(self.button)
        col.addLayout(head)
        self._grid = QGridLayout()
        self._grid.setContentsMargins(0, 0, 0, 0)
        # Kolumna opisów tak szeroka, jak najdłuższy opis w ramce: wartości blisko opisów.
        self._grid.setHorizontalSpacing(16)
        self._grid.setVerticalSpacing(4)
        self._grid.setColumnStretch(1, 1)
        col.addLayout(self._grid)
        # Ramka bywa wyższa niż treść (równa siatka): wolne miejsce pod wierszami.
        col.addStretch(1)
        self.rows: list[tuple[QLabel, QLabel]] = []

    def set_rows(self, rows: list[tuple[str, str]]) -> None:
        """Wiersze sekcji; brak wierszy pokazuje "brak"."""
        # Stare wiersze znikają od razu (samo deleteLater zostawiało je na chwilę
        # pod nowymi i napisy się nakładały).
        for label, value in self.rows:
            for widget in (label, value):
                self._grid.removeWidget(widget)
                widget.hide()
                widget.deleteLater()
        self.rows = []
        for i, (name, text) in enumerate(rows or [("", _tr("brak"))]):
            label = QLabel(name, objectName="rowLabel")
            value = QLabel(text, objectName="rowValue")
            value.setWordWrap(True)
            value.setTextFormat(Qt.TextFormat.PlainText)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self._grid.addWidget(label, i, 0, Qt.AlignmentFlag.AlignTop)
            self._grid.addWidget(value, i, 1, Qt.AlignmentFlag.AlignTop)
            self.rows.append((label, value))

    def values(self) -> list[str]:
        """Teksty wartości (dla testów i czytników ekranu)."""
        return [v.text() for _l, v in self.rows]


class SummaryView(QScrollArea):
    """Parametry maszyny w sekcjach i mały podgląd ekranu."""

    settings_requested = pyqtSignal(str)   # strona okna ustawień

    def __init__(self) -> None:
        super().__init__()
        from kvimo.ui.vm_details import ScreenView   # vm_details importuje ten moduł

        self.setWidgetResizable(True)
        body = QWidget(objectName="scrollBody")
        # Równa siatka dwóch kolumn: ramki obok siebie zaczynają się na tej samej
        # wysokości i są równie wysokie. Podgląd zajmuje po prawej wysokość dwóch
        # pierwszych ramek z lewej (Ogólne i System), więc pod nim nie ma dziury.
        grid = QGridLayout(body)
        gap = theme.METRICS.gap
        grid.setContentsMargins(0, gap, theme.METRICS.scroll_gap, gap)
        grid.setHorizontalSpacing(gap)
        grid.setVerticalSpacing(gap)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        preview = QFrame(objectName="summarySection")
        pcol = QVBoxLayout(preview)
        pcol.setContentsMargins(16, 12, 16, 14)
        pcol.setSpacing(8)
        phead = QHBoxLayout()
        phead.setSpacing(8)
        phead.addWidget(IconLabel(icons.icon("monitor", accent=True), theme.METRICS.icon_size))
        phead.addWidget(QLabel(_tr("Podgląd"), objectName="cardHeading"))
        phead.addStretch(1)
        pcol.addLayout(phead)
        self.screen = ScreenView()
        # Stały rozmiar 16:10: w kolumnie z zawijanym tekstem Qt liczył wysokość
        # podglądu dla szerszego pola i obraz wychodził wąski i wysoki.
        width = theme.METRICS.preview_width
        self.screen.setFixedSize(width, width * 10 // 16)
        pcol.addWidget(self.screen, 0, Qt.AlignmentFlag.AlignHCenter)
        self.screen_hint = QLabel(objectName="cardNote")
        self.screen_hint.setWordWrap(True)
        self.screen_hint.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        pcol.addWidget(self.screen_hint)

        change = _tr("Zmień…")
        self.sections: dict[str, _Section] = {}
        for key, title, action, shape in (
                (PAGE_GENERAL, _tr("Ogólne"), change, "info"),
                (PAGE_SYSTEM, _tr("System"), change, "chip"),
                (PAGE_DISPLAY, _tr("Ekran"), change, "monitor"),
                (PAGE_STORAGE, _tr("Dyski i napędy"), change, "disc"),
                (PAGE_NETWORK, _tr("Sieć"), change, "network"),
                (PAGE_USB, _tr("USB"), change, "usb"),
                (PAGE_SHARES, _tr("Foldery wspólne"), change, "folder"),
                (PAGE_GUEST, _tr("Schowek"), change, "clipboard")):
            section = _Section(title, action, shape)
            if section.button is not None:
                section.button.clicked.connect(lambda _c=False, k=key: self.settings_requested.emit(k))
            self.sections[key] = section
        self._grid = grid
        self._preview = preview
        self._two_columns: bool | None = None
        self._arrange(True)
        self.setWidget(body)

        self._details: MachineDetails | None = None
        self._disks: list[tuple[str, str]] = []
        self._drives: list[tuple[str, str]] = []
        self._nics: list[tuple[str, str]] = []
        self._addresses: list[str] = []

    # --- układ: dwie kolumny albo jedna (wąskie okno) ----------------------------

    def resizeEvent(self, event) -> None:  # noqa: ANN001, N802 (nazwa z Qt)
        super().resizeEvent(event)
        self._arrange(self.viewport().width() >= theme.METRICS.summary_two_columns_width)

    def _arrange(self, two_columns: bool) -> None:
        """Rozmieszcza ramki: dwie równe kolumny albo jedna, gdy okno jest wąskie."""
        if two_columns == self._two_columns:
            return
        self._two_columns = two_columns
        grid, sec, preview = self._grid, self.sections, self._preview
        widgets = [preview, *sec.values()]
        for widget in widgets:
            grid.removeWidget(widget)
        for row in range(grid.rowCount()):
            grid.setRowStretch(row, 0)
        if two_columns:
            # Podgląd obok sekcji Ogólne i System; dalej pary ramek tej samej wysokości.
            grid.addWidget(sec[PAGE_GENERAL], 0, 0)
            grid.addWidget(sec[PAGE_SYSTEM], 1, 0)
            grid.addWidget(preview, 0, 1, 2, 1)
            pairs = ((PAGE_DISPLAY, PAGE_STORAGE), (PAGE_NETWORK, PAGE_USB),
                     (PAGE_SHARES, PAGE_GUEST))
            for row, (left, right) in enumerate(pairs, start=2):
                grid.addWidget(sec[left], row, 0)
                grid.addWidget(sec[right], row, 1)
            grid.setColumnStretch(1, 1)
            grid.setRowStretch(len(pairs) + 2, 1)   # wolne miejsce pod siatką
        else:
            order = [sec[PAGE_GENERAL], preview, sec[PAGE_SYSTEM], sec[PAGE_DISPLAY],
                     sec[PAGE_STORAGE], sec[PAGE_NETWORK], sec[PAGE_USB], sec[PAGE_SHARES],
                     sec[PAGE_GUEST]]
            for row, widget in enumerate(order):
                grid.addWidget(widget, row, 0)
            grid.setColumnStretch(1, 0)
            grid.setRowStretch(len(order), 1)

    # --- dane ----------------------------------------------------------------------

    def set_info(self, info: MachineInfo, state_text: str) -> None:
        self.sections[PAGE_GENERAL].set_rows([
            (_tr("Nazwa"), info.name),
            (_tr("System"), os_name(self._details.os_id) if self._is(info) else "—"),
            (_tr("Stan"), state_text),
            (_tr("Start z komputerem"), self._autostart_text(info)),
            *self._note_rows(info),
        ])

    def _note_rows(self, info: MachineInfo) -> list[tuple[str, str]]:
        """Notatka, jeśli jest; długa skrócona, żeby nie rozpychała ramki."""
        note = self._details.note if self._is(info) else ""
        if not note:
            return []
        short = "\n".join(note.splitlines()[:NOTE_LINES])[:NOTE_CHARS].rstrip()
        return [(_tr("Notatka"), short if short == note else short + "…")]

    def _autostart_text(self, info: MachineInfo) -> str:
        if not self._is(info):
            return "—"
        return _tr("Tak") if self._details.autostart else _tr("Nie")

    def _is(self, info: MachineInfo) -> bool:
        return self._details is not None and self._details.info.uuid == info.uuid

    def set_details(self, details: MachineDetails, state_text: str) -> None:
        from kvimo.ui.vm_details import cores_text, memory_text, network_text, size_text

        if self._details is None or self._details.info.uuid != details.info.uuid:
            self._addresses = []
        self._details = details
        info = details.info
        self.set_info(info, state_text)
        memory = memory_text(info.memory_mib)
        if details.memory_locked:
            memory += _tr(", zablokowana")
        self.sections[PAGE_SYSTEM].set_rows([
            (_tr("Procesor"), cores_text(info.vcpus)),
            (_tr("Pamięć"), memory),
            (_tr("Uruchamianie"), firmware_text(details)),
            *([(_tr("Moduł TPM"), "2.0")] if details.tpm else []),
        ])
        disks = []
        for d in details.disks:
            if d.device != "disk":
                continue
            text = size_text(d.capacity_bytes) if d.capacity_bytes else "—"
            if d.allocation_bytes:
                text += _tr(" (zajęte {used})").format(used=size_text(d.allocation_bytes))
            disks.append((_tr("Dysk {name}").format(name=d.target), text))
        self._disks = disks
        self._show_storage()
        self._nics = [(_tr("Karta {n}").format(n=i + 1), network_text(n.kind)
                       + (f" ({n.source})" if n.source else ""))
                      for i, n in enumerate(details.nics)]
        self._show_network()
        self._show_guest(details)

    def set_graphics(self, text: str, memory: str = "",
                     host_cards: tuple[str, ...] = ()) -> None:
        # "Grafika" to wirtualna karta, przez którą widać obraz w oknie. Karta oddana
        # z komputera to osobny wiersz: bez niego "Zwykła" wygląda, jakby karty nie było.
        rows = [(_tr("Grafika"), text)]
        if memory:
            rows.append((_tr("Pamięć obrazu"), memory))
        for name in host_cards:
            rows.append((_tr("Karta z komputera"), name))
        self.sections[PAGE_DISPLAY].set_rows(rows)

    def set_drives(self, drives: list) -> None:
        """Napędy CD/DVD (isos.CdDrive): nazwa i włożona płyta."""
        self._drives = [(_tr("Napęd {name}").format(name=d.target),
                         os.path.basename(d.path) if d.path else _tr("pusty")) for d in drives]
        self._show_storage()

    def _show_storage(self) -> None:
        self.sections[PAGE_STORAGE].set_rows(self._disks + self._drives)

    def set_addresses(self, addresses: list[str]) -> None:
        self._addresses = list(addresses)
        self._show_network()

    def _show_network(self) -> None:
        rows = list(self._nics)
        if self._addresses:
            rows.append((_tr("Adres IP"), ", ".join(self._addresses)))
        self.sections[PAGE_NETWORK].set_rows(rows)

    def set_usb(self, names: list[str]) -> None:
        self.sections[PAGE_USB].set_rows([(_tr("Podpięte"), n) for n in names])

    def set_shares(self, items: list) -> None:
        """Wspólne foldery (shares.ShareStatus albo shares.Share)."""
        rows = []
        for item in items:
            s = getattr(item, "share", item)
            text = s.source + (_tr(" (tylko do odczytu)") if s.readonly else "")
            if getattr(item, "pending", False):
                text += _tr(" (po ponownym uruchomieniu)")
            rows.append((s.tag, text))
        self.sections[PAGE_SHARES].set_rows(rows)

    def _show_guest(self, details: MachineDetails) -> None:
        from kvimo.core.guest import integration_from

        running = details.info.state in (MachineState.RUNNING, MachineState.PAUSED)
        g = integration_from(details.channels, details.graphics, running)
        if not g.spice_graphics:
            text = _tr("Niedostępne (ekran VNC)")
        elif not g.spice_channel:
            text = _tr("Wyłączone")
        elif g.spice_connected:
            text = _tr("Działa")
        elif running:
            text = _tr("Brakuje programu w maszynie")
        else:
            text = _tr("Sprawdzę po uruchomieniu maszyny")
        self.sections[PAGE_GUEST].set_rows([(_tr("Schowek"), text)])
