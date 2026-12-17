"""Snapshoty w oknie: zakładka "Snapshoty", karta w "Przeglądzie" i okno nowego snapshotu.

Widżety nie wołają core. Wysyłają sygnał `requested(akcja, nazwa)`:
"create" (otwiera okno z nazwą), "revert", "delete"; resztę robi okno główne.
"""

from __future__ import annotations

from datetime import datetime

from PyQt6.QtCore import QCoreApplication, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
    QVBoxLayout, QWidget,
)

from kvimo.core.snapshots import MAX_NAME, SnapshotInfo, default_name
from kvimo.ui import icons, theme
from kvimo.ui.vm_details import card, plural_pl


def _tr(text: str) -> str:
    return QCoreApplication.translate("snapshots", text)


def relative_time(when: datetime, now: datetime | None = None) -> str:
    """Czas względny jak w makiecie: "przed chwilą", "wczoraj", "3 dni temu"."""
    now = now or datetime.now()
    seconds = (now - when).total_seconds()
    if seconds < 60:
        return _tr("przed chwilą")
    if seconds < 3600:
        n = int(seconds // 60)
        return f"{n} " + plural_pl(n, _tr("minutę temu"), _tr("minuty temu"), _tr("minut temu"))
    days = (now.date() - when.date()).days
    if days == 0:
        return _tr("dzisiaj, {time}").format(time=when.strftime("%H:%M"))
    if days == 1:
        return _tr("wczoraj")
    if days < 30:
        return _tr("{n} dni temu").format(n=days)
    return when.strftime("%Y-%m-%d")


def _button(text: str, shape: str, primary: bool = False) -> QPushButton:
    b = QPushButton(icons.icon(shape, on_accent=primary), text)
    b.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
    if primary:
        b.setProperty("primary", True)
    return b


class SnapshotsTab(QWidget):
    """Zakładka z pełną listą snapshotów i przyciskami Przywróć / Usuń."""

    requested = pyqtSignal(str, str)   # (akcja, nazwa snapshotu)

    def __init__(self) -> None:
        super().__init__()
        col = QVBoxLayout(self)
        col.setContentsMargins(0, theme.METRICS.gap, 0, 0)
        col.setSpacing(12)
        note = QLabel(_tr("Snapshot zapamiętuje stan maszyny. Możesz do niego wrócić, np. gdy "
                          "aktualizacja coś zepsuje. Snapshot działającej maszyny zapisuje też "
                          "jej pamięć."), objectName="muted")
        note.setWordWrap(True)
        col.addWidget(note)

        self.list = QListWidget()
        self.list.itemSelectionChanged.connect(self._update_buttons)
        col.addWidget(self.list, 1)
        self.empty = QLabel(_tr("Ta maszyna nie ma jeszcze snapshotów."), objectName="muted")
        col.addWidget(self.empty)

        row = QHBoxLayout()
        row.setSpacing(12)
        self.b_create = _button(_tr("Zrób snapshot"), "camera", primary=True)
        self.b_revert = _button(_tr("Przywróć"), "restore")
        self.b_delete = _button(_tr("Usuń"), "trash")
        self.b_create.clicked.connect(lambda: self.requested.emit("create", ""))
        self.b_revert.clicked.connect(lambda: self.requested.emit("revert", self.selected()))
        self.b_delete.clicked.connect(lambda: self.requested.emit("delete", self.selected()))
        row.addWidget(self.b_create)
        row.addStretch(1)
        row.addWidget(self.b_revert)
        row.addWidget(self.b_delete)
        col.addLayout(row)
        self._update_buttons()

    def selected(self) -> str:
        """Identyfikator (SnapshotInfo.id) zaznaczonego snapshotu."""
        items = self.list.selectedItems()
        return items[0].data(Qt.ItemDataRole.UserRole) if items else ""

    def selected_title(self) -> str:
        items = self.list.selectedItems()
        return items[0].data(Qt.ItemDataRole.UserRole + 1) if items else ""

    def set_snapshots(self, items: list[SnapshotInfo]) -> None:
        keep = self.selected()
        self.list.clear()
        for snap in items:
            extra = [relative_time(snap.created)]
            if snap.with_memory:
                extra.append(_tr("z pamięcią"))
            if snap.current:
                extra.append(_tr("bieżący"))
            text = f"{snap.name}  ·  {', '.join(extra)}"
            if snap.description:
                text += f"\n{snap.description}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, snap.id)
            item.setData(Qt.ItemDataRole.UserRole + 1, snap.name)
            item.setToolTip(snap.created.strftime("%Y-%m-%d %H:%M:%S"))
            self.list.addItem(item)
            if snap.id == keep:
                item.setSelected(True)
        self.empty.setVisible(not items)
        self.list.setVisible(bool(items))
        self._update_buttons()

    def _update_buttons(self) -> None:
        has = bool(self.selected())
        self.b_revert.setEnabled(has)
        self.b_delete.setEnabled(has)


class SnapshotsCard(QWidget):
    """Karta "Snapshoty" w Przeglądzie: trzy najnowsze i przycisk "Zrób snapshot"."""

    requested = pyqtSignal(str, str)
    SHOWN = 3

    def __init__(self) -> None:
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame, self._layout = card(_tr("Snapshoty"))
        outer.addWidget(frame)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(10)
        self._layout.addLayout(self._rows)
        self._empty = QLabel(_tr("Brak snapshotów."), objectName="muted")
        self._layout.addWidget(self._empty)
        self._layout.addStretch(1)
        create = _button(_tr("Zrób snapshot"), "camera")
        create.clicked.connect(lambda: self.requested.emit("create", ""))
        self._layout.addWidget(create, 0, Qt.AlignmentFlag.AlignLeft)

    def set_snapshots(self, items: list[SnapshotInfo]) -> None:
        while self._rows.count():
            widget = self._rows.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        for snap in items[: self.SHOWN]:
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            name = QLabel(snap.name)
            name.setTextFormat(Qt.TextFormat.PlainText)
            line.addWidget(name, 1)
            line.addWidget(QLabel(relative_time(snap.created), objectName="cardNote"))
            self._rows.addWidget(row)
        self._empty.setVisible(not items)


class CreateSnapshotDialog(QDialog):
    """Pyta o nazwę (i opcjonalny opis) nowego snapshotu."""

    def __init__(self, parent: QWidget | None, machine: str, running: bool) -> None:
        super().__init__(parent)
        self.setWindowTitle(_tr("Nowy snapshot"))
        self.setMinimumWidth(theme.METRICS.card_width - 120)
        col = QVBoxLayout(self)
        col.setContentsMargins(28, 24, 28, 20)
        col.setSpacing(12)
        col.addWidget(QLabel(_tr("Nowy snapshot maszyny „{name}”").format(name=machine),
                             objectName="cardTitle"))
        hint = (_tr("Maszyna działa: na kilka sekund się zatrzyma, żeby zapisać pamięć.")
                if running else _tr("Maszyna jest wyłączona: zapisany zostanie stan dysku."))
        info = QLabel(hint, objectName="cardBody")
        info.setWordWrap(True)
        col.addWidget(info)

        col.addWidget(QLabel(_tr("Nazwa")))
        self.name = QLineEdit(default_name())
        self.name.setMaxLength(MAX_NAME)
        self.name.selectAll()
        col.addWidget(self.name)
        col.addWidget(QLabel(_tr("Opis (nieobowiązkowy)")))
        self.description = QLineEdit()
        self.description.setPlaceholderText(_tr("np. przed aktualizacją systemu"))
        col.addWidget(self.description)

        row = QHBoxLayout()
        row.addStretch(1)
        cancel = _button(_tr("Anuluj"), "close")
        cancel.clicked.connect(self.reject)
        ok = _button(_tr("Zrób snapshot"), "camera", primary=True)
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        col.addSpacing(8)
        col.addLayout(row)
