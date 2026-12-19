"""Okno "Dyski": pliki dysków maszyn w magazynie (lista, usuwanie, wybór do podłączenia).

CO: pokazuje każdy plik dysku z rozmiarem i tym, kto go używa. Nieużywany plik
(np. po odłączeniu dysku bez usuwania) można tu usunąć. W trybie wyboru okno
służy do podłączenia istniejącego dysku do maszyny.
DLACZEGO osobne okno, jak "Obrazy płyt": pliki dysków są wspólne dla magazynu,
nie dla jednej maszyny, a bez takiego miejsca zbędne pliki śmieciłyby w systemie.
"""

from __future__ import annotations

from typing import Any

from PyQt6.QtCore import QCoreApplication, QSize, Qt
from PyQt6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
)

from kvimo.core import disks
from kvimo.core.disks import DiskFile
from kvimo.ui import icons, theme
from kvimo.ui.dialogs import ConfirmDialog, ErrorDialog, show_error
from kvimo.ui.vm_details import size_text


def _tr(text: str) -> str:
    return QCoreApplication.translate("disk_library", text)


def _button(text: str, shape: str, primary: bool = False) -> QPushButton:
    b = QPushButton(icons.icon(shape, on_accent=primary), text)
    b.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
    if primary:
        b.setProperty("primary", True)
    return b


def usage_text(disk: DiskFile) -> str:
    if disk.used_by:
        return _tr("używa: {names}").format(names=", ".join(disk.used_by))
    if disk.in_snapshots:
        return _tr("potrzebny snapshotom: {names}").format(names=", ".join(disk.in_snapshots))
    return _tr("nieużywany")


def in_use_dialog(parent: Any, exc: disks.DiskInUse) -> None:
    """Wyjaśnia, czemu dysku nie można ruszyć (maszyna albo jej snapshoty)."""
    if exc.used_by:
        hint = _tr("Ten dysk jest podłączony do maszyny: {names}. Najpierw odłącz go w jej "
                   "ustawieniach.").format(names=", ".join(exc.used_by))
    else:
        hint = _tr("Ten dysk jest potrzebny snapshotom maszyny: {names}. Bez niego nie dałoby "
                   "się ich przywrócić. Najpierw usuń te snapshoty.").format(
                       names=", ".join(exc.in_snapshots))
    ErrorDialog(parent, _tr("Ten dysk jest w użyciu"), hint).exec()


class DiskLibraryDialog(QDialog):
    """Pliki dysków w magazynie. `pick_for`: nazwa maszyny, do której wybieramy dysk."""

    def __init__(self, window: Any, pick_for: str = "") -> None:
        super().__init__(window)
        self._window = window
        self._pick_for = pick_for
        self.selected = ""
        self.setWindowTitle(_tr("Dyski"))
        self.setMinimumSize(theme.METRICS.card_width + 80, 480)
        col = QVBoxLayout(self)
        col.setContentsMargins(28, 24, 28, 20)
        col.setSpacing(12)
        col.addWidget(QLabel(_tr("Dyski"), objectName="cardTitle"))
        if pick_for:
            text = _tr("Wybierz dysk, który chcesz podłączyć do maszyny {name}. Na liście są tylko "
                       "dyski, których nie używa żadna inna maszyna.").format(name=pick_for)
        else:
            text = _tr("Pliki dysków maszyn w magazynie (/var/lib/libvirt/images). Nieużywany "
                       "dysk, np. po odłączeniu od maszyny, możesz tu usunąć albo podłączyć do "
                       "maszyny w jej ustawieniach („Podłącz istniejący…”).")
        intro = QLabel(text, objectName="cardBody")
        intro.setWordWrap(True)
        col.addWidget(intro)

        self.list = QListWidget()
        self.list.itemSelectionChanged.connect(self._update)
        self.list.itemDoubleClicked.connect(lambda _i: self._choose() if pick_for else None)
        col.addWidget(self.list, 1)
        self.status = QLabel(objectName="muted")
        self.status.setWordWrap(True)
        col.addWidget(self.status)

        row = QHBoxLayout()
        row.setSpacing(12)
        self.b_delete = _button(_tr("Usuń dysk"), "trash")
        self.b_delete.clicked.connect(self._delete)
        row.addWidget(self.b_delete)
        row.addStretch(1)
        # W trybie wyboru "Anuluj"; zwykłe okno zamyka krzyżyk na pasku tytułu.
        if pick_for:
            self.b_delete.hide()
            cancel = _button(_tr("Anuluj"), "close")
            cancel.clicked.connect(self.reject)
            row.addWidget(cancel)
            self.b_choose = _button(_tr("Podłącz do maszyny"), "drive", primary=True)
            self.b_choose.clicked.connect(self._choose)
            row.addWidget(self.b_choose)
        col.addLayout(row)
        self._files: list[DiskFile] = []
        self.reload()

    # --- dane ------------------------------------------------------------------------

    def reload(self) -> None:
        conn = self._window.connection
        if conn is None:
            return

        def done(files: list[DiskFile]) -> None:
            if self._pick_for:
                files = [f for f in files if f.attachable_to(self._pick_for)]
            self._files = files
            self.list.clear()
            for disk in files:
                size = _tr("{size} (zajęte {used})").format(
                    size=size_text(disk.capacity_bytes), used=size_text(disk.allocation_bytes))
                item = QListWidgetItem(f"{disk.name}\n{size}  ·  {usage_text(disk)}")
                item.setData(Qt.ItemDataRole.UserRole, disk.path)
                item.setToolTip(disk.path)
                self.list.addItem(item)
            if not files:
                self.status.setText(_tr("Nie ma wolnych dysków do podłączenia.") if self._pick_for
                                    else _tr("W magazynie nie ma plików dysków."))
            else:
                unused = sum(1 for f in files if f.unused)
                self.status.setText(_tr("Nieużywane dyski: {count}.").format(count=unused)
                                    if not self._pick_for else "")
            self._update()

        self._window.run_task(lambda: disks.list_disk_files(conn), done, lambda exc: show_error(
            self, exc, _tr("Nie udało się odczytać listy dysków")))

    def selected_file(self) -> DiskFile | None:
        items = self.list.selectedItems()
        if not items:
            return None
        path = items[0].data(Qt.ItemDataRole.UserRole)
        return next((f for f in self._files if f.path == path), None)

    def _update(self) -> None:
        disk = self.selected_file()
        # Usunąć można tylko dysk, którego nic nie potrzebuje; podpowiedź mówi czemu.
        self.b_delete.setEnabled(disk is not None and disk.unused)
        if disk is not None and not disk.unused:
            self.b_delete.setToolTip(_tr("Tego dysku nie można usunąć: {why}.").format(
                why=usage_text(disk)))
        else:
            self.b_delete.setToolTip("")
        if self._pick_for:
            self.b_choose.setEnabled(disk is not None)

    # --- akcje ----------------------------------------------------------------------

    def _delete(self) -> None:
        conn = self._window.connection
        disk = self.selected_file()
        if conn is None or disk is None:
            return
        dialog = ConfirmDialog(
            self, _tr("Usunąć dysk „{name}”?").format(name=disk.name),
            _tr("Plik dysku ({size}) zniknie razem ze wszystkimi danymi. Tego nie da się "
                "cofnąć.").format(size=size_text(disk.capacity_bytes)),
            _tr("Usuń dysk"), danger=True)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        path = disk.path

        def error(exc: Exception) -> None:
            if isinstance(exc, disks.DiskInUse):
                in_use_dialog(self, exc)
                self.reload()
            else:
                show_error(self, exc, _tr("Nie udało się usunąć dysku"))

        self._window.run_task(lambda: disks.delete_disk_file(conn, path),
                              lambda _r: self.reload(), error)

    def _choose(self) -> None:
        disk = self.selected_file()
        if disk is not None:
            self.selected = disk.path
            self.accept()
