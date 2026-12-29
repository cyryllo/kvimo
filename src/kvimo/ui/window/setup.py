"""Pierwsze uruchomienie: grupa libvirt i usługa libvirt (etap 5).

Część okna głównego (MainWindow dziedziczy tę klasę). Pokazuje na stronie
połączenia, czego brakuje, i proponuje naprawę: zawsze z podglądem poleceń,
zgodą użytkownika i zmianą przez polkit (pkexec). Sama logika systemowa jest
w core/hostsetup.py. Teksty przez _tr() z kontekstem "MainWindow".
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QWidget

from kvimo.core import hardware, hostsetup, passthrough
from kvimo.core.connection import ConnectionProblem, LibvirtConnection
from kvimo.core.hostsetup import GroupState
from kvimo.core.machines import MachineError
from kvimo.hw.probe import KvmState
from kvimo.hw.report import PCI_CLASS_3D
from kvimo.ui import icons
from kvimo.ui.dialogs import ConfirmDialog, ErrorDialog, InfoDialog, show_error

log = logging.getLogger(__name__)


def _tr(text: str) -> str:
    return QCoreApplication.translate("MainWindow", text)


class SetupMixin:
    """Strona połączenia: sprawdzenie grupy przed łączeniem i przyciski naprawy."""

    _fix_action = ""          # "group", "relaunch", "service" albo pusty (bez przycisku)
    _retry_force = False      # "Połącz mimo to": łączenie bez sprawdzania grupy

    # --- sprawdzenie przed połączeniem -------------------------------------------

    def _group_blocks_connection(self) -> bool:
        """Przy koncie spoza grupy libvirt pokazuje wyjaśnienie zamiast łączyć.

        DLACZEGO NEEDS_RELOGIN nie blokuje: konto jest już w /etc/group, a na Debianie
        libvirt wpuszcza przez polkit, który patrzy na /etc/group, nie na grupy sesji.
        Połączenie zwykle więc działa bez wylogowania (także gdy KDE uruchamia programy
        ze starymi grupami). Gdy nie działa, show_failed dostaje PERMISSION_DENIED
        i dopiero wtedy proponuje ponowne uruchomienie.
        """
        if not hostsetup.needs_group_check(self._uri):
            return False
        state = hostsetup.group_state()
        if state is not GroupState.NOT_MEMBER:
            if state is GroupState.NEEDS_RELOGIN:
                log.info("Konto %s jest w grupie libvirt, sesja jeszcze nie: próba połączenia",
                         hostsetup.current_user())
            return False
        log.info("Konto %s a grupa libvirt: %s", hostsetup.current_user(), state.name)
        self._show_group_page(state)
        return True

    def _show_group_page(self, state: GroupState) -> None:
        user = hostsetup.current_user()
        if state is GroupState.NEEDS_RELOGIN:
            self._set_state(
                "error", status=_tr("Brak połączenia"),
                title=_tr("Konto jest już w grupie libvirt"),
                body=_tr("Ta sesja została uruchomiona przed dodaniem konta do grupy, "
                         "więc jeszcze jej nie widzi."),
                hint=_tr("Kliknij „Uruchom Kvimo ponownie” albo wyloguj się i zaloguj ponownie."))
            self._retry_button.hide()
            self._offer_fix("relaunch")
            return
        self._set_state(
            "error", status=_tr("Brak połączenia"),
            title=_tr("Kvimo potrzebuje dostępu do maszyn"),
            body=_tr("Konto „{user}” nie należy do grupy libvirt. Bez niej każde "
                     "uruchomienie Kvimo pytałoby o hasło administratora.").format(user=user),
            hint=(_tr("Kvimo może dodać konto do grupy (system raz zapyta o hasło). "
                      "Możesz też zrobić to sam:") if hostsetup.pkexec_available()
                  else _tr("Dodaj konto do grupy w terminalu, a potem wyloguj się i zaloguj "
                           "ponownie:")) + f"\nsudo usermod -aG libvirt {user}")
        # "Połącz mimo to": libvirt zapyta wtedy o hasło administratora (polkit).
        self._retry_button.setText(_tr("Połącz mimo to"))
        self._retry_force = True
        if hostsetup.pkexec_available():
            self._offer_fix("group")

    def _on_retry(self) -> None:
        force = self._retry_force
        self._retry_force = False
        self._retry_button.setText(_tr("Spróbuj ponownie"))
        self.connect_libvirt(force=force)

    # --- przyciski naprawy ---------------------------------------------------------

    def _offer_fix(self, action: str) -> None:
        self._fix_action = action
        text = {
            "group": _tr("Dodaj mnie do grupy libvirt…"),
            "relaunch": _tr("Uruchom Kvimo ponownie"),
            "service": _tr("Uruchom usługę libvirt…"),
        }.get(action, "")
        self._fix_button.setText(text)
        self._fix_button.setVisible(bool(text))
        if text:
            # Przycisk naprawy jest główny; "Spróbuj ponownie" staje się drugorzędny.
            self._retry_button.setProperty("primary", False)
        else:
            self._retry_button.setProperty("primary", True)
            self._retry_force = False
            self._retry_button.setText(_tr("Spróbuj ponownie"))
        # Ikona na niebieskim (główny) albo białym (drugorzędny) przycisku.
        self._retry_button.setIcon(icons.icon("refresh", on_accent=not text))
        self._retry_button.style().unpolish(self._retry_button)
        self._retry_button.style().polish(self._retry_button)

    def _offer_fix_for(self, problem: ConnectionProblem) -> None:
        """Po nieudanym połączeniu: naprawa, jeśli Kvimo umie ją zaproponować."""
        if not hostsetup.pkexec_available():
            return
        if problem is ConnectionProblem.PERMISSION_DENIED and hostsetup.needs_group_check(self._uri):
            state = hostsetup.group_state()
            if state in (GroupState.NOT_MEMBER, GroupState.NEEDS_RELOGIN):
                self._show_group_page(state)
        elif (problem is ConnectionProblem.SERVICE_UNAVAILABLE
              and hostsetup.group_state() is not GroupState.NO_GROUP):
            # Grupa jest, więc libvirt jest zainstalowany: najpewniej usługa stoi.
            self._offer_fix("service")

    def _run_fix(self) -> None:
        action = self._fix_action
        if action == "relaunch":
            hostsetup.relaunch()
            self.quit_app()
        elif action == "group":
            self._fix_group()
        elif action == "service":
            self._fix_service()

    def _fix_group(self) -> None:
        user = hostsetup.current_user()
        change = hostsetup.add_to_group_change(user)
        dialog = ConfirmDialog(
            self, _tr("Dodać konto do grupy libvirt?"),
            _tr("Program doda konto „{user}” do grupy libvirt. System zapyta o hasło "
                "administratora.\n\nPrzed zmianą program zapisze kopię pliku /etc/group "
                "w ~/.config/kvimo/kopie/.\n\nPolecenie, które zostanie wykonane:\n{command}"
                "\n\nCofnięcie, gdyby było potrzebne:\n{undo}").format(
                user=user, command=change.preview(), undo=change.undo_preview()),
            _tr("Dodaj do grupy"))
        if dialog.exec() != dialog.DialogCode.Accepted:
            return

        def done(backup: object) -> None:
            self._set_state(
                "error", status=_tr("Brak połączenia"),
                title=_tr("Dodano konto do grupy libvirt"),
                body=_tr("Kopia pliku /etc/group: {path}").format(path=backup),
                hint=_tr("Kliknij „Uruchom Kvimo ponownie”. Inne programy zobaczą grupę "
                         "po ponownym zalogowaniu."))
            self._retry_button.hide()
            self._offer_fix("relaunch")

        self.run_task(lambda: hostsetup.apply_group_change(change), done,
                      lambda exc: self._setup_error(exc, _tr("Nie udało się dodać konta do grupy")))

    def _fix_service(self) -> None:
        change = hostsetup.start_service_change()
        dialog = ConfirmDialog(
            self, _tr("Uruchomić usługę libvirt?"),
            _tr("Usługa libvirt zarządza maszynami. Program uruchomi ją i ustawi, żeby "
                "startowała razem z komputerem. System zapyta o hasło administratora.\n\n"
                "Polecenie, które zostanie wykonane:\n{command}\n\nCofnięcie, gdyby było "
                "potrzebne:\n{undo}").format(command=change.preview(), undo=change.undo_preview()),
            _tr("Uruchom usługę"))
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        self.run_task(lambda: hostsetup.apply_service_change(change),
                      lambda _r: self.connect_libvirt(),
                      lambda exc: self._setup_error(exc, _tr("Nie udało się uruchomić usługi")))

    # --- maszyny bez dostępu do /dev/kvm ----------------------------------------------

    def _explain_kvm(self, conn: LibvirtConnection, exc: MachineError,
                     again: Callable[[], None]) -> None:
        """Start się nie udał przez KVM: sprawdza dlaczego i proponuje naprawę.

        DLACZEGO sprawdzamy: QEMU mówi to samo, gdy /dev/kvm nie ma i gdy ma złe prawa.
        """
        failure = _tr("Nie udało się uruchomić maszyny")

        def found(state: KvmState) -> None:
            if state is KvmState.DENIED:
                self._repair_kvm(self, again, exc.details)
            elif state is KvmState.MISSING:
                ErrorDialog(self, failure, _tr(
                    "Wirtualizacja (KVM) nie działa na tym komputerze: nie ma pliku /dev/kvm. "
                    "Włącz w ustawieniach BIOS/UEFI opcję SVM (AMD) albo VT-x (Intel) i uruchom "
                    "komputer ponownie."), exc.details).exec()
            else:
                ErrorDialog(self, failure, self._restart_libvirt_text(), exc.details).exec()

        self.run_task(lambda: hardware.kvm_state(conn), found,
                      lambda _exc: show_error(self, exc, failure))

    @staticmethod
    def _restart_libvirt_text() -> str:
        return _tr(
            "Prawa do /dev/kvm są teraz w porządku, ale maszyny nadal mogą go nie widzieć. "
            "Pomaga ponowne uruchomienie komputera albo samej usługi libvirt (działające maszyny "
            "działają dalej, Kvimo na chwilę straci połączenie):\nsudo systemctl restart "
            "libvirtd")

    def _repair_kvm(self, parent: QWidget, then: Callable[[], None], details: str = "") -> None:
        """Pokazuje polecenie przywracające prawa do /dev/kvm i wykonuje je po zgodzie."""
        conn = self._connection
        if conn is None:
            return
        title = _tr("Maszyny nie mają dostępu do KVM")
        change = hostsetup.repair_kvm_change()
        reason = _tr("Plik /dev/kvm ma złą grupę albo prawa. Mógł je zmienić inny program, na "
                     "przykład kontener z dostępem do urządzeń komputera.")
        if not hostsetup.pkexec_available():
            command = "sudo " + " ".join(change.command[1:])
            ErrorDialog(parent, title, reason + "\n\n" + _tr(
                "Wpisz w terminalu i spróbuj ponownie:") + f"\n{command}", details).exec()
            return
        dialog = ConfirmDialog(parent, title, reason + "\n\n" + _tr(
            "Kvimo może poprosić system o przywrócenie właściwych praw. System zapyta o hasło "
            "administratora. Żaden plik z ustawieniami się nie zmieni, więc nie ma czego "
            "cofać.\n\nPolecenie, które zostanie wykonane:\n{command}").format(
                command=change.preview()), _tr("Przywróć prawa"))
        if dialog.exec() != dialog.DialogCode.Accepted:
            return

        def work() -> KvmState:
            hostsetup.apply_kvm_repair(change)
            return hardware.kvm_state(conn)

        def done(state: KvmState) -> None:
            if state is KvmState.OK:
                then()
                return
            ErrorDialog(self, _tr("Maszyny nadal nie mają dostępu do KVM"), _tr(
                "System nie przywrócił praw do /dev/kvm. Uruchom komputer ponownie, a jeśli to "
                "nie pomoże, sprawdź reguły udev."), details).exec()

        self.run_task(work, done, lambda exc: self._setup_error(
            exc, _tr("Nie udało się przywrócić praw do /dev/kvm")))

    # --- etap 4B: przygotowanie karty dla maszyn (pomocnik przez polkit) ----------------

    def _prepare_card(self, parent: QWidget, card: object, then: Callable[[], None]) -> None:
        """Pyta o zgodę z pełnym podglądem zmian, potem przygotowuje kartę przez pkexec."""
        if card is None:
            return
        name = card.gpu.address
        title = _tr("Przygotowanie karty dla maszyn")
        body = _tr(
            "Komputer przestanie używać karty {gpu}, żeby mogła trafić do maszyny. Programy, które "
            "z niej korzystają (gry, CUDA, Ollama), przejdą na drugą kartę albo na procesor.\n\n"
            "Karta będzie cały czas włączona, więc laptop zużyje więcej prądu z baterii.\n\n"
            "Kvimo zmieni dwa pliki w /etc (najpierw kopia zapasowa w /var/lib/kvimo/kopie) "
            "i przebuduje obraz startowy systemu. Potem trzeba uruchomić komputer ponownie. "
            "Wszystko da się cofnąć przyciskiem „Cofnij przygotowanie karty…”.").format(gpu=name)
        if card.functions and card.functions[0].pci_class >> 8 == PCI_CLASS_3D:
            body += "\n\n" + _tr("Ta karta nie ma wyjścia na monitor: obraz maszyny zostanie "
                                  "w oknie Kvimo, a karta będzie liczyć w tle.")
        if not passthrough.helper_available():
            InfoDialog(parent, title, body + "\n\n" + _tr(
                "Pomocnik Kvimo nie jest zainstalowany (Kvimo uruchomione z kodu?). Możesz "
                "wpisać te polecenia w terminalu sam, a potem uruchomić komputer ponownie."),
                passthrough.manual_commands(card), _tr("Pokaż polecenia")).exec()
            return
        dialog = InfoDialog(parent, title, body, passthrough.prepare_preview(card),
                            _tr("Pokaż zmiany w systemie"), confirm=_tr("Przygotuj kartę"))
        if dialog.exec() != dialog.DialogCode.Accepted:
            return

        def done(folder: str) -> None:
            then()
            InfoDialog(self, _tr("Uruchom komputer ponownie"), _tr(
                "Karta jest przygotowana. Po ponownym uruchomieniu komputera będzie można ją "
                "oddać maszynie w jej ustawieniach (Karta graficzna).\n\nKopia zapasowa: "
                "{folder}").format(folder=folder or "/var/lib/kvimo/kopie")).exec()

        self.run_task(lambda: passthrough.prepare(card), done, lambda exc: self._setup_error(
            exc, _tr("Nie udało się przygotować karty")))

    def _undo_card(self, parent: QWidget, then: Callable[[], None]) -> None:
        """Cofa przygotowanie karty (usuwa plik Kvimo i linię w initramfs) po zgodzie."""
        title = _tr("Cofnięcie przygotowania karty")
        if not passthrough.helper_available():
            ErrorDialog(parent, title, _tr(
                "Pomocnik Kvimo nie jest zainstalowany. Usuń plik /etc/modprobe.d/kvimo-vfio.conf "
                "i linię „vfio_pci  # Kvimo” z /etc/initramfs-tools/modules, potem wpisz "
                "sudo update-initramfs -u i uruchom komputer ponownie.")).exec()
            return
        dialog = ConfirmDialog(parent, title, _tr(
            "Komputer znowu będzie używać karty po ponownym uruchomieniu. Maszyny, którym ją "
            "oddano, nie wystartują, dopóki nie zabierzesz im karty w ustawieniach.\n\n"
            "Polecenie, które zostanie wykonane:\n{command}").format(
                command=passthrough.undo_change().preview()), _tr("Cofnij przygotowanie"))
        if dialog.exec() != dialog.DialogCode.Accepted:
            return

        def done(_folder: str) -> None:
            then()
            InfoDialog(self, _tr("Uruchom komputer ponownie"), _tr(
                "Przygotowanie cofnięte. Po ponownym uruchomieniu komputera karta wróci do "
                "swojego sterownika.")).exec()

        self.run_task(passthrough.undo_prepare, done, lambda exc: self._setup_error(
            exc, _tr("Nie udało się cofnąć przygotowania karty")))

    def _setup_error(self, exc: Exception, title: str) -> None:
        if isinstance(exc, hostsetup.SetupError) and exc.cancelled:
            log.info("Zmiana w systemie anulowana: %s", exc.details)
            return   # użytkownik zamknął okno hasła: nic nie zmieniono, bez komunikatu
        details = exc.details if isinstance(exc, hostsetup.SetupError) else repr(exc)
        log.warning("%s: %s", title, details)
        ErrorDialog(self, title, _tr("Szczegóły techniczne są pod przyciskiem poniżej."),
                    details).exec()
