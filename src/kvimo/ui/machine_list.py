"""Lewa kolumna okna głównego: lista maszyn ze stanem i miniaturą ekranu.

Każda maszyna to przycisk (do wyboru myszą i klawiaturą). Wyłączona maszyna
ma plakietkę ze znakiem systemu (albo z inicjałami, gdy systemu nie
znamy), działająca ma ten znak w rogu i pokazuje miniaturę ekranu (plan, etap 1).
"""

from __future__ import annotations

from PyQt6.QtCore import QCoreApplication, QPoint, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QContextMenuEvent, QImage, QKeySequence, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from kvimo.core import systems
from kvimo.core.machines import MachineInfo, MachineState
from kvimo.core.systems import OsFamily
from kvimo.ui import icons, theme


def state_text(state: MachineState) -> str:
    """Stan maszyny po polsku, jak w makiecie."""
    tr = QCoreApplication.translate
    return {
        MachineState.RUNNING: tr("machine", "Działa"),
        MachineState.PAUSED: tr("machine", "Wstrzymana"),
        MachineState.SHUTOFF: tr("machine", "Wyłączona"),
        MachineState.OTHER: tr("machine", "Wymaga uwagi"),
    }[state]


def machine_state_text(info: MachineInfo) -> str:
    """Stan maszyny; wyłączony szablon to "Szablon", bo i tak się go nie uruchamia."""
    if info.template and info.state is MachineState.SHUTOFF:
        return QCoreApplication.translate("machine", "Szablon")
    return state_text(info.state)


def state_key(state: MachineState) -> str:
    """Wartość właściwości "state" dla arkusza stylów (kolor tekstu stanu)."""
    return state.name.lower()


def initials(name: str) -> str:
    """Dwie litery na plakietkę: "Debian 13" -> "De", jak w makiecie."""
    letters = [c for c in name if c.isalnum()]
    if not letters:
        return "?"
    return (letters[0].upper() + (letters[1].lower() if len(letters) > 1 else ""))


def system_key(info: MachineInfo) -> str:
    """Nazwa znaku systemu w icons.system_pixmap albo "", gdy systemu nie znamy."""
    if (system := systems.find(info.os_id)) is not None:
        return system.key
    return {OsFamily.LINUX: "linux", OsFamily.WINDOWS: "windows"}.get(
        systems.family(info.os_id), "")


def tile_color(info: MachineInfo) -> str:
    """Tło plakietki: kolor dystrybucji, a gdy jej nie znamy, stały kolor z nazwy maszyny."""
    return theme.system_color(system_key(info)) or theme.badge_color(info.name)


def repolish(widget: QWidget) -> None:
    """Qt nie przelicza stylu sam po zmianie właściwości używanej w arkuszu.

    DLACZEGO przez setStyleSheet, a nie style().unpolish/polish: polish odświeża
    kolory, ale nie odstępy (padding) widżetu, który jest już na ekranie. Znaczek
    zmieniony z "bez rodzaju" na "ok" miał wtedy zielone tło bez marginesów
    (sprawdzone na Qt 6.11). Ponowne ustawienie arkusza przelicza wszystko;
    własny arkusz widżetu (np. kolor plakietki) zostaje bez zmian.
    """
    sheet = widget.styleSheet()
    widget.setStyleSheet(sheet + " ")
    widget.setStyleSheet(sheet)


class MachineItem(QPushButton):
    """Jedna maszyna na liście."""

    menu_requested = pyqtSignal(QPoint)   # prawy przycisk albo klawisz Menu; punkt na ekranie

    def __init__(self, info: MachineInfo) -> None:
        super().__init__(objectName="machineItem")
        self.setCheckable(True)
        self.uuid = info.uuid
        m = theme.METRICS

        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(12)
        self._badge = QLabel(objectName="badge")
        self._badge.setFixedSize(m.thumb_width, m.thumb_height)
        self._badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self._badge)

        text = QVBoxLayout()
        text.setSpacing(2)
        self._name = QLabel(objectName="machineName")
        self._name.setTextFormat(Qt.TextFormat.PlainText)
        self._state = QLabel(objectName="machineState")
        text.addWidget(self._name)
        text.addWidget(self._state)
        row.addLayout(text, 1)

        # Kliknięcie w etykietę ma trafić do przycisku.
        for label in (self._badge, self._name, self._state):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        self.info = info
        # Plakietka od początku, także dla działającej maszyny: miniatura może nie
        # przyjść wcale (np. przy akceleracji 3D), a puste pole wyglądałoby na błąd.
        self.show_badge()
        self.update_info(info)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:  # noqa: N802 (nazwa z Qt)
        event.accept()
        self.menu_requested.emit(event.globalPos())

    def update_info(self, info: MachineInfo) -> None:
        self.info = info
        self._name.setText(info.name)
        self._state.setText(machine_state_text(info))
        self._state.setProperty("state", state_key(info.state))
        repolish(self._state)
        self.setAccessibleName(f"{info.name}, {machine_state_text(info)}")
        # Bez miniatury (np. przy akceleracji 3D) plakietka zostaje także działającej maszynie.
        if (info.state not in (MachineState.RUNNING, MachineState.PAUSED)
                or self._badge.objectName() == "badge"):
            self.show_badge()

    def show_badge(self) -> None:
        self._badge.setObjectName("badge")
        system = system_key(self.info)
        if system:
            self._badge.setText("")
            self._badge.setPixmap(icons.system_pixmap(system, theme.METRICS.system_icon))
        else:
            self._badge.setPixmap(QPixmap())
            self._badge.setText(initials(self.info.name))
        # Kolor plakietki z palety motywu (tile_color), nie wpisany tutaj.
        self._badge.setStyleSheet(f"background: {tile_color(self.info)};")
        repolish(self._badge)

    def _draw_system(self, thumb: QPixmap) -> None:
        """Mały znak systemu w prawym dolnym rogu miniatury, na tle w kolorze plakietki."""
        system = system_key(self.info)
        if not system:
            return
        m = theme.METRICS
        side = m.system_icon_small + 4
        size = thumb.deviceIndependentSize()
        # Miniatura bywa większa od pola (przycięta z obu stron): liczymy róg tego, co widać.
        right = (size.width() + min(size.width(), m.thumb_width)) / 2
        bottom = (size.height() + min(size.height(), m.thumb_height)) / 2
        painter = QPainter(thumb)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing
                               | QPainter.RenderHint.SmoothPixmapTransform)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tile_color(self.info)))
        box = QRectF(right - side, bottom - side, side, side)
        painter.drawRoundedRect(box, 4, 4)
        mark = icons.system_pixmap(system, m.system_icon_small)
        painter.drawPixmap(box.adjusted(2, 2, -2, -2), mark, QRectF(mark.rect()))
        painter.end()

    def show_thumbnail(self, image: QImage) -> None:
        """Miniatura ekranu zamiast plakietki (tylko działająca maszyna)."""
        if self.info.state not in (MachineState.RUNNING, MachineState.PAUSED):
            return
        m = theme.METRICS
        dpr = self.devicePixelRatioF()
        scaled = image.scaled(int(m.thumb_width * dpr), int(m.thumb_height * dpr),
                              Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                              Qt.TransformationMode.SmoothTransformation)
        pixmap = QPixmap.fromImage(scaled)
        pixmap.setDevicePixelRatio(dpr)
        self._draw_system(pixmap)
        self._badge.setObjectName("thumb")
        self._badge.setStyleSheet("")
        self._badge.setText("")
        self._badge.setPixmap(pixmap)
        repolish(self._badge)


class MachineList(QWidget):
    """Lista maszyn. Wysyła `selected(uuid)` po wyborze maszyny."""

    selected = pyqtSignal(str)
    menu_requested = pyqtSignal(str, QPoint)   # (uuid, punkt na ekranie)

    def __init__(self) -> None:
        super().__init__(objectName="sidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedWidth(theme.METRICS.sidebar_width)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText(self.tr("Szukaj maszyny"))
        self.search.setAccessibleName(self.tr("Szukaj maszyny"))
        self.search.setClearButtonEnabled(True)
        # Tylko kliknięcie lub Ctrl+F: inaczej pole zabiera klawiaturę zaraz po starcie.
        self.search.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.search.setToolTip(self.tr("Skrót: {keys}. Enter wybiera pierwszą znalezioną.").format(
            keys=QKeySequence(QKeySequence.StandardKey.Find).toString(
                QKeySequence.SequenceFormat.NativeText)))
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._select_first_found)
        outer.addWidget(self.search)
        outer.addWidget(QLabel(self.tr("MASZYNY"), objectName="sectionLabel"))
        self._nothing = QLabel(self.tr("Żadna maszyna nie pasuje."), objectName="cardNote")
        self._nothing.hide()
        outer.addWidget(self._nothing)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget(objectName="scrollBody")
        self._column = QVBoxLayout(body)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(8)
        # Szablony mają osobną część pod maszynami; jej nagłówek znika, gdy ich nie ma.
        self._templates_label = QLabel(self.tr("SZABLONY"), objectName="sectionLabel")
        self._templates_label.setContentsMargins(0, 8, 0, 0)
        self._templates_label.hide()
        self._templates = QVBoxLayout()
        self._templates.setSpacing(8)
        self._column.addWidget(self._templates_label)
        self._column.addLayout(self._templates)
        self._column.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._items: dict[str, MachineItem] = {}

    # --- dane ----------------------------------------------------------------

    def set_machines(self, machines: list[MachineInfo]) -> None:
        """Zastępuje całą listę (po połączeniu). Zachowuje wybór, jeśli maszyna jest dalej."""
        current = self.current_uuid()
        for uuid in list(self._items):
            self.remove(uuid)
        for info in machines:
            self.upsert(info)
        if current and current in self._items:
            self.select(current)
        elif machines:
            self.select(machines[0].uuid)

    def upsert(self, info: MachineInfo) -> None:
        """Dodaje maszynę albo odświeża jej stan. Kolejność: alfabetycznie po nazwie."""
        item = self._items.get(info.uuid)
        if item is not None:
            moved = item.info.name != info.name or item.info.template != info.template
            column = self._templates if item.info.template else self._column
            item.update_info(info)
            if not moved:
                return
            column.removeWidget(item)
        else:
            item = MachineItem(info)
            item.clicked.connect(lambda _=False, u=info.uuid: self.selected.emit(u))
            item.menu_requested.connect(
                lambda pos, u=info.uuid: self.menu_requested.emit(u, pos))
            self._group.addButton(item)
            self._items[info.uuid] = item
        column = self._templates if info.template else self._column
        column.insertWidget(self._position_for(info), item)
        self._filter()

    # --- szukanie ------------------------------------------------------------

    def _filter(self, _text: str = "") -> None:
        """Pokazuje maszyny z szukanym tekstem w nazwie. Wielkość liter nie ma znaczenia."""
        wanted = self.search.text().strip().casefold()
        found = []
        for item in self._items.values():
            match = wanted in item.info.name.casefold()
            item.setVisible(match)
            if match:
                found.append(item)
        self._templates_label.setVisible(any(i.info.template for i in found))
        self._nothing.setVisible(bool(wanted) and not found)

    def focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    def _select_first_found(self) -> None:
        uuid = self.first_uuid()
        if uuid and not self._items[uuid].isHidden():
            self.select(uuid)

    def _position_for(self, info: MachineInfo) -> int:
        return sum(1 for u, i in self._items.items()
                   if u != info.uuid and i.info.template == info.template
                   and (i.info.name.casefold(), u) < (info.name.casefold(), info.uuid))

    def remove(self, uuid: str) -> None:
        item = self._items.pop(uuid, None)
        if item is None:
            return
        was_selected = item.isChecked()
        self._group.removeButton(item)
        (self._templates if item.info.template else self._column).removeWidget(item)
        self._filter()
        item.deleteLater()
        if was_selected:
            first = self.first_uuid()
            if first:
                self.select(first)
            else:
                self.selected.emit("")

    def select(self, uuid: str) -> None:
        item = self._items.get(uuid)
        if item is not None:
            if item.isHidden():
                self.search.clear()   # np. nowa kopia: wybrana maszyna musi być widoczna
            item.setChecked(True)
            self.selected.emit(uuid)

    def set_thumbnail(self, uuid: str, image: QImage) -> None:
        item = self._items.get(uuid)
        if item is not None:
            item.show_thumbnail(image)

    # --- odczyt --------------------------------------------------------------

    def current_uuid(self) -> str:
        item = self._group.checkedButton()
        return item.uuid if isinstance(item, MachineItem) else ""

    def first_uuid(self) -> str:
        """Pierwsza maszyna na liście; przy szukaniu pierwsza ze znalezionych."""
        columns = (self._column, self._templates)
        items = [w for c in columns for i in range(c.count())
                 if isinstance(w := c.itemAt(i).widget(), MachineItem)]
        shown = [w for w in items if not w.isHidden()]
        return (shown or items)[0].uuid if items else ""

    def info(self, uuid: str) -> MachineInfo | None:
        item = self._items.get(uuid)
        return item.info if item is not None else None

    def uuids(self) -> list[str]:
        return list(self._items)

    def count(self) -> int:
        return len(self._items)
