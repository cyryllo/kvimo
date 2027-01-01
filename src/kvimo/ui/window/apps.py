"""Zakładka "Programy" (programy z Windows w Linuksie) i logowanie dla FreeRDP.

Część okna głównego (MainWindow dziedziczy tę klasę).
"""

from __future__ import annotations

import logging
from pathlib import Path

from PyQt6.QtCore import QCoreApplication, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QFileDialog

from kvimo.core import console, openapp, rdp, settings, shortcuts, wallet, winapps
from kvimo.core.machines import MachineState
from kvimo.core.openapp import AppsView
from kvimo.core.wallet import WalletUnavailable
from kvimo.core.winapps import WindowsApp
from kvimo.ui.apps_page import LoginDialog
from kvimo.ui.apps_text import show_app_error
from kvimo.ui.dialogs import ConfirmDialog, ErrorDialog

log = logging.getLogger(__name__)


def _tr(text: str) -> str:
    return QCoreApplication.translate("MainWindow", text)


class AppsMixin:
    """Lista programów, przygotowanie Windows i skróty."""

    def _connect_apps_page(self) -> None:
        page = self.details.apps_page
        self.details.apps_shown.connect(self._load_apps)
        page.refresh_requested.connect(self._load_apps)
        page.start_requested.connect(self._apps_start_machine)
        page.prepare_requested.connect(self._apps_prepare)
        page.own_account_requested.connect(self._apps_own_account)
        page.undo_requested.connect(self._apps_undo)
        page.open_requested.connect(self._apps_open)
        page.menu_requested.connect(self._apps_menu)
        page.folder_open_requested.connect(self._apps_folder_open)
        page.folder_pick_requested.connect(self._apps_folder_pick)
        page.folder_off_requested.connect(lambda: self._apps_folder_save(""))
        page.set_folder(settings.shared_folder(self.settings))

    # --- folder wymiany plików ------------------------------------------------------

    def _apps_folder_open(self) -> None:
        failure = _tr("Nie udało się otworzyć katalogu")
        try:
            path = settings.ensure_shared_folder(self.settings)
        except OSError as exc:
            show_app_error(self, exc, failure)
            return
        if not Path(path).is_dir():
            ErrorDialog(self, failure, _tr("Nie ma katalogu {path}. Wybierz inny.").format(path=path)).exec()
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _apps_folder_pick(self) -> None:
        start = settings.shared_folder(self.settings)
        path = QFileDialog.getExistingDirectory(
            self, _tr("Katalog wymiany plików z Windows"), start if Path(start).is_dir() else str(Path.home()))
        if not path:
            return
        if not settings.usable_folder(path):
            ErrorDialog(self, _tr("Nie można użyć tego katalogu"),
                        _tr("Nazwa katalogu nie może zawierać przecinka ani znaków specjalnych.")).exec()
            return
        self._apps_folder_save(path)

    def _apps_folder_save(self, path: str) -> None:
        self.settings.apps_folder = None if path == settings.default_apps_folder() else path
        try:
            settings.save(self.settings)
        except OSError as exc:
            show_app_error(self, exc, _tr("Nie udało się zapisać ustawień"))
        self.details.apps_page.set_folder(settings.shared_folder(self.settings))

    def _apps_start_machine(self) -> None:
        if self.details.info is not None:
            self.start_machine(self.details.info.uuid, open_screen=False)

    def _is_current(self, uuid: str) -> bool:
        return self.details.info is not None and self.details.info.uuid == uuid

    def _load_apps(self) -> None:
        conn, info, page = self._connection, self.details.info, self.details.apps_page
        if conn is None or info is None or not info.is_windows:
            return
        if info.state is not MachineState.RUNNING:
            page.set_off()
            return
        uuid = info.uuid
        page.set_busy(_tr("Sprawdzam programy w Windows…"))

        def done(view: AppsView) -> None:
            if self._is_current(uuid):
                page.set_view(view, lambda a: shortcuts.in_menu(shortcuts.app_id(uuid, a)))

        def failed(exc: Exception) -> None:
            if self._is_current(uuid):
                page.set_failed()
                show_app_error(self, exc, _tr("Nie udało się odczytać programów z Windows"))

        self.run_task(lambda: openapp.view(conn, uuid), done, failed)

    def _apps_change(self, work: object, busy: str, failure: str) -> None:
        """Zmiana w Windows w tle, potem odczyt strony od nowa (także po błędzie)."""
        self.details.apps_page.set_busy(busy)

        def failed(exc: Exception) -> None:
            show_app_error(self, exc, failure)
            self._load_apps()

        self.run_task(work, lambda _r: self._load_apps(), failed)

    def _apps_prepare(self) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        body = _tr("Kvimo zmieni w Windows:\n\n"
                   "• włączy Pulpit zdalny i wpuści go przez zaporę Windows,\n"
                   "• założy zwykłe konto „{account}” z losowym hasłem, bez praw administratora,\n"
                   "• doda mały skrypt, który na tym koncie otwiera wybrany program.\n\n"
                   "Hasło trafi do portfela Twojego systemu. Wszystko można tu cofnąć."
                   ).format(account=winapps.ACCOUNT)
        dialog = ConfirmDialog(self, _tr("Przygotować „{name}”?").format(name=info.name), body,
                               _tr("Przygotuj Windows"))
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        uuid, name = info.uuid, info.name
        self._apps_change(lambda: openapp.prepare_kvimo_account(conn, uuid, name),
                          _tr("Przygotowuję Windows…"), _tr("Nie udało się przygotować Windows"))

    def _apps_own_account(self) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        dialog = LoginDialog(self, _tr(
            "Podaj konto lokalne z hasłem. Kvimo włączy w Windows Pulpit zdalny (jeśli jest wyłączony) "
            "i doda do tego konta mały skrypt, który otwiera program wybrany w Linuksie. Gdy zalogujesz "
            "się sam, zobaczysz zwykły pulpit, jak dotąd.\n\n"
            "Hasła w Windows Kvimo nie zmienia, zapisuje je tylko w portfelu Twojego systemu. "
            "Wszystko można tu cofnąć."), confirm=_tr("Zapisz i przygotuj"))
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        uuid, name, login = info.uuid, info.name, dialog.login()
        self._apps_change(lambda: openapp.prepare_own_account(conn, uuid, name, login),
                          _tr("Przygotowuję Windows…"), _tr("Nie udało się przygotować Windows"))

    def _apps_undo(self) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        dialog = ConfirmDialog(self, _tr("Cofnąć przygotowanie Windows?"), _tr(
            "Kvimo przywróci w Windows ustawienia sprzed przygotowania i usunie zapisane hasło "
            "oraz skróty do programów tej maszyny. Konto założone przez Kvimo zostanie wyłączone, "
            "ale nie usunięte, bo mogą na nim być Twoje pliki."), _tr("Cofnij przygotowanie"))
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        uuid = info.uuid

        def work() -> None:
            openapp.undo(conn, uuid)
            shortcuts.remove_machine(uuid)

        self._apps_change(work, _tr("Cofam zmiany w Windows…"),
                          _tr("Nie udało się cofnąć przygotowania"))

    def _apps_open(self, app: WindowsApp) -> None:
        info = self.details.info
        if info is None:
            return
        failure = _tr("Nie udało się otworzyć „{name}”").format(name=app.name)
        if rdp.FREERDP not in rdp.installed_clients():
            show_app_error(self, rdp.ClientMissing(), failure)
            return
        try:
            saved = shortcuts.remember(info.uuid, app)
            console.start_detached([*shortcuts.launcher(), "--uri", self._uri,
                                    "--open-app", saved.id])
        except OSError as exc:
            show_app_error(self, exc, failure)

    def _apps_menu(self, app: WindowsApp, add: bool) -> None:
        info = self.details.info
        if info is None:
            return
        try:
            if add:
                shortcuts.add_to_menu(shortcuts.remember(info.uuid, app), info.name)
            else:
                shortcuts.remove_from_menu(shortcuts.app_id(info.uuid, app))
        except OSError as exc:
            show_app_error(self, exc, _tr("Nie udało się zmienić menu"))
            return
        self.details.apps_page.set_in_menu(app, add)

    def _forget_apps(self, uuid: str) -> None:
        """Po usunięciu maszyny: skróty i hasło nie są już potrzebne."""
        def work() -> None:
            if shortcuts.remove_machine(uuid) or wallet.available():
                try:
                    wallet.forget(uuid)
                except WalletUnavailable as exc:
                    log.info("Portfel niedostępny przy usuwaniu maszyny: %s", exc)

        self.run_task(work, None, lambda exc: log.warning("Usuwanie skrótów: %r", exc))
