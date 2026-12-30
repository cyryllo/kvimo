"""Okno główne: górny pasek, lista maszyn i szczegóły wybranej maszyny.

Dopóki nie ma połączenia z libvirt, zamiast listy widać kartę ze stanem
połączenia (łączenie, błąd z podpowiedzią, "Spróbuj ponownie").

Zasady (CLAUDE.md): okno nie woła libvirt bezpośrednio, tylko funkcje
kvimo.core, i zawsze w wątku tła (TaskRunner). Stan maszyn odświeżają
zdarzenia libvirt; co 5 s pobieramy tylko obrazy ekranu działających maszyn.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

from PyQt6.QtCore import QObject, QSize, Qt, QThread, QTimer, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QAction, QCloseEvent, QImage, QKeySequence
from PyQt6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu, QPlainTextEdit, QPushButton, QStackedWidget, QToolButton, QVBoxLayout,
    QWidget,
)

from kvimo.core import machines, screen, settings, usb
from kvimo.core.connection import (
    DEFAULT_URI, ConnectionFailed, ConnectionInfo, ConnectionProblem, LibvirtConnection,
)
from kvimo.core.events import EventSubscription, MachineEvent, MachineEventKind
from kvimo.core.machines import MachineDetails, MachineInfo, MachineState
from kvimo.ui import icons, theme
from kvimo.ui.dialogs import show_error
from kvimo.ui.machine_list import MachineList
from kvimo.ui.tasks import TaskRunner
from kvimo.ui.vm_details import VmDetails
from kvimo.ui.icons import app_icon
from kvimo.ui.window.actions import ActionsMixin
from kvimo.ui.window.apps import AppsMixin
from kvimo.ui.window.clone import CloneMixin
from kvimo.ui.window.devices import DevicesMixin
from kvimo.ui.window.graphics import GraphicsMixin
from kvimo.ui.window.network import NetworkMixin
from kvimo.ui.window.setup import SetupMixin
from kvimo.ui.window.snapshots import SnapshotsMixin
from kvimo.ui.window.templates import TemplatesMixin
from kvimo.ui.window.transfer import TransferMixin
from kvimo.ui.window.tray import TrayMixin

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


class MainWindow(ActionsMixin, AppsMixin, CloneMixin, NetworkMixin, DevicesMixin, GraphicsMixin, SnapshotsMixin,
                 SetupMixin, TemplatesMixin, TransferMixin, TrayMixin, QMainWindow):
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
        self._identity_tried: dict[str, int] = {}   # ile razy agent milczał; -1: próba była
        self._os_asked: set[str] = set()   # maszyny już zapytane o system
        self._reselect_uuid = ""   # maszyna do ponownego wybrania (np. po zmianie nazwy)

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
        self.b_import = self.add_header_button(self.tr("Importuj"), "download")
        self.b_import.setToolTip(self.tr("Maszyna z pliku dysku innego programu (VDI, VMDK, VHDX, "
                                         "qcow2) albo z katalogu po eksporcie z Kvimo."))
        self.b_import.clicked.connect(self.import_machine)
        self.b_isos = self.add_header_button(self.tr("Obrazy płyt"), "disc")
        self.b_isos.clicked.connect(self.open_iso_library)
        self.b_disks = self.add_header_button(self.tr("Dyski"), "drive")
        self.b_disks.clicked.connect(self.open_disk_library)
        self.b_hardware = self.add_status_button(
            self.tr("Mój komputer: co potrafi ten komputer (wirtualizacja, IOMMU, karty "
                    "graficzne)"), "chip")
        self.b_hardware.clicked.connect(self.open_hardware)
        # Ustawienia działają też bez połączenia z libvirt.
        # Ustawienia programu: ikona obok "Mój komputer"; działają też bez połączenia.
        self.b_settings = self.add_status_button(
            self.tr("Ustawienia programu: zasobnik, wygląd, język, podpowiedzi"), "settings")
        self.b_settings.setProperty("always", True)
        self.b_settings.setEnabled(True)
        self.b_settings.clicked.connect(self.open_settings)

        # Ctrl+Q kończy program (także gdy zamknięcie okna chowa go do zasobnika).
        quit_action = QAction(self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.quit_app)
        self.addAction(quit_action)
        find_action = QAction(self)
        find_action.setShortcut(QKeySequence.StandardKey.Find)
        find_action.triggered.connect(self.machine_list.focus_search)
        self.addAction(find_action)
        self._quitting = False
        self._tray_hint_shown = False
        self._machine_menu: QMenu | None = None
        self._cloning = ""                # UUID maszyny, której dyski są kopiowane
        self._quit_after_clone = False
        self.tray_menu = QMenu(self)
        self._tray_submenus: list[QMenu] = []
        self.refresh_tray_menu()
        self.tray = self._build_tray()

        self._screen_timer = QTimer(self)
        self._screen_timer.setInterval(SCREEN_REFRESH_MS)
        self._screen_timer.timeout.connect(self._refresh_screens)

        # Pulpit zmienił motyw (np. ciemny po zmroku): Kvimo idzie za nim, jeśli tak ustawiono.
        QApplication.styleHints().colorSchemeChanged.connect(self._on_system_theme)

        if autoconnect:
            self.connect_libvirt()

    def _on_system_theme(self) -> None:
        app = QApplication.instance()
        if self.settings.theme == "" and theme.palette_for("") is not theme.current():
            theme.apply(app, "")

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

        # Prawa strona: przyciski-ikony (np. "Mój komputer") obok stanu połączenia.
        self._status_buttons = QHBoxLayout()
        self._status_buttons.setSpacing(4)
        row.addLayout(self._status_buttons)
        row.addSpacing(8)
        self._status_dot = QLabel(objectName="statusDot")
        self._status_text = QLabel(objectName="statusText")
        row.addWidget(self._status_dot)
        row.addWidget(self._status_text)
        return header

    def add_status_button(self, tooltip: str, shape: str) -> QToolButton:
        """Przycisk z samą ikoną po prawej, obok stanu połączenia (podpis w podpowiedzi)."""
        button = QToolButton(objectName="iconButton")
        size = theme.METRICS.tool_icon_size
        button.setIcon(icons.icon(shape))
        button.setIconSize(QSize(size, size))
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip.split(":")[0])
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setEnabled(self._connection is not None)
        self._status_buttons.addWidget(button)
        return button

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
        self._retry_button.clicked.connect(self._on_retry)
        # Naprawa przy pierwszym uruchomieniu (grupa libvirt, usługa): ui/window/setup.py.
        self._fix_button = QPushButton()
        self._fix_button.setProperty("primary", True)
        self._fix_button.clicked.connect(self._run_fix)
        self._fix_button.hide()
        buttons.addStretch(1)
        buttons.addWidget(self._details_button)
        buttons.addWidget(self._retry_button)
        buttons.addWidget(self._fix_button)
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
        self.machine_list.menu_requested.connect(self._show_machine_menu)
        row.addWidget(self.machine_list)

        self._right = QStackedWidget()
        self.details = VmDetails(self)
        self.details.action_requested.connect(self._on_action)
        self.details.snapshot_requested.connect(self._on_snapshot_action)
        self.details.guest_channels_requested.connect(self._enable_guest_channels)
        self.details.graphics_card.change_requested.connect(self._on_graphics_change)
        self.details.graphics_card.video_memory_requested.connect(self._raise_video_memory)
        self.details.graphics_card.video_model_requested.connect(self._change_windows_video)
        self.details.usb_toggled.connect(self._on_usb_toggled)
        self.details.usb_rule_changed.connect(self._on_usb_rule_changed)
        self.details.share_add_requested.connect(self._add_share)
        self.details.share_remove_requested.connect(self._remove_share)
        cd = self.details.cd_card
        cd.change_requested.connect(self._cd_change)
        cd.eject_requested.connect(lambda target: self._cd_set(target, ""))
        cd.remove_requested.connect(self._cd_remove)
        cd.add_requested.connect(self._cd_add)
        self.details.disks_card.add_requested.connect(self._disk_add)
        self.details.disks_card.grow_requested.connect(self._disk_grow)
        self.details.disks_card.remove_requested.connect(self._disk_remove)
        self.details.disks_card.attach_requested.connect(self._disk_attach)
        self.details.terminal_tab.add_serial_requested.connect(self._add_serial)
        nt = self.details.network_tab
        nt.apply_requested.connect(self._nic_apply)
        nt.remove_requested.connect(self._nic_remove)
        nt.add_requested.connect(self._nic_add)
        nt.bridge_create_requested.connect(self._bridge_create)
        nt.bridge_remove_requested.connect(self._bridge_remove)
        nt.section.create_requested.connect(self._network_create)
        nt.section.delete_requested.connect(self._network_delete)
        self.details.network_shown.connect(self._on_network_shown)
        self.details.resources_change_requested.connect(self._set_resources)
        self.details.rename_requested.connect(self._rename_machine)
        self.details.autostart_requested.connect(self._set_autostart)
        self.details.note_requested.connect(self._set_note)
        self.details.tpm_requested.connect(self._set_tpm)
        self.details.os_requested.connect(self._set_os)
        self.details.general_page.names = lambda: {
            i.name for u in self.machine_list.uuids() if (i := self.machine_list.info(u))}
        self.details.host_resources_needed.connect(self._load_host_resources)
        self.details.gpu_page_shown.connect(self._load_passthrough)
        self._connect_apps_page()
        pp = self.details.passthrough_page
        pp.assign_requested.connect(self._gpu_assign)
        pp.unassign_requested.connect(self._gpu_unassign)
        pp.hardware_requested.connect(self.open_hardware)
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
        self._offer_fix("")
        connected = state == "ok"
        self._pages.setCurrentIndex(1 if connected else 0)
        for buttons in (self._header_buttons, self._status_buttons):
            for i in range(buttons.count()):
                widget = buttons.itemAt(i).widget()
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
        self._offer_fix_for(error.problem)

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
    def connect_libvirt(self, force: bool = False) -> None:
        """Startuje łączenie w wątku tła. Ponowne kliknięcie w trakcie nic nie robi.

        `force=False`: przy połączeniu systemowym najpierw sprawdza grupę libvirt
        (ui/window/setup.py); konto spoza grupy dostałoby od polkit pytanie o hasło.
        """
        if self._thread is not None:
            return
        if not force and self._group_blocks_connection():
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
        self._load_gpu_support()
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
        self.refresh_tray_menu()
        if self._quit_after_clone:
            self.quit_app()

    def _drop_connection(self) -> None:
        self._screen_timer.stop()
        self._generation += 1
        if self._subscription is not None:
            self._subscription.close()
            self._subscription = None
        self._abort_transfer()
        if self._connection is not None:
            # Zadania w tle mogą jeszcze używać połączenia; zamykamy je po ich końcu.
            self._tasks.wait(5000)
            self._connection.close()
            self._connection = None
        self._details_cache.clear()
        self._shots_pending.clear()
        self._cloning = ""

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
        self.refresh_tray_menu()   # wołane po każdej zmianie listy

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
                self._show_graphics(details)
                self._learn_os(details)
                self._apply_identity(details)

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
            if info.uuid == self._reselect_uuid:
                # Po zmianie nazwy libvirt zgłasza "usunięto" i "dodano": wracamy do maszyny.
                self._reselect_uuid = ""
                self.machine_list.select(info.uuid)
            if event.crashed and info.state is MachineState.SHUTOFF:
                self._show_crash(info)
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

    def _show_crash(self, info: MachineInfo) -> None:
        """Pasek po awaryjnym wyłączeniu maszyny (padł proces QEMU albo system w maszynie)."""
        log.warning("Maszyna %s wyłączyła się awaryjnie", info.name)
        text = self.tr("Maszyna „{name}” wyłączyła się awaryjnie.").format(name=info.name)
        if self._uses_spice_gl(info.uuid):
            # Starsze ustawienie 3D (OpenGL w SPICE): reset karty przy podłączonym
            # oknie ekranu kończy proces QEMU (docs/plan.md, etap 3).
            text += " " + self.tr("Przy akceleracji 3D zdarza się to przy restarcie systemu "
                                  "w maszynie, gdy otwarte jest okno ekranu (błąd QEMU). "
                                  "System w maszynie zdążył się już zamknąć.")
        text += " " + self.tr("Kliknij „Uruchom”, żeby ją włączyć.")
        self.details.show_info(info.uuid, text)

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
            if self.details.network_visible():
                self._load_network(current)
        for uuid in self.machine_list.uuids():
            info = self.machine_list.info(uuid)
            if info is not None and info.state in (MachineState.RUNNING, MachineState.PAUSED):
                self._refresh_screen(uuid)

    def _refresh_screen(self, uuid: str) -> None:
        conn = self._connection
        if conn is None or uuid in self._shots_pending or self._has_accel3d(uuid):
            return   # przy akceleracji 3D QEMU nie robi zrzutu ekranu ("no surface")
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

    # --- zamykanie ---------------------------------------------------------------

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
        if self._finish_clone_first():
            event.ignore()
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
