"""Klonowanie maszyny: pytanie o nazwę, kopiowanie w tle i informacja po zakończeniu.

Część okna głównego (MainWindow dziedziczy tę klasę), jak pozostałe moduły w ui/window.
"""

from __future__ import annotations

import logging

from PyQt6.QtCore import QCoreApplication

from kvimo.core import clone, machines
from kvimo.core.clone import CloneBlocked, CloneInfo, CloneProblem
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineDetails, MachineInfo
from kvimo.ui.dialogs import ErrorDialog, InfoDialog, show_error

log = logging.getLogger(__name__)


def _tr(text: str) -> str:
    return QCoreApplication.translate("MainWindow", text)


class CloneMixin:
    """Kopia wybranej maszyny. Naraz powstaje tylko jedna (kopiowanie zajmuje dysk)."""

    def _clone_blocks(self, uuid: str, action: str) -> bool:
        """Czy trwające klonowanie nie pozwala na akcję. Pokazuje wtedy wyjaśnienie.

        DLACZEGO: start albo usunięcie oryginału w trakcie kopiowania i tak odrzuci
        QEMU (blokada pliku), ale niezrozumiałym komunikatem.
        """
        if not self._cloning or (action != "clone" and uuid != self._cloning):
            return False
        InfoDialog(self, _tr("Trwa klonowanie"),
                   _tr("Poczekaj, aż Kvimo skończy kopiować dyski maszyny.")).exec()
        return True

    def _clone(self, conn: LibvirtConnection, info: MachineInfo) -> None:
        def work() -> tuple[CloneInfo, MachineDetails]:
            return clone.clone_info(conn, info.uuid), machines.get_details(conn, info.uuid)

        self.run_task(work, lambda r: self._clone_ask(conn, info, *r), self._clone_failed)

    def _clone_ask(self, conn: LibvirtConnection, info: MachineInfo, data: CloneInfo,
                   details: MachineDetails) -> None:
        from kvimo.ui.clone_dialog import CloneDialog

        names = {i.name for u in self.machine_list.uuids() if (i := self.machine_list.info(u))}
        dialog = CloneDialog(self, info.name, data, details.is_windows, names)
        if dialog.exec() != dialog.DialogCode.Accepted or self._connection is not conn:
            return
        if self._clone_blocks(info.uuid, "clone"):
            return
        name = dialog.new_name()
        self._cloning = info.uuid
        self.details.show_info(info.uuid, _tr(
            "Tworzę kopię „{name}”. Przy dużych dyskach potrwa to kilka minut. Możesz w tym "
            "czasie korzystać z innych maszyn.").format(name=name))

        def work() -> MachineInfo:
            return machines.get_machine(conn, clone.clone_machine(conn, info.uuid, name))

        def done(copy: MachineInfo) -> None:
            self._cloning = ""
            self.details.show_info(info.uuid, _tr("Kopia „{name}” jest gotowa.").format(name=name),
                                   hide_after_ms=15000)
            self.machine_list.upsert(copy)
            self._update_right()
            if self._quit_after_clone:
                self.quit_app()
            elif not self.isVisible():
                self.notify(_tr("Kopia „{name}” jest gotowa.").format(name=name))
            else:
                self.machine_list.select(copy.uuid)
                self._clone_ready(name, details.is_windows)

        def failed(exc: Exception) -> None:
            self._cloning = ""
            self.details.show_info(info.uuid, _tr("Kopia nie powstała."), hide_after_ms=15000)
            self._clone_failed(exc)
            if self._quit_after_clone:
                self.quit_app()

        self.run_task(work, done, failed)

    def _clone_ready(self, name: str, windows: bool) -> None:
        from kvimo.ui.clone_dialog import identity_steps

        title = _tr("Kopia „{name}” jest gotowa").format(name=name)
        if windows:
            InfoDialog(self, title, _tr(
                "Kopia ma w sieci tę samą nazwę komputera co oryginał. Jeśli będą działać "
                "razem, zmień ją w Windows: Ustawienia → System → Informacje → Zmień nazwę "
                "tego komputera.")).exec()
        else:
            InfoDialog(self, title, _tr(
                "System w kopii ma tę samą nazwę komputera i te same klucze co oryginał. "
                "Jeśli obie maszyny będą działać razem, warto to zmienić."),
                steps=identity_steps(), steps_button=_tr("Pokaż, jak to zrobić")).exec()

    def _clone_failed(self, exc: Exception) -> None:
        failure = _tr("Nie udało się sklonować maszyny")
        if not isinstance(exc, CloneBlocked):
            show_error(self, exc, failure)
            return
        reason = {
            CloneProblem.DISK_OUTSIDE_POOL: _tr(
                "Dysk tej maszyny leży poza magazynem dysków, więc Kvimo nie może go skopiować."),
            CloneProblem.SAVED_STATE: _tr(
                "Maszyna ma zapisany stan pracy. Uruchom ją, wyłącz i spróbuj ponownie."),
        }[exc.problem]
        ErrorDialog(self, failure, reason, str(exc)).exec()

    def _finish_clone_first(self) -> bool:
        """Przy zamykaniu programu: True, gdy trzeba najpierw dokończyć klonowanie.

        DLACZEGO: kopię dysku robi usługa libvirt, ale maszynę zapisuje dopiero Kvimo.
        Zamknięcie w połowie zostawiłoby plik dysku bez maszyny.
        """
        if not self._cloning:
            return False
        if not self._quit_after_clone:
            self._quit_after_clone = True
            text = _tr("Trwa klonowanie maszyny. Kvimo zakończy się samo, gdy skończy.")
            if self.tray_active():
                self.notify(text)
            else:
                InfoDialog(self, _tr("Trwa klonowanie"), text).exec()
        self.hide()
        return True
