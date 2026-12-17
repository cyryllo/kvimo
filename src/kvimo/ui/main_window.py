"""Okno główne: górny pasek, lista maszyn i szczegóły wybranej maszyny.

Dopóki nie ma połączenia z libvirt, zamiast listy widać kartę ze stanem
połączenia (łączenie, błąd z podpowiedzią, "Spróbuj ponownie").

Zasady (CLAUDE.md): okno nie woła libvirt bezpośrednio, tylko funkcje
kvimo.core, i zawsze w wątku tła (TaskRunner). Stan maszyn odświeżają
zdarzenia libvirt; co 5 s pobieramy tylko obrazy ekranu działających maszyn.
"""

from __future__ import annotations

import logging
import os
import sys
from importlib import resources
from typing import Any

from PyQt6.QtCore import QObject, QSize, Qt, QThread, QTimer, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QAction, QCloseEvent, QIcon, QImage, QKeySequence
from PyQt6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu, QPlainTextEdit, QPushButton,
    QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from kvimo.core import (
    console, guest, hostbridge, isos, machines, networks, screen, settings, shares, snapshots,
    storage, terminal, usb,
)
from kvimo.hw import hostnet
from kvimo.core.connection import (
    DEFAULT_URI, ConnectionFailed, ConnectionInfo, ConnectionProblem, LibvirtConnection,
)
from kvimo.core.events import EventSubscription, MachineEvent, MachineEventKind
from kvimo.core.machines import MachineDetails, MachineInfo, MachineState
from kvimo.ui import icons, theme
from kvimo.ui.dialogs import ConfirmDialog, ErrorDialog, show_error
from kvimo.ui.machine_list import MachineList
from kvimo.ui.snapshots_tab import CreateSnapshotDialog
from kvimo.ui.tasks import TaskRunner
from kvimo.ui.vm_details import VmDetails, size_text

log = logging.getLogger(__name__)

SCREEN_REFRESH_MS = 5000   # plan: podgląd ekranu co 5 s


def centered(widget: QWidget) -> QHBoxLayout:
    """Wiersz z widżetem pośrodku.

    DLACZEGO rozpychacze, a nie AlignHCenter: przy wyrównaniu Qt nie liczy
    wysokości zawijanego tekstu w karcie o stałej szerokości i ucina ostatnie linie.
    """
    row = QHBoxLayout()
    row.addStretch(1)
    row.addWidget(widget)
    row.addStretch(1)
    return row


def app_icon() -> QIcon:
    """Ikona programu z pliku SVG w pakiecie."""
    path = resources.files("kvimo.resources").joinpath("kvimo.svg")
    return QIcon(str(path))


class _ConnectWorker(QObject):
    """Łączy się z libvirt w wątku tła, żeby okno się nie zawiesiło.

    DLACZEGO osobny wątek: libvirt.open() potrafi czekać kilka sekund
    (np. na usługę albo na polkit), a wątek okna musi cały czas odpowiadać.
    """

    succeeded = pyqtSignal(object)  # LibvirtConnection
    failed = pyqtSignal(object)     # ConnectionFailed
    finished = pyqtSignal()

    def __init__(self, uri: str) -> None:
        super().__init__()
        self._uri = uri

    @pyqtSlot()
    def run(self) -> None:
        try:
            conn = LibvirtConnection.open(self._uri)
        except ConnectionFailed as exc:
            self.failed.emit(exc)
        else:
            self.succeeded.emit(conn)
        finally:
            self.finished.emit()


class _EventBridge(QObject):
    """Przenosi zdarzenia z wątku pętli libvirt do wątku okna (sygnał w kolejce Qt)."""

    machine = pyqtSignal(object)   # MachineEvent
    closed = pyqtSignal(str)       # przyczyna zerwania
    device = pyqtSignal(object)    # DeviceEvent (urządzenie hosta podłączone/odłączone)


class MainWindow(QMainWindow):
    """Okno główne. Nie woła libvirt bezpośrednio, tylko przez kvimo.core."""

    def __init__(self, uri: str = DEFAULT_URI, *, autoconnect: bool = True) -> None:
        super().__init__()
        self._uri = uri
        self._connection: LibvirtConnection | None = None
        self._subscription: EventSubscription | None = None
        self._thread: QThread | None = None
        self._worker: _ConnectWorker | None = None
        # Numer połączenia: wyniki zadań ze starego połączenia (po ponownym
        # połączeniu) są ignorowane, żeby nie mieszać danych.
        self._generation = 0
        self._details_cache: dict[str, MachineDetails] = {}
        self.settings = settings.load()
        self._shots_pending: set[str] = set()

        self._tasks = TaskRunner(self)
        self._bridge = _EventBridge(self)
        self._bridge.machine.connect(self._on_machine_event)
        self._bridge.closed.connect(self._on_connection_lost)
        self._bridge.device.connect(self._on_device_event)
        self._usb_devices: list[usb.UsbDevice] = []
        self._installer_helpers: dict[str, Any] = {}

        self.setWindowTitle("Kvimo")
        self.setWindowIcon(app_icon())
        self.resize(1280, 860)

        central = QWidget(objectName="central")
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_header())
        layout.addWidget(self._build_network_banner())
        self._pages = QStackedWidget()
        self._pages.addWidget(self._build_connection_page())   # 0
        self._pages.addWidget(self._build_machines_page())     # 1
        layout.addWidget(self._pages, 1)
        self.setCentralWidget(central)

        self.b_new = self.add_header_button(self.tr("Nowa maszyna"), "plus", primary=True)
        self.b_new.clicked.connect(self.new_machine)
        self.b_isos = self.add_header_button(self.tr("Obrazy płyt"), "disc")
        self.b_isos.clicked.connect(self.open_iso_library)
        # Ustawienia działają też bez połączenia z libvirt.
        self.b_settings = self.add_header_button(self.tr("Ustawienia"), "settings")
        self.b_settings.setProperty("always", True)
        self.b_settings.setEnabled(True)
        self.b_settings.clicked.connect(self.open_settings)

        # Ctrl+Q kończy program (także gdy zamknięcie okna chowa go do zasobnika).
        quit_action = QAction(self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.quit_app)
        self.addAction(quit_action)
        self._quitting = False
        self._tray_hint_shown = False
        self.tray = self._build_tray()

        self._screen_timer = QTimer(self)
        self._screen_timer.setInterval(SCREEN_REFRESH_MS)
        self._screen_timer.timeout.connect(self._refresh_screens)

        if autoconnect:
            self.connect_libvirt()

    # --- budowa okna -------------------------------------------------------

    def _build_header(self) -> QWidget:
        header = QFrame(objectName="header")
        row = QHBoxLayout(header)
        row.setContentsMargins(20, 12, 20, 12)
        row.setSpacing(12)

        size = theme.METRICS.icon_brand
        icon = QLabel()
        icon.setPixmap(app_icon().pixmap(size, size))
        row.addWidget(icon)
        row.addWidget(QLabel("Kvimo", objectName="brand"))
        row.addSpacing(12)
        self._header_buttons = QHBoxLayout()
        self._header_buttons.setSpacing(12)
        row.addLayout(self._header_buttons)
        row.addStretch(1)

        self._status_dot = QLabel(objectName="statusDot")
        self._status_text = QLabel(objectName="statusText")
        row.addWidget(self._status_dot)
        row.addWidget(self._status_text)
        return header

    def add_header_button(self, text: str, shape: str, primary: bool = False) -> QPushButton:
        """Przycisk w górnym pasku (np. "Nowa maszyna"), widoczny po połączeniu."""
        button = QPushButton(icons.icon(shape, on_accent=primary), text)
        button.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
        if primary:
            button.setProperty("primary", True)
        button.setEnabled(self._connection is not None)
        self._header_buttons.addWidget(button)
        return button

    def _build_connection_page(self) -> QWidget:
        body = QWidget(objectName="page")
        outer = QVBoxLayout(body)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.addStretch(1)

        # Stała szerokość: przy zawijanym tekście Qt liczy wtedy poprawnie
        # wysokość karty i nie ucina ostatniej linii.
        card = QFrame(objectName="card")
        card.setFixedWidth(theme.METRICS.card_width)
        col = QVBoxLayout(card)
        col.setContentsMargins(28, 24, 28, 24)
        col.setSpacing(10)

        self._title = QLabel(objectName="cardTitle")
        self._body = QLabel(objectName="cardBody")
        self._hint = QLabel(objectName="cardHint")
        for label in (self._title, self._body, self._hint):
            # Zwykły tekst: adresy i komunikaty błędów nie mogą być czytane jako HTML.
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        col.addWidget(self._title)
        col.addWidget(self._body)
        col.addWidget(self._hint)

        # Szczegóły techniczne schowane pod przyciskiem, zgodnie z planem.
        self._details = QPlainTextEdit(objectName="details")
        self._details.setReadOnly(True)
        self._details.setFont(theme.monospace_font())
        self._details.setMaximumHeight(120)
        self._details.hide()
        col.addWidget(self._details)

        buttons = QHBoxLayout()
        self._details_button = QPushButton(self.tr("Pokaż szczegóły"))
        self._details_button.clicked.connect(self._toggle_details)
        self._retry_button = QPushButton(icons.icon("refresh", on_accent=True),
                                         self.tr("Spróbuj ponownie"))
        self._retry_button.setProperty("primary", True)
        self._retry_button.clicked.connect(self.connect_libvirt)
        buttons.addStretch(1)
        buttons.addWidget(self._details_button)
        buttons.addWidget(self._retry_button)
        col.addLayout(buttons)

        outer.addLayout(centered(card))
        outer.addStretch(2)
        return body

    def _build_network_banner(self) -> QWidget:
        """Pasek pod nagłówkiem, gdy sieć "default" nie działa (maszyny bez internetu)."""
        self._network_banner = QFrame(objectName="topBanner")
        row = QHBoxLayout(self._network_banner)
        row.setContentsMargins(20, 10, 20, 10)
        row.setSpacing(12)
        self._network_text = QLabel(objectName="topBannerText")
        self._network_text.setWordWrap(True)
        row.addWidget(self._network_text, 1)
        button = QPushButton(icons.icon("network"), self.tr("Włącz sieć"))
        button.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
        button.clicked.connect(self._enable_network)
        row.addWidget(button)
        self._network_banner.hide()
        return self._network_banner

    def _build_machines_page(self) -> QWidget:
        page = QWidget(objectName="page")
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.machine_list = MachineList()
        self.machine_list.selected.connect(self._on_selected)
        row.addWidget(self.machine_list)

        self._right = QStackedWidget()
        self.details = VmDetails(self)
        self.details.action_requested.connect(self._on_action)
        self.details.snapshot_requested.connect(self._on_snapshot_action)
        self.details.guest_channels_requested.connect(self._enable_guest_channels)
        self.details.usb_toggled.connect(self._on_usb_toggled)
        self.details.usb_rule_changed.connect(self._on_usb_rule_changed)
        self.details.share_add_requested.connect(self._add_share)
        self.details.share_remove_requested.connect(self._remove_share)
        cd = self.details.cd_card
        cd.change_requested.connect(self._cd_change)
        cd.eject_requested.connect(lambda target: self._cd_set(target, ""))
        cd.remove_requested.connect(self._cd_remove)
        cd.add_requested.connect(self._cd_add)
        self.details.terminal_tab.add_serial_requested.connect(self._add_serial)
        nt = self.details.network_tab
        nt.apply_requested.connect(self._nic_apply)
        nt.remove_requested.connect(self._nic_remove)
        nt.add_requested.connect(self._nic_add)
        nt.bridge_create_requested.connect(self._bridge_create)
        nt.bridge_remove_requested.connect(self._bridge_remove)
        nt.section.create_requested.connect(self._network_create)
        nt.section.delete_requested.connect(self._network_delete)
        self.details.tabs.currentChanged.connect(self._on_tab_changed)
        self._right.addWidget(self._build_empty_state())  # 0
        self._right.addWidget(self.details)                # 1
        row.addWidget(self._right, 1)
        return page

    def _build_empty_state(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.addStretch(1)
        card = QFrame(objectName="card")
        card.setFixedWidth(theme.METRICS.card_width - 80)
        col = QVBoxLayout(card)
        col.setContentsMargins(28, 24, 28, 24)
        col.setSpacing(10)
        col.addWidget(QLabel(self.tr("Nie masz jeszcze żadnej maszyny"), objectName="emptyTitle"))
        text = QLabel(self.tr('Kliknij "Nowa maszyna" na górze okna. Wystarczy plik ISO '
                              "z instalatorem systemu."), objectName="cardBody")
        text.setWordWrap(True)
        col.addWidget(text)
        outer.addLayout(centered(card))
        outer.addStretch(2)
        return page

    # --- stan połączenia -----------------------------------------------------

    def _set_state(self, state: str, status: str, title: str, body: str, hint: str = "",
                   details: str = "") -> None:
        """Ustawia teksty i kolory. `state`: pending / ok / error (używane w theme.py)."""
        for widget in (self._status_dot, self._title):
            widget.setProperty("state", state)
            # Qt nie przelicza stylu sam po zmianie właściwości.
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        self._status_text.setText(status)
        self._title.setText(title)
        self._body.setText(body)
        self._hint.setText(hint)
        self._hint.setVisible(bool(hint))
        self._details.setPlainText(details)
        self._details.hide()
        self._details_button.setText(self.tr("Pokaż szczegóły"))
        self._details_button.setVisible(bool(details))
        self._retry_button.setVisible(state == "error")
        connected = state == "ok"
        self._pages.setCurrentIndex(1 if connected else 0)
        for i in range(self._header_buttons.count()):
            widget = self._header_buttons.itemAt(i).widget()
            if widget is not None and not widget.property("always"):
                widget.setEnabled(connected)

    def show_connecting(self) -> None:
        self._set_state(
            "pending",
            status=self.tr("Łączenie…"),
            title=self.tr("Łączenie z libvirt…"),
            body=self._uri,
        )

    def show_connected(self, info: ConnectionInfo) -> None:
        self._set_state(
            "ok",
            status=self.tr("Połączono z libvirt"),
            title=self.tr("Połączono z libvirt"),
            body=self.tr("{hv} {hv_ver} · libvirt {lv_ver} · {uri}").format(
                hv=info.hypervisor, hv_ver=info.hypervisor_version,
                lv_ver=info.libvirt_version, uri=info.uri,
            ),
        )
        self._status_text.setToolTip(self._body.text())

    def show_failed(self, error: ConnectionFailed) -> None:
        title, hint = self._describe(error.problem)
        self._set_state(
            "error",
            status=self.tr("Brak połączenia"),
            title=title,
            body=self.tr("Adres połączenia: {uri}").format(uri=self._uri),
            hint=hint,
            details=error.details,
        )

    def _describe(self, problem: ConnectionProblem) -> tuple[str, str]:
        """Tytuł i podpowiedź dla użytkownika. Prosty język, bez żargonu."""
        if problem is ConnectionProblem.LIBRARY_MISSING:
            if not sys.platform.startswith("linux"):
                return (self.tr("Kvimo nie działa na tym systemie"),
                        self.tr("Kvimo działa na Linuksie z KVM. Tutaj możesz tylko "
                                "obejrzeć okno programu."))
            return (self.tr("Brakuje biblioteki libvirt dla Pythona"),
                    self.tr("Zainstaluj pakiet python3-libvirt, a potem uruchom "
                            "program ponownie:\nsudo apt install python3-libvirt"))
        if problem is ConnectionProblem.PERMISSION_DENIED:
            return (self.tr("Brak uprawnień do zarządzania maszynami"),
                    self.tr("Dodaj swoje konto do grupy libvirt, a potem wyloguj się "
                            "i zaloguj ponownie:\nsudo usermod -aG libvirt $USER"))
        if problem is ConnectionProblem.SERVICE_UNAVAILABLE:
            return (self.tr("Usługa libvirt nie działa"),
                    self.tr("Sprawdź, czy pakiet libvirt-daemon-system jest "
                            "zainstalowany i czy usługa libvirt jest uruchomiona."))
        return (self.tr("Nie udało się połączyć z libvirt"),
                self.tr("Szczegóły techniczne są pod przyciskiem poniżej."))

    def _toggle_details(self) -> None:
        visible = not self._details.isVisible()
        self._details.setVisible(visible)
        self._details_button.setText(
            self.tr("Ukryj szczegóły") if visible else self.tr("Pokaż szczegóły"))

    # --- połączenie --------------------------------------------------------

    @property
    def connection(self) -> LibvirtConnection | None:
        """Bieżące połączenie (dla okien pomocniczych: kreatora, snapshotów)."""
        return self._connection

    @property
    def tasks(self) -> TaskRunner:
        return self._tasks

    @pyqtSlot()
    def connect_libvirt(self) -> None:
        """Startuje łączenie w wątku tła. Ponowne kliknięcie w trakcie nic nie robi."""
        if self._thread is not None:
            return
        self._drop_connection()
        self.show_connecting()

        thread = QThread(self)
        worker = _ConnectWorker(self._uri)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.succeeded.connect(self._on_connected)
        worker.failed.connect(self.show_failed)
        worker.finished.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(self._on_thread_finished)
        self._thread, self._worker = thread, worker
        thread.start()

    @pyqtSlot(object)
    def _on_connected(self, conn: LibvirtConnection) -> None:
        self._connection = conn
        self._generation += 1
        try:
            self._subscription = EventSubscription(
                conn, self._bridge.machine.emit, self._bridge.closed.emit,
                self._bridge.device.emit)
        except Exception:  # noqa: BLE001
            # Bez zdarzeń program działa dalej, tylko stan nie odświeży się sam.
            log.exception("Nie udało się zapisać na zdarzenia libvirt")
            self._subscription = None
        self.show_connected(conn.info)
        self._reload_list()
        self._apply_usb_rules()
        self._screen_timer.start()
        self.check_network()

    @pyqtSlot()
    def _on_thread_finished(self) -> None:
        if self._thread is not None:
            self._thread.deleteLater()
        self._thread, self._worker = None, None

    @pyqtSlot(str)
    def _on_connection_lost(self, reason: str) -> None:
        self._drop_connection()
        self._set_state(
            "error",
            status=self.tr("Brak połączenia"),
            title=self.tr("Połączenie z libvirt zostało przerwane"),
            body=self.tr("Usługa libvirt mogła zostać zatrzymana albo uruchomiona ponownie."),
            hint=self.tr("Kliknij \"Spróbuj ponownie\", gdy usługa znów działa."),
            details=reason,
        )

    def _drop_connection(self) -> None:
        self._screen_timer.stop()
        self._generation += 1
        if self._subscription is not None:
            self._subscription.close()
            self._subscription = None
        if self._connection is not None:
            # Zadania w tle mogą jeszcze używać połączenia; zamykamy je po ich końcu.
            self._tasks.wait(5000)
            self._connection.close()
            self._connection = None
        self._details_cache.clear()
        self._shots_pending.clear()

    def run_task(self, fn: Any, on_done: Any = None, on_error: Any = None) -> None:
        """Zadanie w tle powiązane z bieżącym połączeniem (wyniki starych połączeń giną)."""
        generation = self._generation

        def done(result: Any) -> None:
            if generation == self._generation and on_done is not None:
                on_done(result)

        def error(exc: Exception) -> None:
            if generation != self._generation:
                return
            if on_error is not None:
                on_error(exc)
            else:
                show_error(self, exc)

        self._tasks.run(fn, done, error)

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

    # --- sieć "default" ----------------------------------------------------------

    def check_network(self) -> None:
        """Sprawdza sieć "default" w tle i pokazuje albo chowa pasek z propozycją włączenia."""
        conn = self._connection
        if conn is None:
            return

        def done(info: networks.NetworkInfo) -> None:
            if info.status is networks.NetworkStatus.READY:
                self._network_banner.hide()
                return
            if info.status is networks.NetworkStatus.MISSING:
                text = self.tr("Nie ma sieci wirtualnej „default”, więc maszyny nie będą miały "
                               "internetu. Program może ją założyć.")
            elif not info.active:
                text = self.tr("Sieć wirtualna „default” jest wyłączona, więc maszyny nie będą "
                               "miały internetu.")
            else:
                text = self.tr("Sieć wirtualna „default” nie włączy się sama po ponownym "
                               "uruchomieniu komputera.")
            self._network_text.setText(text)
            self._network_banner.show()

        self.run_task(lambda: networks.network_info(conn), done,
                      lambda exc: log.warning("Sprawdzenie sieci: %r", exc))

    def _enable_network(self) -> None:
        conn = self._connection
        if conn is None:
            return
        dialog = ConfirmDialog(
            self, self.tr("Włączyć sieć dla maszyn?"),
            self.tr("Program włączy sieć wirtualną „default” i ustawi, żeby startowała razem "
                    "z komputerem. Maszyny dostaną adresy 192.168.122.x i wyjdą do internetu "
                    "przez ten komputer, jak przez router (NAT).\n\n"
                    "Usługa libvirt założy w tym celu wirtualną kartę sieciową virbr0 "
                    "i reguły zapory. Możesz to później wyłączyć poleceniem:\n"
                    "virsh -c qemu:///system net-destroy default"),
            self.tr("Włącz sieć"))
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        self.run_task(lambda: networks.enable_network(conn), lambda _r: self.check_network(),
                      lambda exc: show_error(self, exc, self.tr("Nie udało się włączyć sieci")))

    # --- lista i szczegóły ---------------------------------------------------

    def _reload_list(self) -> None:
        conn = self._connection
        if conn is None:
            return
        self.run_task(lambda: machines.list_machines(conn), self._on_machines,
                      lambda exc: show_error(self, exc, self.tr("Nie udało się odczytać listy maszyn")))

    def _on_machines(self, items: list[MachineInfo]) -> None:
        self.machine_list.set_machines(items)
        self._update_right()
        self._refresh_screens()

    def _update_right(self) -> None:
        self._right.setCurrentIndex(1 if self.machine_list.count() else 0)

    @pyqtSlot(str)
    def _on_selected(self, uuid: str) -> None:
        self._update_right()
        info = self.machine_list.info(uuid) if uuid else None
        if info is None:
            return
        self.details.set_info(info)
        cached = self._details_cache.get(uuid)
        if cached is not None:
            self.details.set_details(cached)
        self._load_details(uuid)
        self._load_snapshots(uuid)
        self._load_shares(uuid)
        self._load_drives(uuid)
        self._show_usb()
        self._refresh_screen(uuid)

    def _load_details(self, uuid: str) -> None:
        conn = self._connection
        if conn is None:
            return

        def done(details: MachineDetails) -> None:
            self._details_cache[uuid] = details
            self.details.set_details(details)
            if self.details.info is not None and self.details.info.uuid == uuid:
                self._update_terminal(details)

        # Błąd szczegółów nie jest wart okna: lista i tak pokazuje stan.
        self.run_task(lambda: machines.get_details(conn, uuid), done,
                      lambda exc: log.warning("Szczegóły maszyny %s: %r", uuid, exc))

    @pyqtSlot(object)
    def _on_machine_event(self, event: MachineEvent) -> None:
        conn = self._connection
        if conn is None:
            return
        if event.kind is MachineEventKind.REMOVED:
            self._details_cache.pop(event.uuid, None)
            self.machine_list.remove(event.uuid)
            self._update_right()
            return

        def done(info: MachineInfo) -> None:
            self.machine_list.upsert(info)
            self._update_right()
            if self.machine_list.current_uuid() == info.uuid:
                self.details.set_info(info)
                self._load_details(info.uuid)
                self._load_snapshots(info.uuid)
                self._load_shares(info.uuid)
                self._load_drives(info.uuid)
            elif self.machine_list.count() == 1:
                self.machine_list.select(info.uuid)
            if info.state in (MachineState.RUNNING, MachineState.PAUSED):
                self._refresh_screen(info.uuid)
            # Start albo stop maszyny zmienia, kto używa urządzeń USB; przy starcie
            # działają też reguły "zawsze do tej maszyny".
            self._apply_usb_rules()

        def error(exc: Exception) -> None:
            # Maszyna mogła zniknąć zaraz po zdarzeniu; usunięcie przyjdzie osobno.
            log.debug("Odświeżenie maszyny %s po zdarzeniu: %r", event.uuid, exc)

        self.run_task(lambda: machines.get_machine(conn, event.uuid), done, error)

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
                self, self.tr("Podpiąć „{name}” do maszyny?").format(name=dev.label),
                self.tr("To urządzenie wygląda na klawiaturę, mysz albo odbiornik bezprzewodowy. "
                        "Po podpięciu przestanie działać na tym komputerze, dopóki go nie "
                        "odepniesz w Kvimo albo nie wyłączysz maszyny."),
                self.tr("Podepnij"))
            if dialog.exec() != dialog.DialogCode.Accepted:
                self._show_usb()   # przełącznik wraca do poprzedniego położenia
                return
        uuid = info.uuid
        fn = usb.attach if on else usb.detach
        failure = (self.tr("Nie udało się podpiąć urządzenia") if on
                   else self.tr("Nie udało się odpiąć urządzenia"))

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
            ErrorDialog(self, self.tr("Nie udało się zapisać ustawień"),
                        self.tr("Szczegóły techniczne są pod przyciskiem poniżej."), repr(exc)).exec()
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
                      lambda exc: show_error(self, exc, self.tr("Nie udało się dodać konsoli")))

    # --- sieć maszyny i sieci wirtualne --------------------------------------------

    def _on_tab_changed(self, _index: int) -> None:
        if self.details.tabs.currentWidget() is self.details.network_tab and self.details.info:
            self._load_network(self.details.info.uuid)

    def _load_network(self, uuid: str) -> None:
        conn = self._connection
        if conn is None:
            return
        from kvimo.ui.network_tab import NetworkView

        def work() -> NetworkView:
            info = machines.get_machine(conn, uuid)
            return NetworkView(
                nics=networks.list_nics(conn, uuid),
                networks=networks.list_networks(conn),
                uplink=hostnet.uplink(),
                bridge_exists=hostbridge.bridge_exists(),
                bridge_active=hostbridge.bridge_active(),
                suggested_subnet=networks.suggest_subnet(hostnet.used_subnets()),
                bridge_filtered=hostnet.bridge_traffic_filtered(),
                running=info.state in (MachineState.RUNNING, MachineState.PAUSED),
            )

        def done(view: NetworkView) -> None:
            info = self.details.info
            # Nie przebudowujemy kart, gdy użytkownik właśnie coś w nich wybiera
            # (odświeżanie co 5 s); wystarczy, że adresy się zgadzają.
            tab = self.details.network_tab
            if info is not None and info.uuid == uuid:
                if getattr(tab, "_view", None) != view:
                    tab._view = view
                    tab.set_view(info.name, view)
                    self.check_network()

        self.run_task(work, done, lambda exc: log.warning("Sieć maszyny %s: %r", uuid, exc))

    def _restart_info(self, needs_restart: bool) -> None:
        if needs_restart:
            ErrorDialog(self, self.tr("Zadziała po ponownym uruchomieniu maszyny"),
                        self.tr("Zmiana jest zapisana w ustawieniach maszyny. Wyłącz maszynę "
                                "i uruchom ją znowu, żeby zaczęła działać.")).exec()

    def _network_op(self, fn: Any, failure: str, uuid: str, restart_info: bool = True) -> None:
        def done(result: object) -> None:
            if restart_info and isinstance(result, bool):
                self._restart_info(result)
            self._load_network(uuid)
            self._load_details(uuid)

        self.run_task(fn, done, lambda exc: self._network_error(exc, failure))

    def _network_error(self, exc: Exception, failure: str) -> None:
        if isinstance(exc, networks.NetworkProblem):
            text = {
                "name": self.tr("Nazwa może mieć litery bez polskich znaków, cyfry, „-” i „_” "
                                "(do 31 znaków)."),
                "name_taken": self.tr("Sieć o tej nazwie już jest."),
                "subnet": self.tr("Zakres adresów wpisz jak w przykładzie: 10.10.10.0/24."),
                "overlap": self.tr("Ten zakres nachodzi na sieć, która już jest na tym komputerze "
                                   "({net}). Wybierz inny.").format(net=exc.details),
                "in_use": self.tr("Z tej sieci korzysta działająca maszyna „{name}”. Najpierw ją "
                                  "wyłącz.").format(name=exc.details),
            }[exc.reason]
            ErrorDialog(self, failure, text).exec()
        elif isinstance(exc, hostbridge.BridgeProblem):
            text = {
                "no_nmcli": self.tr("Most wymaga programu NetworkManager (nmcli)."),
                "no_uplink": self.tr("Ten komputer nie ma teraz połączenia z siecią."),
                "wifi": self.tr("Ten komputer łączy się przez Wi-Fi ({iface}). Most przez Wi-Fi "
                                "zwykle nie działa: punkt dostępowy odrzuca obce adresy. "
                                "Podłącz kabel albo użyj trybu „Jak przez router”."
                                ).format(iface=exc.details),
                "not_managed": self.tr("Karty {iface} nie obsługuje NetworkManager, więc program "
                                       "nie utworzy mostu.").format(iface=exc.details),
                "failed": self.tr("NetworkManager odmówił. Poprzednie połączenie zostało "
                                  "przywrócone."),
            }[exc.reason]
            ErrorDialog(self, failure, text, exc.details).exec()
        else:
            show_error(self, exc, failure)

    def _nic_apply(self, mac: str, target: networks.NicTarget) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        self._network_op(lambda: networks.set_nic_target(conn, uuid, mac, target),
                         self.tr("Nie udało się zmienić połączenia"), uuid)

    def _nic_add(self) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        target = networks.NicTarget("network", networks.DEFAULT_NETWORK)
        self._network_op(lambda: networks.add_nic(conn, uuid, target),
                         self.tr("Nie udało się dodać karty"), uuid)

    def _nic_remove(self, mac: str) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        dialog = ConfirmDialog(self, self.tr("Usunąć kartę sieciową?"),
                               self.tr("Maszyna straci połączenie przez tę kartę."),
                               self.tr("Usuń kartę"), danger=True)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        uuid = info.uuid
        self._network_op(lambda: networks.remove_nic(conn, uuid, mac),
                         self.tr("Nie udało się usunąć karty"), uuid)

    def _network_create(self, name: str, internet: bool, subnet: str, dhcp: bool) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid

        def work() -> None:
            networks.create_network(conn, name, internet, subnet, dhcp, hostnet.used_subnets())

        def done(_r: object) -> None:
            self.details.network_tab.section.reset_form()
            self._load_network(uuid)

        self.run_task(work, done,
                      lambda exc: self._network_error(exc, self.tr("Nie udało się utworzyć sieci")))

    def _network_delete(self, name: str) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        dialog = ConfirmDialog(
            self, self.tr("Usunąć sieć „{name}”?").format(name=name),
            self.tr("Maszyny podłączone do tej sieci stracą przez nią połączenie, dopóki nie "
                    "wybierzesz im innej sieci."), self.tr("Usuń sieć"), danger=True)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        self._network_op(lambda: networks.delete_network(conn, name),
                         self.tr("Nie udało się usunąć sieci"), info.uuid, restart_info=False)

    def _bridge_create(self) -> None:
        info = self.details.info
        if info is None:
            return
        uuid = info.uuid

        def show_plan(plan: hostbridge.BridgePlan) -> None:
            warning = ""
            if hostnet.bridge_traffic_filtered():
                warning = "\n\n" + self.tr(
                    "Uwaga: zapora tego komputera filtruje ruch mostów (często po instalacji "
                    "Dockera). Maszyny w moście mogą nie mieć sieci, dopóki to się nie zmieni.")
            dialog = ConfirmDialog(
                self, self.tr("Utworzyć most na tym komputerze?"),
                self.tr("Program przełączy połączenie „{old}” (karta {iface}) na most {bridge}. "
                        "Na kilka sekund komputer straci sieć, potem dostanie ten sam adres "
                        "co teraz.\n\n"
                        "Przed zmianą program zapisze kopię ustawień połączenia w "
                        "~/.config/kvimo/kopie/. Most usuniesz przyciskiem „Usuń most…”, "
                        "który przywraca poprzednie połączenie.\n\n"
                        "Polecenia, które zostaną wykonane:\n{commands}").format(
                    old=plan.old_name, iface=plan.uplink, bridge=hostbridge.BRIDGE,
                    commands=hostbridge.preview(plan)) + warning,
                self.tr("Utwórz most"))
            if dialog.exec() != dialog.DialogCode.Accepted:
                return
            self.run_task(lambda: hostbridge.apply(plan), lambda _r: self._load_network(uuid),
                          lambda exc: self._network_error(exc, self.tr("Nie udało się utworzyć mostu")))

        self.run_task(hostbridge.plan, show_plan,
                      lambda exc: self._network_error(exc, self.tr("Nie można utworzyć mostu")))

    def _bridge_remove(self) -> None:
        info = self.details.info
        if info is None:
            return
        dialog = ConfirmDialog(
            self, self.tr("Usunąć most z tego komputera?"),
            self.tr("Program przywróci poprzednie połączenie komputera. Na kilka sekund komputer "
                    "straci sieć. Maszyny podłączone do mostu stracą połączenie, dopóki nie "
                    "wybierzesz im innego trybu."), self.tr("Usuń most"), danger=True)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        uuid = info.uuid
        self.run_task(hostbridge.remove, lambda _r: self._load_network(uuid),
                      lambda exc: self._network_error(exc, self.tr("Nie udało się usunąć mostu")))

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
                      lambda exc: show_error(self, exc, self.tr("Nie udało się zmienić płyty")))

    def _cd_add(self) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid

        def done(needs_restart: bool) -> None:
            self._load_drives(uuid)
            self._restart_info(needs_restart)

        self.run_task(lambda: isos.add_drive(conn, uuid), done,
                      lambda exc: show_error(self, exc, self.tr("Nie udało się dodać napędu")))

    def _cd_remove(self, target: str) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        dialog = ConfirmDialog(self, self.tr("Usunąć napęd CD/DVD?"),
                               self.tr("Napęd zniknie z maszyny. Obraz płyty zostaje w bibliotece."),
                               self.tr("Usuń napęd"), danger=True)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        uuid = info.uuid

        def done(needs_restart: bool) -> None:
            self._load_drives(uuid)
            self._restart_info(needs_restart)

        self.run_task(lambda: isos.remove_drive(conn, uuid, target), done,
                      lambda exc: show_error(self, exc, self.tr("Nie udało się usunąć napędu")))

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
                self, self.tr("Zadziała po ponownym uruchomieniu maszyny"),
                self.tr("Zmiana jest zapisana. Folder zniknie z maszyny po jej ponownym "
                        "uruchomieniu.") if removed else
                self.tr("Folder jest zapisany w ustawieniach maszyny. Pojawi się w niej po "
                        "ponownym uruchomieniu (wyłącz maszynę i uruchom ją znowu).")).exec()

    def _share_error(self, exc: Exception) -> None:
        if isinstance(exc, shares.ShareProblem):
            text = {
                "missing": self.tr("Tego katalogu nie ma albo to nie jest katalog."),
                "system": self.tr("To katalog systemowy. Maszyna mogłaby zepsuć w nim system "
                                  "tego komputera, więc program go nie udostępnia."),
                "exists": self.tr("Ten katalog jest już udostępniony tej maszynie."),
            }[exc.reason]
            ErrorDialog(self, self.tr("Nie można udostępnić tego folderu"), text).exec()
        else:
            show_error(self, exc, self.tr("Nie udało się zmienić wspólnych folderów"))

    def _add_share(self) -> None:
        from PyQt6.QtWidgets import QFileDialog

        conn = self._connection
        info = self.details.info
        if conn is None or info is None:
            return
        path = QFileDialog.getExistingDirectory(self, self.tr("Wybierz folder do udostępnienia"),
                                                os.path.expanduser("~"))
        if not path:
            return
        dialog = ConfirmDialog(
            self, self.tr("Udostępnić folder maszynie?"),
            self.tr("Maszyna „{name}” zobaczy folder {path} i wszystko, co w nim jest.").format(
                name=info.name, path=path),
            self.tr("Udostępnij"),
            checkbox=self.tr("Tylko do odczytu (maszyna nie zmieni ani nie usunie plików)"))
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
            self, self.tr("Przestać udostępniać folder?"),
            self.tr("Maszyna przestanie widzieć ten folder. Pliki na tym komputerze zostają "
                    "nietknięte."), self.tr("Przestań udostępniać"))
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
                ErrorDialog(self, self.tr("Zadziała po ponownym uruchomieniu maszyny"),
                            self.tr("Ustawienie zostało zapisane. Wyłącz maszynę i uruchom ją "
                                    "ponownie, żeby włączyć wspólny schowek.")).exec()

        self.run_task(lambda: guest.add_channels(conn, uuid, spice=spice, agent=agent), done,
                      lambda exc: show_error(self, exc, self.tr("Nie udało się włączyć schowka")))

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
            dialog = CreateSnapshotDialog(self, info.name, running)
            if dialog.exec() != dialog.DialogCode.Accepted:
                return
            snap_name, desc = dialog.name.text(), dialog.description.text()
            self.run_task(lambda: snapshots.create_snapshot(conn, uuid, snap_name, desc), reload,
                          lambda exc: show_error(self, exc, self.tr("Nie udało się zrobić snapshotu")))
        elif action == "revert" and name:
            title = self.details.snapshots_tab.selected_title() or name
            dialog = ConfirmDialog(
                self, self.tr("Przywrócić snapshot „{name}”?").format(name=title),
                self.tr("Maszyna wróci do stanu z chwili snapshotu. Wszystko, co zmieniło się "
                        "od tamtej pory, przepadnie, chyba że najpierw zrobisz nowy snapshot."),
                self.tr("Przywróć"), danger=True)
            if dialog.exec() != dialog.DialogCode.Accepted:
                return
            self.run_task(lambda: snapshots.revert(conn, uuid, name), reload,
                          lambda exc: show_error(self, exc, self.tr("Nie udało się przywrócić snapshotu")))
        elif action == "delete" and name:
            title = self.details.snapshots_tab.selected_title() or name
            dialog = ConfirmDialog(
                self, self.tr("Usunąć snapshot „{name}”?").format(name=title),
                self.tr("Maszyna zostanie w obecnym stanie. Do tego snapshotu nie da się "
                        "już wrócić."), self.tr("Usuń snapshot"), danger=True)
            if dialog.exec() != dialog.DialogCode.Accepted:
                return
            self.run_task(lambda: snapshots.delete_snapshot(conn, uuid, name), reload,
                          lambda exc: show_error(self, exc, self.tr("Nie udało się usunąć snapshotu")))

    # --- obraz ekranu ------------------------------------------------------------

    def _refresh_screens(self) -> None:
        if not self.isVisible() or self.isMinimized():
            return  # nie pobieramy obrazów, gdy nikt na nie nie patrzy
        # Szczegóły działającej maszyny też co 5 s: stan agenta w maszynie
        # (schowek) zmienia się bez zdarzenia libvirt.
        current = self.machine_list.current_uuid()
        info = self.machine_list.info(current) if current else None
        if info is not None and info.state in (MachineState.RUNNING, MachineState.PAUSED):
            self._load_details(current)
            # Adres IP pojawia się, gdy system w maszynie pobierze go z DHCP.
            if self.details.tabs.currentWidget() is self.details.network_tab:
                self._load_network(current)
        for uuid in self.machine_list.uuids():
            info = self.machine_list.info(uuid)
            if info is not None and info.state in (MachineState.RUNNING, MachineState.PAUSED):
                self._refresh_screen(uuid)

    def _refresh_screen(self, uuid: str) -> None:
        conn = self._connection
        if conn is None or uuid in self._shots_pending:
            return
        self._shots_pending.add(uuid)

        def done(shot: screen.Screenshot) -> None:
            self._shots_pending.discard(uuid)
            image = QImage.fromData(shot.data)
            if image.isNull():
                log.debug("Nieczytelny obraz ekranu %s (%s)", uuid, shot.mime)
                return
            self.machine_list.set_thumbnail(uuid, image)
            self.details.set_screenshot(uuid, image)

        def error(exc: Exception) -> None:
            # Np. maszyna bez karty graficznej albo właśnie wyłączona. Bez okna błędu.
            self._shots_pending.discard(uuid)
            log.debug("Obraz ekranu %s: %r", uuid, exc)

        self.run_task(lambda: screen.take_screenshot(conn, uuid), done, error)

    # --- akcje -----------------------------------------------------------------

    @pyqtSlot(str)
    def _on_action(self, action: str) -> None:
        conn = self._connection
        info = self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        if action == "open_screen":
            self._open_screen(conn, uuid)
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
            "pause": (machines.pause, self.tr("Nie udało się wstrzymać maszyny")),
            "resume": (machines.resume, self.tr("Nie udało się wznowić maszyny")),
            "shutdown": (machines.shutdown, self.tr("Nie udało się wyłączyć maszyny")),
            "force_off": (machines.force_off, self.tr("Nie udało się wyłączyć maszyny")),
        }
        if action not in simple:
            log.warning("Nieznana akcja %s", action)
            return
        fn, failure = simple[action]

        def done(_result: object) -> None:
            if action == "shutdown":
                self.details.show_shutdown_banner()

        # Nowy stan przyjdzie zdarzeniem libvirt, więc tutaj tylko błędy.
        self.run_task(lambda: fn(conn, uuid), done, lambda exc: show_error(self, exc, failure))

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
            show_error(self, exc, self.tr("Nie udało się uruchomić maszyny"))
            # Najczęstsza przyczyna: wyłączona sieć "default". Pasek to pokaże.
            self.check_network()

        self.run_task(work, done, error)

    def _run_installer_helper(self, uuid: str) -> None:
        from kvimo.ui.boot_helper import InstallerKeyHelper

        if uuid in self._installer_helpers:
            return
        helper = InstallerKeyHelper(self, uuid)
        self._installer_helpers[uuid] = helper
        self.details.show_info(uuid, self.tr(
            "Instalator Windows prosi o naciśnięcie klawisza, żeby uruchomić się z płyty. "
            "Kvimo zrobi to za Ciebie, poczekaj kilka sekund."))

        def finished(ok: bool) -> None:
            self._installer_helpers.pop(uuid, None)
            helper.deleteLater()
            if ok:
                self.details.show_info(uuid, self.tr("Instalator Windows uruchamia się z płyty."),
                                       hide_after_ms=15000)
            else:
                self.details.show_info(uuid, self.tr(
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
            console.open_viewer(conn.info.uri, uuid)
        except console.ViewerMissing:
            ErrorDialog(self, self.tr("Brakuje programu do wyświetlania ekranu"),
                        self.tr("Zainstaluj pakiet virt-viewer:\nsudo apt install virt-viewer")).exec()
        except OSError as exc:
            ErrorDialog(self, self.tr("Nie udało się otworzyć ekranu maszyny"),
                        self.tr("Szczegóły techniczne są pod przyciskiem poniżej."), repr(exc)).exec()

    def _delete(self, conn: LibvirtConnection, info: MachineInfo) -> None:
        details = self._details_cache.get(info.uuid)
        disks = [d for d in details.disks if d.device == "disk" and d.path] if details else []
        total = sum(d.capacity_bytes or 0 for d in disks)
        if disks:
            checkbox = (self.tr("Usuń też dysk maszyny ({size})").format(size=size_text(total))
                        if total else self.tr("Usuń też dysk maszyny"))
            note = "\n".join(d.path for d in disks)
        else:
            checkbox, note = "", ""
        dialog = ConfirmDialog(
            self,
            self.tr("Usunąć maszynę „{name}”?").format(name=info.name),
            self.tr("Maszyna zniknie z listy razem ze snapshotami. Pliki dysków zostaną, "
                    "chyba że zaznaczysz pole poniżej. Tego nie da się cofnąć."),
            self.tr("Usuń maszynę"),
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
            if left:
                ErrorDialog(
                    self, self.tr("Maszyna usunięta, ale nie wszystkie dyski"),
                    self.tr("Tych plików program nie może usunąć, bo nie leżą w magazynie "
                            "dysków. Usuń je ręcznie, jeśli nie są potrzebne:\n{paths}"
                            ).format(paths="\n".join(left))).exec()

        self.run_task(work, done,
                      lambda exc: show_error(self, exc, self.tr("Nie udało się usunąć maszyny")))

    # --- zamykanie ---------------------------------------------------------------

    # --- zasobnik systemowy i ustawienia ----------------------------------------------

    def _build_tray(self) -> QSystemTrayIcon | None:
        """Ikona w zasobniku: kliknięcie pokazuje/chowa okno, menu: Pokaż, Zakończ."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return None
        tray = QSystemTrayIcon(app_icon(), self)
        tray.setToolTip("Kvimo")
        menu = QMenu(self)
        menu.addAction(self.tr("Pokaż Kvimo"), self.show_from_tray)
        menu.addSeparator()
        menu.addAction(self.tr("Zakończ"), self.quit_app)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        return tray

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self.show_from_tray()

    def show_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def tray_active(self) -> bool:
        return self.tray is not None and self.tray.isVisible()

    def quit_app(self) -> None:
        """Kończy program naprawdę (z menu zasobnika albo Ctrl+Q)."""
        self._quitting = True
        self.close()

    def open_settings(self) -> None:
        from kvimo.ui.settings_dialog import SettingsDialog

        dialog = SettingsDialog(self, self.settings, self.tray_active())
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        dialog.apply_to(self.settings)
        try:
            settings.save(self.settings)
        except OSError as exc:
            ErrorDialog(self, self.tr("Nie udało się zapisać ustawień"),
                        self.tr("Szczegóły techniczne są pod przyciskiem poniżej."), repr(exc)).exec()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (nazwa z Qt)
        if not self._quitting and self.settings.close_to_tray and self.tray_active():
            # Zamknięcie okna chowa program do zasobnika; maszyny i połączenie działają dalej.
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.tray.showMessage(
                    "Kvimo", self.tr("Kvimo działa dalej w zasobniku systemowym. Kliknij ikonę, "
                                     "żeby wrócić, albo wybierz z jej menu „Zakończ”."),
                    app_icon(), 6000)
            return
        if self.tray is not None:
            self.tray.hide()
        self.details.terminal_tab.disconnect_session()
        # Czekamy na wątek łączenia, bo Qt nie pozwala zniszczyć działającego
        # QThread. libvirt.open() nie da się przerwać z zewnątrz.
        if self._thread is not None:
            self._thread.quit()
            self._thread.wait()
        self._drop_connection()
        self._tasks.wait(5000)
        super().closeEvent(event)
        # Program nie kończy się sam po zamknięciu ostatniego okna (main.py),
        # bo okno bywa tylko schowane do zasobnika. Tu kończymy go jawnie.
        app = QApplication.instance()
        if app is not None and self.property("main_window"):
            app.quit()
