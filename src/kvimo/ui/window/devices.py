"""Urządzenia i dodatki maszyny: USB, terminal, napędy CD/DVD, wspólne foldery,
kanały agentów (schowek).

Część okna głównego (MainWindow dziedziczy tę klasę). Metody korzystają z pól
okna (connection, details, machine_list, run_task...). Teksty przez _tr() z kontekstem
"MainWindow": tak jak przed wydzieleniem, więc tłumaczenia pasują bez zmian.
"""

from __future__ import annotations

import logging

import os

from PyQt6.QtCore import pyqtSlot, QCoreApplication

from kvimo.core import guest, isos, networks, settings, shares, terminal, usb
from kvimo.core.machines import MachineDetails, MachineState
from kvimo.ui.dialogs import ConfirmDialog, ErrorDialog, show_error

log = logging.getLogger(__name__)


def _tr(text: str) -> str:
    return QCoreApplication.translate("MainWindow", text)


class DevicesMixin:
    """USB, terminal, napędy CD/DVD, wspólne foldery i kanały agentów."""

    # --- USB -------------------------------------------------------------------

    def _apply_usb_rules(self) -> None:
        """Podpina urządzenia według reguł, potem odświeża listę USB."""
        conn = self._connection
        if conn is None:
            return
        rules = list(self.settings.usb_rules)

        def work() -> list[usb.UsbDevice]:
            if rules:
                usb.apply_rules(conn, rules)
            return usb.list_host_devices(conn)

        self.run_task(work, self._on_usb_devices,
                      lambda exc: log.warning("Lista USB: %r", exc))

    def _on_usb_devices(self, devices: list[usb.UsbDevice]) -> None:
        self._usb_devices = devices
        self._show_usb()

    def _show_usb(self) -> None:
        info = self.details.info
        if info is None:
            return
        rules = {(r.vendor_id, r.product_id) for r in self.settings.usb_rules
                 if r.machine == info.uuid}
        names = {u: i.name for u in self.machine_list.uuids()
                 if (i := self.machine_list.info(u)) is not None}
        self.details.set_usb(self._usb_devices, rules, names)

    @pyqtSlot(object)
    def _on_device_event(self, _event: object) -> None:
        # Włożone urządzenie może mieć regułę; wyjęte znika z listy.
        self._apply_usb_rules()

    def _on_usb_toggled(self, dev: usb.UsbDevice, on: bool) -> None:
        conn = self._connection
        info = self.details.info
        if conn is None or info is None:
            return
        if on and dev.kind is usb.UsbKind.INPUT:
            dialog = ConfirmDialog(
                self, _tr("Podpiąć „{name}” do maszyny?").format(name=dev.label),
                _tr("To urządzenie wygląda na klawiaturę, mysz albo odbiornik bezprzewodowy. "
                        "Po podpięciu przestanie działać na tym komputerze, dopóki go nie "
                        "odepniesz w Kvimo albo nie wyłączysz maszyny."),
                _tr("Podepnij"))
            if dialog.exec() != dialog.DialogCode.Accepted:
                self._show_usb()   # przełącznik wraca do poprzedniego położenia
                return
        uuid = info.uuid
        fn = usb.attach if on else usb.detach
        failure = (_tr("Nie udało się podpiąć urządzenia") if on
                   else _tr("Nie udało się odpiąć urządzenia"))

        def error(exc: Exception) -> None:
            show_error(self, exc, failure)
            self._apply_usb_rules()

        self.run_task(lambda: fn(conn, uuid, dev), lambda _r: self._apply_usb_rules(), error)

    def _on_usb_rule_changed(self, dev: usb.UsbDevice, on: bool) -> None:
        info = self.details.info
        if info is None:
            return
        self.settings.set_rule(dev.vendor_id, dev.product_id, info.uuid if on else None)
        try:
            settings.save(self.settings)
        except OSError as exc:
            ErrorDialog(self, _tr("Nie udało się zapisać ustawień"),
                        _tr("Szczegóły techniczne są pod przyciskiem poniżej."), repr(exc)).exec()
        # Reguła działa od razu, jeśli maszyna działa i urządzenie jest wolne.
        self._apply_usb_rules()

    # --- terminal ------------------------------------------------------------------

    def _update_terminal(self, details: MachineDetails) -> None:
        """Stan zakładki Terminal; adresy do SSH odczytujemy w tle (DHCP, agent)."""
        conn = self._connection
        running = details.info.state in (MachineState.RUNNING, MachineState.PAUSED)
        tab = self.details.terminal_tab
        tab.set_machine(details.info.uuid, running, details.serial, details.is_windows,
                        [a for n in details.nics for a in getattr(n, "addresses", ())])
        if conn is None or not running:
            return
        uuid = details.info.uuid

        def done(nics: list) -> None:
            if self.details.info is not None and self.details.info.uuid == uuid:
                tab.set_machine(uuid, True, details.serial, details.is_windows,
                                [a for n in nics for a in n.addresses])

        self.run_task(lambda: networks.list_nics(conn, uuid), done,
                      lambda exc: log.debug("Adresy maszyny %s: %r", uuid, exc))

    def _add_serial(self) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid

        def done(_r: object) -> None:
            self._load_details(uuid)
            if info.state in (MachineState.RUNNING, MachineState.PAUSED):
                self._restart_info(True)

        self.run_task(lambda: terminal.add_serial(conn, uuid), done,
                      lambda exc: show_error(self, exc, _tr("Nie udało się dodać konsoli")))

    # --- obrazy płyt i napędy CD/DVD ------------------------------------------------

    def open_iso_library(self) -> None:
        from kvimo.ui.iso_library import IsoLibraryDialog

        IsoLibraryDialog(self).exec()
        if self.details.info is not None:
            self._load_drives(self.details.info.uuid)

    def _load_drives(self, uuid: str) -> None:
        conn = self._connection
        if conn is None:
            return

        def done(drives: list) -> None:
            if self.details.info is not None and self.details.info.uuid == uuid:
                self.details.cd_card.set_drives(drives)

        self.run_task(lambda: isos.list_drives(conn, uuid), done,
                      lambda exc: log.warning("Napędy maszyny %s: %r", uuid, exc))

    def _cd_change(self, target: str) -> None:
        from kvimo.ui.iso_library import IsoLibraryDialog

        dialog = IsoLibraryDialog(self, pick=True)
        if dialog.exec() == dialog.DialogCode.Accepted and dialog.selected:
            self._cd_set(target, dialog.selected)

    def _cd_set(self, target: str, path: str) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        self.run_task(lambda: isos.change_media(conn, uuid, target, path),
                      lambda _r: self._load_drives(uuid),
                      lambda exc: show_error(self, exc, _tr("Nie udało się zmienić płyty")))

    def _cd_add(self) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid

        def done(needs_restart: bool) -> None:
            self._load_drives(uuid)
            self._restart_info(needs_restart)

        self.run_task(lambda: isos.add_drive(conn, uuid), done,
                      lambda exc: show_error(self, exc, _tr("Nie udało się dodać napędu")))

    def _cd_remove(self, target: str) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        dialog = ConfirmDialog(self, _tr("Usunąć napęd CD/DVD?"),
                               _tr("Napęd zniknie z maszyny. Obraz płyty zostaje w bibliotece."),
                               _tr("Usuń napęd"), danger=True)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        uuid = info.uuid

        def done(needs_restart: bool) -> None:
            self._load_drives(uuid)
            self._restart_info(needs_restart)

        self.run_task(lambda: isos.remove_drive(conn, uuid, target), done,
                      lambda exc: show_error(self, exc, _tr("Nie udało się usunąć napędu")))

    # --- wspólne foldery --------------------------------------------------------

    def _load_shares(self, uuid: str) -> None:
        conn = self._connection
        if conn is None:
            return
        details = self._details_cache.get(uuid)
        windows = bool(details and details.is_windows)
        self.run_task(lambda: shares.share_status(conn, uuid),
                      lambda items: self.details.set_shares(uuid, items, windows),
                      lambda exc: log.warning("Wspólne foldery %s: %r", uuid, exc))

    def _shares_done(self, uuid: str, needs_restart: bool, removed: bool) -> None:
        self._load_shares(uuid)
        if needs_restart:
            ErrorDialog(
                self, _tr("Zadziała po ponownym uruchomieniu maszyny"),
                _tr("Zmiana jest zapisana. Folder zniknie z maszyny po jej ponownym "
                        "uruchomieniu.") if removed else
                _tr("Folder jest zapisany w ustawieniach maszyny. Pojawi się w niej po "
                        "ponownym uruchomieniu (wyłącz maszynę i uruchom ją znowu).")).exec()

    def _share_error(self, exc: Exception) -> None:
        if isinstance(exc, shares.ShareProblem):
            text = {
                "missing": _tr("Tego katalogu nie ma albo to nie jest katalog."),
                "system": _tr("To katalog systemowy. Maszyna mogłaby zepsuć w nim system "
                                  "tego komputera, więc program go nie udostępnia."),
                "exists": _tr("Ten katalog jest już udostępniony tej maszynie."),
            }[exc.reason]
            ErrorDialog(self, _tr("Nie można udostępnić tego folderu"), text).exec()
        else:
            show_error(self, exc, _tr("Nie udało się zmienić wspólnych folderów"))

    def _add_share(self) -> None:
        from PyQt6.QtWidgets import QFileDialog

        conn = self._connection
        info = self.details.info
        if conn is None or info is None:
            return
        path = QFileDialog.getExistingDirectory(self, _tr("Wybierz folder do udostępnienia"),
                                                os.path.expanduser("~"))
        if not path:
            return
        dialog = ConfirmDialog(
            self, _tr("Udostępnić folder maszynie?"),
            _tr("Maszyna „{name}” zobaczy folder {path} i wszystko, co w nim jest.").format(
                name=info.name, path=path),
            _tr("Udostępnij"),
            checkbox=_tr("Tylko do odczytu (maszyna nie zmieni ani nie usunie plików)"))
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        readonly, uuid = dialog.checked(), info.uuid
        self.run_task(lambda: shares.add_share(conn, uuid, path, readonly),
                      lambda restart: self._shares_done(uuid, restart, False), self._share_error)

    def _remove_share(self, tag: str) -> None:
        conn = self._connection
        info = self.details.info
        if conn is None or info is None:
            return
        dialog = ConfirmDialog(
            self, _tr("Przestać udostępniać folder?"),
            _tr("Maszyna przestanie widzieć ten folder. Pliki na tym komputerze zostają "
                    "nietknięte."), _tr("Przestań udostępniać"))
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        uuid = info.uuid
        self.run_task(lambda: shares.remove_share(conn, uuid, tag),
                      lambda restart: self._shares_done(uuid, restart, True), self._share_error)

    # --- schowek i agent w maszynie ---------------------------------------------

    def _enable_guest_channels(self) -> None:
        conn = self._connection
        info = self.details.info
        if conn is None or info is None:
            return
        details = self._details_cache.get(info.uuid)
        state = guest.integration_from(details.channels, details.graphics, False) if details \
            else None
        spice = not (state and state.spice_channel)
        agent = not (state and state.agent_channel)
        uuid = info.uuid

        def done(needs_restart: bool) -> None:
            self._load_details(uuid)
            if needs_restart:
                ErrorDialog(self, _tr("Zadziała po ponownym uruchomieniu maszyny"),
                            _tr("Ustawienie zostało zapisane. Wyłącz maszynę i uruchom ją "
                                    "ponownie, żeby włączyć wspólny schowek.")).exec()

        self.run_task(lambda: guest.add_channels(conn, uuid, spice=spice, agent=agent), done,
                      lambda exc: show_error(self, exc, _tr("Nie udało się włączyć schowka")))
