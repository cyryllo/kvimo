"""Klonowanie maszyny: pytanie o nazwę, kopiowanie w tle i informacja po zakończeniu.

Część okna głównego (MainWindow dziedziczy tę klasę), jak pozostałe moduły w ui/window.
"""

from __future__ import annotations

import logging

from typing import TYPE_CHECKING

from PyQt6.QtCore import QCoreApplication

from kvimo.core import builder, clone, hostbridge, machines, networks
from kvimo.core.clone import CloneBlocked, CloneProblem
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineInfo
from kvimo.hw import hostnet
from kvimo.ui.dialogs import ErrorDialog, InfoDialog, show_error

if TYPE_CHECKING:
    from kvimo.ui.clone_dialog import CloneView

log = logging.getLogger(__name__)


def _tr(text: str) -> str:
    return QCoreApplication.translate("MainWindow", text)


class CloneMixin:
    """Kopia wybranej maszyny albo maszyna z szablonu. Naraz powstaje tylko jedna (kopiowanie zajmuje dysk)."""

    def _clone_blocks(self, uuid: str, action: str) -> bool:
        """Czy trwające kopiowanie dysków (klon, import, eksport) nie pozwala na akcję. Pokazuje wtedy wyjaśnienie.

        DLACZEGO: start albo usunięcie oryginału w trakcie kopiowania i tak odrzuci
        QEMU (blokada pliku), ale niezrozumiałym komunikatem.
        """
        if not self._cloning or (action not in ("clone", "export", "import")
                                 and uuid != self._cloning):
            return False
        InfoDialog(self, _tr("Trwa kopiowanie dysków"),
                   _tr("Poczekaj, aż Kvimo skończy kopiować dyski maszyny.")).exec()
        return True

    def _clone(self, conn: LibvirtConnection, info: MachineInfo) -> None:
        from kvimo.ui.clone_dialog import CloneView

        def work() -> CloneView:
            return CloneView(
                info=clone.clone_info(conn, info.uuid),
                details=machines.get_details(conn, info.uuid),
                host=builder.host_resources(conn),
                nics=networks.list_nics(conn, info.uuid),
                networks=networks.list_networks(conn),
                uplink=hostnet.uplink(),
                bridge=hostbridge.BRIDGE if hostbridge.bridge_active() else "")

        self.run_task(work, lambda view: self._clone_ask(conn, info, view), self._clone_failed)

    def _clone_ask(self, conn: LibvirtConnection, info: MachineInfo, view: CloneView) -> None:
        from kvimo.ui.clone_dialog import CloneDialog

        names = {i.name for u in self.machine_list.uuids() if (i := self.machine_list.info(u))}
        dialog = CloneDialog(self, view, names)
        if dialog.exec() != dialog.DialogCode.Accepted or self._connection is not conn:
            return
        if self._clone_blocks(info.uuid, "clone"):
            return
        name, options = dialog.new_name(), dialog.options()
        start = dialog.start_box.isChecked()
        self._cloning = info.uuid
        self.details.show_info(info.uuid, _tr(
            "Tworzę maszynę „{name}”. Przy dużych dyskach potrwa to kilka minut. Możesz w tym "
            "czasie korzystać z innych maszyn.").format(name=name))

        def work() -> MachineInfo:
            return machines.get_machine(conn, clone.clone_machine(conn, info.uuid, name,
                                                                 options))

        def done(copy: MachineInfo) -> None:
            self._cloning = ""
            ready = _tr("Maszyna „{name}” jest gotowa.").format(name=name)
            self.details.show_info(info.uuid, ready, hide_after_ms=15000)
            self.machine_list.upsert(copy)
            self._update_right()
            if self._quit_after_clone:
                self.quit_app()
                return
            if not self.isVisible():
                self.notify(ready)
                if start:
                    self.start_machine(copy.uuid, open_screen=False)
                return
            self.machine_list.select(copy.uuid)
            # Windows z szablonu po sysprep sam nadaje sobie nową nazwę.
            if not (info.template and view.details.is_windows):
                self._clone_ready(name, view.details.is_windows)
            if start:
                self.start_machine(copy.uuid, open_screen=True)

        def failed(exc: Exception) -> None:
            self._cloning = ""
            self.details.show_info(info.uuid, _tr("Maszyna nie powstała."), hide_after_ms=15000)
            self._clone_failed(exc)
            if self._quit_after_clone:
                self.quit_app()

        self.run_task(work, done, failed)

    def _clone_ready(self, name: str, windows: bool) -> None:
        from kvimo.ui.clone_dialog import identity_steps

        title = _tr("Maszyna „{name}” jest gotowa").format(name=name)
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
        failure = _tr("Nie udało się utworzyć kopii maszyny")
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
        """Przy zamykaniu programu: True, gdy trzeba najpierw dokończyć kopiowanie dysków.

        DLACZEGO: kopię dysku robi usługa libvirt, ale maszynę zapisuje dopiero Kvimo.
        Zamknięcie w połowie zostawiłoby plik dysku bez maszyny.
        """
        if not self._cloning:
            return False
        if not self._quit_after_clone:
            self._quit_after_clone = True
            text = _tr("Trwa kopiowanie dysków. Kvimo zakończy się samo, gdy skończy.")
            if self.tray_active():
                self.notify(text)
            else:
                InfoDialog(self, _tr("Trwa kopiowanie dysków"), text).exec()
        self.hide()
        return True
