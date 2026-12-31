"""Akcje na maszynie: start (z pomocnikiem instalatora Windows), wstrzymanie,
wyłączenie, ekran (virt-viewer), usuwanie i nowa maszyna z kreatora.

Część okna głównego (MainWindow dziedziczy tę klasę). Metody korzystają z pól
okna (connection, details, machine_list, run_task...). Teksty przez _tr() z kontekstem
"MainWindow": tak jak przed wydzieleniem, więc tłumaczenia pasują bez zmian.
"""

from __future__ import annotations

import logging

from PyQt6.QtCore import QCoreApplication, QPoint, pyqtSlot
from PyQt6.QtWidgets import QMenu

from kvimo.core import console, guest, machines, rdp, settings, shortcuts, storage, systems
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import (
    MachineDetails, MachineError, MachineInfo, MachineProblem, MachineState,
)
from kvimo.ui.dialogs import ConfirmDialog, ErrorDialog, InfoDialog, show_error
from kvimo.ui.icons import icon
from kvimo.ui.vm_details import size_text
from kvimo.ui.vm_summary import PAGE_GENERAL

log = logging.getLogger(__name__)


def _tr(text: str) -> str:
    return QCoreApplication.translate("MainWindow", text)


class ActionsMixin:
    """Akcje na wybranej maszynie i tworzenie nowej."""

    # --- nowa maszyna --------------------------------------------------------------

    def new_machine(self) -> None:
        """Otwiera kreator. Po utworzeniu wybiera maszynę, a na życzenie ją uruchamia."""
        conn = self._connection
        if conn is None:
            return
        from kvimo.ui.wizard_new_vm import NewMachineWizard  # okno ładowane dopiero tutaj

        wizard = NewMachineWizard(self)
        if wizard.exec() != wizard.DialogCode.Accepted or not wizard.created_uuid:
            self.check_network()
            return
        uuid, start = wizard.created_uuid, wizard.start_after
        self.check_network()   # kreator mógł właśnie włączyć sieć

        def show(info: MachineInfo) -> None:
            self.machine_list.upsert(info)
            self._update_right()
            self.machine_list.select(uuid)

        self.run_task(lambda: machines.get_machine(conn, uuid), show)
        if start:
            self.start_machine(uuid, open_screen=True)

    # --- akcje -----------------------------------------------------------------

    @pyqtSlot(str)
    def _on_action(self, action: str) -> None:
        if self.details.info is not None:
            self.run_action(self.details.info.uuid, action)

    def run_action(self, uuid: str, action: str) -> None:
        """Akcja na maszynie `uuid`: z przycisków panelu albo z menu w zasobniku."""
        conn = self._connection
        info = self.machine_list.info(uuid)
        if conn is None or info is None:
            return
        if action in ("start", "delete", "clone", "export", "make_template") and self._clone_blocks(uuid, action):
            return
        if action == "clone":
            self._clone(conn, info)
            return
        if action == "export":
            self._export(conn, info)
            return
        if action in ("make_template", "unmake_template"):
            self._change_template(conn, info, action == "make_template")
            return
        if action == "open_screen":
            self._open_screen(conn, uuid)
            return
        if action == "open_rdp":
            self._open_rdp(conn, info)
            return
        if action == "screen_help":
            from kvimo.ui.console_tips import ConsoleTipsDialog
            ConsoleTipsDialog(self, info.name, info_only=True).exec()
            return
        if action == "delete":
            self._delete(conn, info)
            return
        if action == "start":
            self.start_machine(uuid, open_screen=False)
            return
        simple = {
            "pause": (machines.pause, _tr("Nie udało się wstrzymać maszyny")),
            "resume": (machines.resume, _tr("Nie udało się wznowić maszyny")),
            "shutdown": (machines.shutdown, _tr("Nie udało się wyłączyć maszyny")),
            "reboot": (machines.reboot, _tr("Nie udało się uruchomić maszyny ponownie")),
            "reset": (machines.reset, _tr("Nie udało się uruchomić maszyny ponownie")),
            "force_off": (machines.force_off, _tr("Nie udało się wyłączyć maszyny")),
        }
        if action not in simple:
            log.warning("Nieznana akcja %s", action)
            return
        if action in ("reset", "force_off") and not self._confirm_force(info, action):
            return
        fn, failure = simple[action]

        def done(_result: object) -> None:
            if action != "shutdown":
                return
            if self.details.info is not None and self.details.info.uuid == uuid:
                self.details.show_shutdown_banner()
            if not self.isVisible():
                # Z zasobnika nie widać panelu, a system w maszynie może prośbę zignorować.
                self.notify(_tr("Wysłano prośbę o wyłączenie maszyny „{name}”.").format(
                    name=info.name))

        # Nowy stan przyjdzie zdarzeniem libvirt, więc tutaj tylko błędy.
        self.run_task(lambda: fn(conn, uuid), done, lambda exc: show_error(self, exc, failure))

    def _confirm_force(self, info: MachineInfo, action: str) -> bool:
        """Wymuszenie działa jak wyjęcie wtyczki, więc nie może pójść z jednego kliknięcia."""
        if action == "reset":
            title = _tr("Wymusić ponowne uruchomienie „{name}”?")
            button = _tr("Wymuś ponowne uruchomienie")
        else:
            title = _tr("Wymusić wyłączenie „{name}”?")
            button = _tr("Wymuś wyłączenie")
        body = _tr("Zadziała od razu, jak odłączenie prądu. Niezapisane dane w maszynie "
                   "przepadną.")
        shown = self.details.info
        if shown is not None and shown.uuid == info.uuid and self.details.host_cards:
            # DLACZEGO: RX 570 po takim wyłączeniu zawiesiła cały komputer (31.12.2026).
            body += "\n\n" + _tr(
                "Ta maszyna używa karty graficznej z komputera ({card}). Niektóre karty, np. "
                "starsze Radeony, mogą się przy tym zawiesić i zablokować cały komputer. "
                "Najpierw zapisz swoje prace, a jeśli się da, wyłącz system w maszynie "
                "normalnie.").format(card=", ".join(self.details.host_cards))
        dialog = ConfirmDialog(self, title.format(name=info.name), body, button, danger=True)
        return dialog.exec() == dialog.DialogCode.Accepted

    # --- menu pod prawym przyciskiem na liście ------------------------------------

    def _show_machine_menu(self, uuid: str, pos: QPoint) -> None:
        """Menu maszyny z listy. Najpierw ją wybiera, żeby było widać, czego dotyczy."""
        self.machine_list.select(uuid)
        info = self.machine_list.info(uuid)
        if self._connection is None or info is None:
            return
        if self._machine_menu is not None:
            self._machine_menu.deleteLater()
        self._machine_menu = self._build_machine_menu(info)
        self._machine_menu.popup(pos)

    def _build_machine_menu(self, info: MachineInfo) -> QMenu:
        """Te same akcje co przyciski nad maszyną i menu „Więcej”, w tej samej kolejności."""
        screen = (_tr("Otwórz ekran"), "monitor", "open_screen")
        reset = (_tr("Wymuś ponowne uruchomienie"), "refresh", "reset")
        force = (_tr("Wymuś wyłączenie"), "stop", "force_off")
        delete = (_tr("Usuń…"), "trash", "delete")
        groups = {
            MachineState.RUNNING: [
                [screen, (_tr("Wstrzymaj"), "pause", "pause"), (_tr("Restart"), "refresh", "reboot"),
                 (_tr("Wyłącz"), "power", "shutdown")], [reset, force]],
            MachineState.PAUSED: [[(_tr("Wznów"), "play", "resume"), screen], [reset, force]],
            MachineState.SHUTOFF: [
                [(_tr("Uruchom"), "play", "start")],
                [(_tr("Klonuj…"), "copy", "clone"),
                 (_tr("Eksportuj do plików…"), "folder", "export"),
                 (_tr("Zmień w szablon…"), "copy", "make_template")], [delete]],
            MachineState.OTHER: [[force]],
        }[info.state]
        if info.state is MachineState.RUNNING and info.is_windows:
            groups[0].insert(1, (_tr("Otwórz przez RDP"), "monitor", "open_rdp"))
        if info.template and info.state is MachineState.SHUTOFF:
            groups = [[(_tr("Utwórz maszynę…"), "plus", "clone")],
                      [(_tr("Eksportuj do plików…"), "folder", "export"),
                       (_tr("Zmień z powrotem w zwykłą maszynę"), "restore", "unmake_template")],
                      [delete]]
        menu = QMenu(self)
        for i, group in enumerate(groups):
            if i:
                menu.addSeparator()
            for text, shape, action in group:
                menu.addAction(icon(shape), text,
                               lambda u=info.uuid, a=action: self.run_action(u, a))
            if i == 0:
                menu.addAction(icon("settings"), _tr("Ustawienia…"),
                               lambda: self.details.open_settings(PAGE_GENERAL))
        return menu

    def start_machine(self, uuid: str, open_screen: bool) -> None:
        """Uruchamia maszynę; na życzenie otwiera ekran, a przed instalacją Windows
        pomaga nacisnąć klawisz "Press any key to boot from CD or DVD".

        DLACZEGO podpowiedź o ekranie przed startem, a nie po: komunikat instalatora
        Windows czeka tylko ok. 4 s, a okno z podpowiedzią zabierało ten czas.
        """
        conn = self._connection
        if conn is None:
            return
        if open_screen and not self._confirm_screen_tips(uuid):
            open_screen = False

        def work() -> MachineDetails:
            machines.start(conn, uuid)
            return machines.get_details(conn, uuid)

        def done(details: MachineDetails) -> None:
            self._details_cache[uuid] = details
            if machines.installer_pending(details):
                self._run_installer_helper(uuid)
            if open_screen:
                self._launch_viewer(conn, uuid)

        def error(exc: Exception) -> None:
            if isinstance(exc, MachineError) and exc.problem is MachineProblem.KVM_UNAVAILABLE:
                self._explain_kvm(conn, exc, lambda: self.start_machine(uuid, open_screen))
                return
            show_error(self, exc, _tr("Nie udało się uruchomić maszyny"))
            # Najczęstsza przyczyna: wyłączona sieć "default". Pasek to pokaże.
            self.check_network()

        self.run_task(work, done, error)

    def _run_installer_helper(self, uuid: str) -> None:
        from kvimo.ui.boot_helper import InstallerKeyHelper

        if uuid in self._installer_helpers:
            return
        helper = InstallerKeyHelper(self, uuid)
        self._installer_helpers[uuid] = helper
        self.details.show_info(uuid, _tr(
            "Instalator Windows prosi o naciśnięcie klawisza, żeby uruchomić się z płyty. "
            "Kvimo zrobi to za Ciebie, poczekaj kilka sekund."))

        def finished(ok: bool) -> None:
            self._installer_helpers.pop(uuid, None)
            helper.deleteLater()
            if ok:
                self.details.show_info(uuid, _tr("Instalator Windows uruchamia się z płyty."),
                                       hide_after_ms=15000)
            else:
                self.details.show_info(uuid, _tr(
                    "Instalator nie uruchomił się z płyty. Wymuś wyłączenie maszyny i uruchom ją "
                    "ponownie. Jeśli to nie pomoże, otwórz ekran i naciśnij dowolny klawisz, gdy "
                    "zobaczysz „Press any key to boot from CD or DVD”."))

        helper.finished.connect(finished)
        helper.start()

    def _open_screen(self, conn: LibvirtConnection, uuid: str) -> None:
        if self._confirm_screen_tips(uuid):
            self._launch_viewer(conn, uuid)

    def _confirm_screen_tips(self, uuid: str) -> bool:
        """Podpowiedź przed otwarciem ekranu: jak mysz i klawiatura przechodzą do
        maszyny i jak z niej wrócić (Ctrl+Alt). Można ją wyłączyć polem w oknie.
        False: użytkownik zrezygnował z otwarcia ekranu."""
        if not self.settings.show_console_tips:
            return True
        from kvimo.ui.console_tips import ConsoleTipsDialog
        info = self.machine_list.info(uuid)
        dialog = ConsoleTipsDialog(self, info.name if info else "")
        accepted = dialog.exec() == dialog.DialogCode.Accepted
        if dialog.dont_show_again():
            self.settings.show_console_tips = False
            try:
                settings.save(self.settings)
            except OSError:
                log.warning("Nie udało się zapisać ustawień", exc_info=True)
        return accepted

    def _launch_viewer(self, conn: LibvirtConnection, uuid: str) -> None:
        try:
            # Samo uruchomienie procesu, bez czekania: bezpieczne w wątku okna.
            console.open_viewer(conn.info.uri, uuid, spice_gl=self._uses_spice_gl(uuid))
        except console.ViewerMissing:
            ErrorDialog(self, _tr("Brakuje programu do wyświetlania ekranu"),
                        _tr("Zainstaluj pakiet virt-viewer:\nsudo apt install virt-viewer")).exec()
        except OSError as exc:
            ErrorDialog(self, _tr("Nie udało się otworzyć ekranu maszyny"),
                        _tr("Szczegóły techniczne są pod przyciskiem poniżej."), repr(exc)).exec()

    # --- pulpit Windows przez RDP ---------------------------------------------------

    def _open_rdp(self, conn: LibvirtConnection, info: MachineInfo) -> None:
        """Sprawdza w tle, czy Windows przyjmuje RDP, i otwiera klienta albo instrukcję."""
        failure = _tr("Nie udało się otworzyć pulpitu przez RDP")

        def done(result: rdp.RdpCheck) -> None:
            if result.address:
                self._launch_rdp(info.uuid, result.address, failure)
            elif self._explain_rdp(info.name, result):
                self._open_rdp(conn, info)

        self.run_task(lambda: rdp.check(conn, info.uuid), done,
                      lambda exc: show_error(self, exc, failure))

    def _launch_rdp(self, uuid: str, address: str, failure: str) -> None:
        chosen = self.settings.rdp_client
        installed = rdp.installed_clients()
        try:
            # FreeRDP nie ma okna logowania: konto i postęp pokazuje małe okno Kvimo.
            if rdp.FREERDP in installed and (chosen == rdp.FREERDP or installed == [rdp.FREERDP]):
                console.start_detached([*shortcuts.launcher(), "--uri", self._uri,
                                        "--open-desktop", uuid])
                return
            rdp.open_client(address, chosen)
        except rdp.ClientMissing:
            ErrorDialog(self, _tr("Brakuje programu do RDP"),
                        _tr("Zainstaluj KRDC:\nsudo apt install krdc\n\n"
                            "albo Remminę:\nsudo apt install remmina remmina-plugin-rdp\n\n"
                            "albo FreeRDP:\nsudo apt install freerdp3-x11")).exec()
        except OSError as exc:
            ErrorDialog(self, failure, _tr("Szczegóły techniczne są pod przyciskiem poniżej."),
                        repr(exc)).exec()

    def _explain_rdp(self, name: str, result: rdp.RdpCheck) -> bool:
        """Co zrobić, gdy RDP nie odpowiada. True: użytkownik chce spróbować jeszcze raz."""
        if result.direct_only:
            why = _tr("Maszyna jest podłączona do sieci jak zwykła karta. Przy takim podłączeniu "
                      "ten komputer nie może się z nią połączyć. Dodaj jej w ustawieniach drugą "
                      "kartę sieciową z siecią NAT.")
        elif not result.known:
            why = _tr("Kvimo nie zna adresu IP tej maszyny. Poczekaj, aż Windows się uruchomi, "
                      "i sprawdź, czy maszyna ma sieć.")
        else:
            why = _tr("Windows nie odpowiada pod adresem: {addresses}.").format(
                addresses=", ".join(result.known))
        steps = _tr(
            "RDP daje płynniejszy obraz niż okno ekranu. Żeby działało:\n"
            "1. Potrzebujesz Windows Pro. Wersja Home nie przyjmuje połączeń.\n"
            "2. W Windows otwórz Ustawienia → System → Pulpit zdalny i włącz go.\n"
            "3. Potrzebujesz konta Windows z hasłem. Sam PIN nie wystarczy.\n"
            "4. Wyloguj się z Windows w oknie ekranu. Windows wpuszcza jedną osobę naraz.")
        dialog = InfoDialog(self, _tr("„{name}” nie przyjmuje połączeń RDP").format(name=name),
                            f"{why}\n\n{steps}", confirm=_tr("Spróbuj ponownie"))
        return dialog.exec() == dialog.DialogCode.Accepted

    # --- procesor i pamięć (okno ustawień, strona System) --------------------------

    def _load_host_resources(self) -> None:
        conn = self._connection
        if conn is None:
            return
        from kvimo.core import builder
        self.run_task(lambda: builder.host_resources(conn), self.details.set_host_resources,
                      lambda exc: log.warning("Dane komputera: %r", exc))

    def _set_resources(self, vcpus: int, memory_mib: int) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        self.run_task(lambda: machines.set_resources(conn, uuid, vcpus, memory_mib),
                      lambda _r: self._load_details(uuid),
                      lambda exc: (show_error(self, exc, _tr("Nie udało się zmienić zasobów")),
                                   self._load_details(uuid)))

    def _rename_machine(self, name: str) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        self._reselect_uuid = uuid

        def done(_r: object) -> None:
            if self.machine_list.info(uuid) is not None:
                self.machine_list.select(uuid)
            self._load_details(uuid)

        def failed(exc: Exception) -> None:
            self._reselect_uuid = ""
            show_error(self, exc, _tr("Nie udało się zmienić nazwy"))
            self._load_details(uuid)

        self.run_task(lambda: machines.rename(conn, uuid, name), done, failed)

    def _set_autostart(self, enabled: bool) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        self.run_task(lambda: machines.set_autostart(conn, uuid, enabled),
                      lambda _r: self._load_details(uuid),
                      lambda exc: (show_error(self, exc, _tr("Nie udało się zmienić ustawienia")),
                                   self._load_details(uuid)))

    def _set_tpm(self, enabled: bool) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        if not enabled:
            dialog = ConfirmDialog(
                self, _tr("Usunąć moduł TPM z „{name}”?").format(name=info.name),
                _tr("System w maszynie straci dostęp do zapisanych w nim kluczy. Jeśli dysk "
                    "odblokowuje się przez TPM, przygotuj zwykłe hasło. Po ponownym dodaniu "
                    "modułu klucze wracają."),
                _tr("Usuń moduł TPM"), danger=True)
            if dialog.exec() != dialog.DialogCode.Accepted:
                self._load_details(uuid)   # pole wyboru wraca do prawdziwego stanu
                return
        self.run_task(lambda: machines.set_tpm(conn, uuid, enabled),
                      lambda _r: self._load_details(uuid),
                      lambda exc: (show_error(self, exc, _tr("Nie udało się zmienić modułu TPM")),
                                   self._load_details(uuid)))

    def _refresh_info(self, uuid: str) -> None:
        """Lista i szczegóły po zmianie samego opisu maszyny: libvirt nie wysyła wtedy zdarzenia."""
        conn = self._connection
        if conn is None:
            return
        self.run_task(lambda: machines.get_machine(conn, uuid), self.machine_list.upsert,
                      lambda exc: log.debug("Odświeżenie maszyny %s: %r", uuid, exc))
        self._load_details(uuid)

    def _set_os(self, os_id: str) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        self._os_asked.add(uuid)   # wybór użytkownika jest ważniejszy niż odpowiedź maszyny
        self.run_task(lambda: systems.set_os(conn, uuid, os_id),
                      lambda _r: self._refresh_info(uuid),
                      lambda exc: (show_error(self, exc, _tr("Nie udało się zmienić ustawienia")),
                                   self._load_details(uuid)))

    def _learn_os(self, details: MachineDetails) -> None:
        """Raz pyta agenta w maszynie o system, gdy przy maszynie jest zapisane mało albo nic."""
        conn, uuid = self._connection, details.info.uuid
        if (conn is None or uuid in self._os_asked or not systems.is_vague(details.os_id)
                or details.channels.get(guest.AGENT_CHANNEL) != "connected"):
            return
        self._os_asked.add(uuid)
        self.run_task(lambda: systems.learn_os(conn, uuid),
                      lambda os_id: self._refresh_info(uuid) if os_id else None,
                      lambda exc: log.debug("System maszyny %s: %r", uuid, exc))

    def _set_note(self, text: str) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        self.run_task(lambda: machines.set_note(conn, uuid, text),
                      lambda _r: self._load_details(uuid),
                      lambda exc: (show_error(self, exc, _tr("Nie udało się zapisać notatki")),
                                   self._load_details(uuid)))

    def _delete(self, conn: LibvirtConnection, info: MachineInfo) -> None:
        details = self._details_cache.get(info.uuid)
        disks = [d for d in details.disks if d.device == "disk" and d.path] if details else []
        total = sum(d.capacity_bytes or 0 for d in disks)
        if disks:
            checkbox = (_tr("Usuń też dysk maszyny ({size})").format(size=size_text(total))
                        if total else _tr("Usuń też dysk maszyny"))
            note = "\n".join(d.path for d in disks)
        else:
            checkbox, note = "", ""
        dialog = ConfirmDialog(
            self,
            _tr("Usunąć maszynę „{name}”?").format(name=info.name),
            _tr("Maszyna zniknie z listy razem ze snapshotami. Pliki dysków zostaną "
                    "(znajdziesz je w oknie „Dyski” w górnym pasku), chyba że zaznaczysz pole "
                    "poniżej. Tego nie da się cofnąć."),
            _tr("Usuń maszynę"),
            danger=True, checkbox=checkbox, checkbox_note=note,
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        remove_disks = dialog.checked()
        paths = [d.path for d in disks]

        def work() -> list[str]:
            machines.delete(conn, info.uuid)
            left: list[str] = []
            if remove_disks:
                for path in paths:
                    try:
                        storage.delete_disk(conn, path)
                    except storage.DiskNotManaged:
                        left.append(path)
            return left

        def done(left: list[str]) -> None:
            self._forget_apps(info.uuid)
            if left:
                ErrorDialog(
                    self, _tr("Maszyna usunięta, ale nie wszystkie dyski"),
                    _tr("Tych plików program nie może usunąć, bo nie leżą w magazynie "
                            "dysków. Usuń je ręcznie, jeśli nie są potrzebne:\n{paths}"
                            ).format(paths="\n".join(left))).exec()

        self.run_task(work, done,
                      lambda exc: show_error(self, exc, _tr("Nie udało się usunąć maszyny")))
