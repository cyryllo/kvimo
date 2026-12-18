"""Snapshoty wybranej maszyny: lista, utworzenie, przywrócenie, usunięcie.

Część okna głównego (MainWindow dziedziczy tę klasę). Metody korzystają z pól
okna (connection, details, machine_list, run_task...). Teksty przez _tr() z kontekstem
"MainWindow": tak jak przed wydzieleniem, więc tłumaczenia pasują bez zmian.
"""

from __future__ import annotations

import logging

from PyQt6.QtCore import pyqtSlot, QCoreApplication

from kvimo.core import snapshots
from kvimo.core.machines import MachineState
from kvimo.ui.dialogs import ConfirmDialog, ErrorDialog, show_error
from kvimo.ui.snapshots_tab import CreateSnapshotDialog

log = logging.getLogger(__name__)


def _tr(text: str) -> str:
    return QCoreApplication.translate("MainWindow", text)


class SnapshotsMixin:
    """Zakładka i karta Snapshoty."""

    # --- snapshoty -------------------------------------------------------------

    def _load_snapshots(self, uuid: str) -> None:
        conn = self._connection
        if conn is None:
            return
        self.run_task(lambda: snapshots.list_snapshots(conn, uuid),
                      lambda items: self.details.set_snapshots(uuid, items),
                      lambda exc: log.warning("Snapshoty maszyny %s: %r", uuid, exc))

    @pyqtSlot(str, str)
    def _on_snapshot_action(self, action: str, name: str) -> None:
        conn = self._connection
        info = self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        reload = lambda _result=None: self._load_snapshots(uuid)  # noqa: E731

        if action == "create":
            running = info.state in (MachineState.RUNNING, MachineState.PAUSED)
            if running and self._has_accel3d(uuid):
                # QEMU nie zapisze stanu karty 3D ("virgl is not yet migratable"),
                # więc zamiast błędu libvirt mówimy wprost, co zrobić.
                ErrorDialog(self, _tr("Snapshot dopiero po wyłączeniu maszyny"),
                            _tr("Ta maszyna ma akcelerację 3D, a stanu karty 3D nie da się "
                                "zapisać. Wyłącz maszynę i zrób snapshot wtedy (zapisze się "
                                "stan dysku).")).exec()
                return
            dialog = CreateSnapshotDialog(self, info.name, running)
            if dialog.exec() != dialog.DialogCode.Accepted:
                return
            snap_name, desc = dialog.name.text(), dialog.description.text()
            self.run_task(lambda: snapshots.create_snapshot(conn, uuid, snap_name, desc), reload,
                          lambda exc: show_error(self, exc, _tr("Nie udało się zrobić snapshotu")))
        elif action == "revert" and name:
            title = self.details.snapshots_tab.selected_title() or name
            dialog = ConfirmDialog(
                self, _tr("Przywrócić snapshot „{name}”?").format(name=title),
                _tr("Maszyna wróci do stanu z chwili snapshotu. Wszystko, co zmieniło się "
                        "od tamtej pory, przepadnie, chyba że najpierw zrobisz nowy snapshot."),
                _tr("Przywróć"), danger=True)
            if dialog.exec() != dialog.DialogCode.Accepted:
                return
            self.run_task(lambda: snapshots.revert(conn, uuid, name), reload,
                          lambda exc: show_error(self, exc, _tr("Nie udało się przywrócić snapshotu")))
        elif action == "delete" and name:
            title = self.details.snapshots_tab.selected_title() or name
            dialog = ConfirmDialog(
                self, _tr("Usunąć snapshot „{name}”?").format(name=title),
                _tr("Maszyna zostanie w obecnym stanie. Do tego snapshotu nie da się "
                        "już wrócić."), _tr("Usuń snapshot"), danger=True)
            if dialog.exec() != dialog.DialogCode.Accepted:
                return
            self.run_task(lambda: snapshots.delete_snapshot(conn, uuid, name), reload,
                          lambda exc: show_error(self, exc, _tr("Nie udało się usunąć snapshotu")))
