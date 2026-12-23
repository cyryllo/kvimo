"""Klonowanie maszyny: pytanie o nazwę, kopiowanie w tle i informacja po zakończeniu.

Część okna głównego (MainWindow dziedziczy tę klasę), jak pozostałe moduły w ui/window.
"""

from __future__ import annotations

import logging

from typing import TYPE_CHECKING

from PyQt6.QtCore import QCoreApplication

from kvimo.core import builder, clone, guest, hostbridge, identity, machines, networks
from kvimo.core.clone import CloneBlocked, CloneProblem
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineDetails, MachineError, MachineInfo, MachineState
from kvimo.hw import hostnet
from kvimo.ui.dialogs import ErrorDialog, InfoDialog, show_error

if TYPE_CHECKING:
    from kvimo.ui.clone_dialog import CloneView

log = logging.getLogger(__name__)

IDENTITY_WAIT_CHECKS = 24   # odczyty szczegółów co 5 s, czyli dwie minuty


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
        name, options, hostname = dialog.new_name(), dialog.options(), dialog.hostname()
        start = dialog.start_box.isChecked()
        self._cloning = info.uuid
        self.details.show_info(info.uuid, _tr(
            "Tworzę maszynę „{name}”. Przy dużych dyskach potrwa to kilka minut. Możesz w tym "
            "czasie korzystać z innych maszyn.").format(name=name))

        def work() -> MachineInfo:
            uuid = clone.clone_machine(conn, info.uuid, name, options)
            if hostname:
                try:
                    identity.request(conn, uuid, hostname)
                except MachineError:
                    log.exception("Maszyna powstała, ale bez zapisu nazwy komputera")
            return machines.get_machine(conn, uuid)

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
            if not (info.template and view.details.is_windows) and not hostname:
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

    # --- nazwa komputera i klucze SSH przy pierwszym starcie ----------------------

    def _apply_identity(self, details: MachineDetails) -> None:
        """Wołane po każdym odczycie szczegółów wybranej maszyny (co 5 s, gdy działa)."""
        conn, uuid = self._connection, details.info.uuid
        if details.info.state is not MachineState.RUNNING:
            self._identity_tried.pop(uuid, None)
            return
        if conn is None or not details.new_hostname:
            return
        if details.channels.get(guest.AGENT_CHANNEL) != "connected":
            # Agent odzywa się dopiero, gdy system wstanie. Po dwóch minutach mówimy,
            # czego brakuje; gdy się jednak pojawi, dokończymy bez pytania.
            count = self._identity_tried.get(uuid, 0) + 1
            if count > 0:
                self._identity_tried[uuid] = count
            if count == IDENTITY_WAIT_CHECKS:
                self.details.show_info(uuid, _tr(
                    "Czekam z nadaniem nazwy komputera i kluczy SSH: w maszynie nie działa "
                    "qemu-guest-agent. W Debianie i Ubuntu zainstaluj go poleceniem: "
                    "sudo apt install qemu-guest-agent"))
            return
        if self._identity_tried.get(uuid, 0) < 0:
            return   # już próbowaliśmy przy tym uruchomieniu maszyny
        self._identity_tried[uuid] = -1
        name = details.new_hostname

        def done(outcome: identity.Outcome | None) -> None:
            if outcome is None:
                return
            text = _tr("System dostał nazwę „{name}”, własny identyfikator i nowe klucze SSH."
                       ).format(name=name)
            if outcome is identity.Outcome.DONE_RESTART:
                text += " " + _tr("Uruchom maszynę ponownie, żeby zaczął ich używać.")
            self.details.show_info(uuid, text)
            self._load_details(uuid)

        def failed(exc: Exception) -> None:
            if not isinstance(exc, identity.IdentityError):
                log.warning("Nazwa komputera maszyny %s: %r", uuid, exc)
                return   # np. maszyna właśnie się wyłączyła; spróbujemy przy następnym starcie
            from kvimo.ui.clone_dialog import identity_steps

            log.warning("Nazwa komputera maszyny %s: %s", uuid, exc.details)
            text = (_tr("Ten system nie pozwala Kvimo zmieniać ustawień z zewnątrz (tak jest "
                        "np. w Fedorze). Możesz zrobić to samemu.")
                    if exc.problem is identity.IdentityProblem.NOT_ALLOWED else
                    _tr("System w maszynie zgłosił błąd. Możesz zrobić to samemu."))
            InfoDialog(self, _tr("Nie udało się nadać nazwy i kluczy"), text,
                       steps=identity_steps(), steps_button=_tr("Pokaż, jak to zrobić")).exec()

        self.run_task(lambda: identity.apply(conn, uuid), done, failed)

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
