"""Urządzenia i dodatki maszyny: USB, terminal, dyski, napędy CD/DVD, wspólne foldery,
kanały agentów (schowek).

Część okna głównego (MainWindow dziedziczy tę klasę). Metody korzystają z pól
okna (connection, details, machine_list, run_task...). Teksty przez _tr() z kontekstem
"MainWindow": tak jak przed wydzieleniem, więc tłumaczenia pasują bez zmian.
"""

from __future__ import annotations

import logging

import os

from PyQt6.QtCore import pyqtSlot, QCoreApplication

from kvimo.core import disks, guest, isos, networks, settings, shares, terminal, usb
from kvimo.core.machines import MachineDetails, MachineState
from kvimo.ui.dialogs import ConfirmDialog, ErrorDialog, InfoDialog, show_error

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
        """Stan zakładki Terminal; adresy IP (dla Szczegółów) odczytujemy w tle (DHCP, agent)."""
        conn = self._connection
        running = details.info.state in (MachineState.RUNNING, MachineState.PAUSED)
        self.details.terminal_tab.set_machine(details.info.uuid, running, details.serial,
                                              details.is_windows)
        if conn is None or not running:
            return
        uuid = details.info.uuid

        def done(nics: list) -> None:
            self.details.set_addresses(uuid, [a for n in nics for a in n.addresses])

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
            self.details.set_drives(uuid, drives)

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

    # --- dyski: dodawanie i powiększanie -----------------------------------------
    # Każdy krok libvirt idzie w wątku tła: najpierw odczyt wolnego miejsca, potem
    # okno z rozmiarem, na końcu sama zmiana i podpowiedź, co zrobić w maszynie.

    def _disk_windows(self, uuid: str) -> bool:
        details = self._details_cache.get(uuid)
        return bool(details is not None and details.is_windows)

    def _disk_add(self) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        self.run_task(lambda: disks.free_space(conn), lambda free: self._disk_add_ask(uuid, free),
                      lambda exc: show_error(self, exc, _tr("Nie udało się sprawdzić wolnego miejsca")))

    def _disk_add_ask(self, uuid: str, free: int) -> None:
        from kvimo.ui.disks_card import DiskSizeDialog

        conn = self._connection
        if conn is None or self.details.info is None or self.details.info.uuid != uuid:
            return
        max_gib = free // disks.GIB
        if max_gib < 1:
            ErrorDialog(self, _tr("Za mało miejsca na nowy dysk"),
                        _tr("W magazynie dysków maszyn zostało mniej niż 1 GB. Zwolnij miejsce "
                            "na dysku komputera i spróbuj ponownie.")).exec()
            return
        dialog = DiskSizeDialog(
            self, _tr("Dodaj dysk"),
            _tr("Nowy, pusty dysk dla maszyny {name}.").format(name=self.details.info.name),
            minimum=1, maximum=max_gib, value=min(20, max_gib), confirm_text=_tr("Dodaj dysk"),
            note=_tr("Plik dysku rośnie w miarę zapełniania, więc na początku zajmuje mało "
                     "miejsca. Wolne miejsce na dyski maszyn: {free} GB.").format(free=max_gib))
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        size = dialog.value_gib()
        windows = self._disk_windows(uuid)

        def done(needs_restart: bool) -> None:
            from kvimo.ui.disks_card import partition_hint

            self._load_details(uuid)
            body = partition_hint(windows, new_disk=True)
            if needs_restart:
                body = _tr("Maszyna zobaczy dysk po ponownym uruchomieniu (wyłącz ją "
                           "i uruchom znowu).") + "\n\n" + body
            InfoDialog(self, _tr("Dysk dodany"), body).exec()

        self.run_task(lambda: disks.add_disk(conn, uuid, size), done,
                      lambda exc: show_error(self, exc, _tr("Nie udało się dodać dysku")))

    def _disk_grow(self, target: str) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        self.run_task(lambda: disks.grow_room(conn, uuid, target),
                      lambda room: self._disk_grow_ask(uuid, target, room),
                      lambda exc: show_error(self, exc, _tr("Nie udało się sprawdzić dysku")))

    def _disk_grow_ask(self, uuid: str, target: str, room: disks.GrowRoom) -> None:
        from kvimo.ui.disks_card import DiskSizeDialog, windows_grow_warning
        from kvimo.ui.vm_details import size_text

        conn = self._connection
        if conn is None or self.details.info is None or self.details.info.uuid != uuid:
            return
        if not room.possible:
            ErrorDialog(self, _tr("Tego dysku nie da się powiększyć przy wyłączonej maszynie"),
                        _tr("Plik dysku leży poza magazynem dysków maszyn. Uruchom maszynę "
                            "i spróbuj ponownie: działającej maszynie dysk powiększy się od razu.")
                        ).exec()
            return
        # Pełne GB: najmniej o 1 GB więcej niż teraz (zaokrąglone w górę), najwięcej
        # tyle, ile mieści magazyn. Plik poza magazynem (działająca maszyna): bez
        # znanego limitu, więc rozsądny sufit 1 TB więcej.
        current_gib = -(-room.current_bytes // disks.GIB)
        minimum = current_gib + 1 if room.current_bytes % disks.GIB == 0 else current_gib
        extra = room.free_bytes if room.free_bytes is not None else 1024 * disks.GIB
        maximum = (room.current_bytes + extra) // disks.GIB
        if maximum < minimum:
            ErrorDialog(self, _tr("Za mało miejsca, żeby powiększyć dysk"),
                        _tr("W magazynie dysków maszyn zostało za mało miejsca. Zwolnij miejsce "
                            "na dysku komputera i spróbuj ponownie.")).exec()
            return
        note = _tr("Rozmiar można tylko zwiększyć. Zmniejszyć się go nie da, bo grozi to "
                   "utratą danych.")
        windows = self._disk_windows(uuid)
        if windows:
            note += " " + windows_grow_warning()
        if room.snapshots:
            note += " " + _tr("Ta maszyna ma snapshoty: przywrócenie wcześniejszego snapshotu "
                              "przywróci też poprzedni rozmiar dysku.")
        dialog = DiskSizeDialog(
            self, _tr("Powiększ dysk {name}").format(name=target),
            _tr("Teraz dysk ma {size}.").format(size=size_text(room.current_bytes)),
            minimum=minimum, maximum=maximum, value=min(maximum, current_gib + 10),
            confirm_text=_tr("Powiększ"), note=note)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        new_bytes = dialog.value_gib() * disks.GIB

        def done(_r: object) -> None:
            from kvimo.ui.disks_card import partition_hint, windows_recovery_steps

            self._load_details(uuid)
            if windows:
                InfoDialog(self, _tr("Dysk powiększony"), partition_hint(True, new_disk=False),
                           steps=windows_recovery_steps(),
                           steps_button=_tr("Pokaż, jak to zrobić")).exec()
            else:
                InfoDialog(self, _tr("Dysk powiększony"),
                           partition_hint(False, new_disk=False)).exec()

        self.run_task(lambda: disks.grow_disk(conn, uuid, target, new_bytes), done,
                      lambda exc: (show_error(self, exc, _tr("Nie udało się powiększyć dysku")),
                                   self._load_details(uuid)))

    def open_disk_library(self) -> None:
        from kvimo.ui.disk_library import DiskLibraryDialog

        DiskLibraryDialog(self).exec()
        if self.details.info is not None:
            self._load_details(self.details.info.uuid)

    def _disk_attach(self) -> None:
        from kvimo.ui.disk_library import DiskLibraryDialog, in_use_dialog

        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        dialog = DiskLibraryDialog(self, pick_for=info.name)
        if dialog.exec() != dialog.DialogCode.Accepted or not dialog.selected:
            return
        uuid, path = info.uuid, dialog.selected

        def done(needs_restart: bool) -> None:
            self._load_details(uuid)
            self._restart_info(needs_restart)

        def error(exc: Exception) -> None:
            if isinstance(exc, disks.DiskInUse):
                in_use_dialog(self, exc)
            else:
                show_error(self, exc, _tr("Nie udało się podłączyć dysku"))

        self.run_task(lambda: disks.attach_existing_disk(conn, uuid, path), done, error)

    def _disk_remove(self, target: str) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        self.run_task(lambda: disks.removal_info(conn, uuid, target),
                      lambda removal: self._disk_remove_ask(uuid, removal),
                      lambda exc: show_error(self, exc, _tr("Nie udało się sprawdzić dysku")))

    def _disk_remove_ask(self, uuid: str, removal: disks.DiskRemoval) -> None:
        conn = self._connection
        if conn is None or self.details.info is None or self.details.info.uuid != uuid:
            return
        if not removal.can_remove:
            # Przycisk jest wtedy wyłączony; tu tylko na wypadek, gdy stan zmienił się
            # między kliknięciem a odczytem (np. maszyna właśnie wystartowała).
            ErrorDialog(self, _tr("Tego dysku nie można teraz odłączyć"),
                        _tr("To dysk z systemem maszyny.") if removal.system
                        else _tr("Wyłącz maszynę, żeby odłączyć dysk.")).exec()
            return
        title = _tr("Odłączyć dysk {name}?").format(name=removal.target)
        if removal.can_delete_file:
            # Pole "usuń też plik", domyślnie puste: plik znika tylko na wyraźne życzenie.
            dialog = ConfirmDialog(
                self, title,
                _tr("Maszyna przestanie widzieć ten dysk. Plik dysku zostanie na komputerze "
                    "(znajdziesz go w oknie „Dyski” w górnym pasku), chyba że zaznaczysz "
                    "pole poniżej."),
                _tr("Odłącz dysk"), danger=True,
                checkbox=_tr("Usuń też plik dysku (wszystkie dane na nim znikną)"),
                checkbox_note=removal.path)
        else:
            # Plik jest jeszcze potrzebny: bez pola wyboru, za to z powodem.
            if removal.used_by:
                why = _tr("Plik zostaje, bo używa go też: {names}.").format(
                    names=", ".join(removal.used_by))
            elif removal.snapshots:
                why = _tr("Plik zostaje, bo potrzebują go snapshoty tej maszyny.")
            else:
                why = _tr("Plik zostaje, bo leży poza magazynem dysków maszyn.")
            dialog = ConfirmDialog(
                self, title,
                _tr("Maszyna przestanie widzieć ten dysk.") + "\n\n" + why + "\n" + removal.path,
                _tr("Odłącz dysk"), danger=True)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        delete_file = dialog.checked()
        target = removal.target
        self.run_task(lambda: disks.remove_disk(conn, uuid, target, delete_file),
                      lambda _deleted: self._load_details(uuid),
                      lambda exc: (show_error(self, exc, _tr("Nie udało się odłączyć dysku")),
                                   self._load_details(uuid)))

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
