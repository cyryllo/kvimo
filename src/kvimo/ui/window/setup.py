"""Pierwsze uruchomienie: grupa libvirt i usługa libvirt (etap 5).

Część okna głównego (MainWindow dziedziczy tę klasę). Pokazuje na stronie
połączenia, czego brakuje, i proponuje naprawę: zawsze z podglądem poleceń,
zgodą użytkownika i zmianą przez polkit (pkexec). Sama logika systemowa jest
w core/hostsetup.py. Teksty przez _tr() z kontekstem "MainWindow".
"""

from __future__ import annotations

import logging

from PyQt6.QtCore import QCoreApplication

from kvimo.core import hostsetup
from kvimo.core.connection import ConnectionProblem
from kvimo.core.hostsetup import GroupState
from kvimo.ui import icons
from kvimo.ui.dialogs import ConfirmDialog, ErrorDialog

log = logging.getLogger(__name__)


def _tr(text: str) -> str:
    return QCoreApplication.translate("MainWindow", text)


class SetupMixin:
    """Strona połączenia: sprawdzenie grupy przed łączeniem i przyciski naprawy."""

    _fix_action = ""          # "group", "relaunch", "service" albo pusty (bez przycisku)
    _retry_force = False      # "Połącz mimo to": łączenie bez sprawdzania grupy

    # --- sprawdzenie przed połączeniem -------------------------------------------

    def _group_blocks_connection(self) -> bool:
        """Przy koncie spoza grupy libvirt pokazuje wyjaśnienie zamiast łączyć."""
        if not hostsetup.needs_group_check(self._uri):
            return False
        state = hostsetup.group_state()
        if state not in (GroupState.NOT_MEMBER, GroupState.NEEDS_RELOGIN):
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

    def _setup_error(self, exc: Exception, title: str) -> None:
        if isinstance(exc, hostsetup.SetupError) and exc.cancelled:
            log.info("Zmiana w systemie anulowana: %s", exc.details)
            return   # użytkownik zamknął okno hasła: nic nie zmieniono, bez komunikatu
        details = exc.details if isinstance(exc, hostsetup.SetupError) else repr(exc)
        log.warning("%s: %s", title, details)
        ErrorDialog(self, title, _tr("Szczegóły techniczne są pod przyciskiem poniżej."),
                    details).exec()
