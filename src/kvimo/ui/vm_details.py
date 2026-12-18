"""Prawa część okna głównego: wybrana maszyna, przyciski akcji i zakładki.

Zakładki: Przegląd, Terminal, Sieć, USB, Foldery i Snapshoty. Grafika (etap 3)
jest kartą w przeglądzie, jak w makiecie.
Panel nie woła core: wysyła sygnał `action_requested`, a resztę robi okno główne.
"""

from __future__ import annotations

from PyQt6.QtCore import QCoreApplication, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea, QSizePolicy,
    QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from kvimo.core import console
from kvimo.core.machines import MachineDetails, MachineInfo, MachineState, NetworkKind
from kvimo.ui import icons, theme
from kvimo.ui.console_tips import keys_text
from kvimo.ui.machine_list import repolish, state_key, state_text

GB = 1024 ** 3


def _tr(text: str) -> str:
    return QCoreApplication.translate("vm_details", text)


def plural_pl(n: int, one: str, few: str, many: str) -> str:
    """Polska odmiana po liczbie: 1 rdzeń, 2-4 rdzenie, 5+ rdzeni (12-14 też "rdzeni")."""
    if n == 1:
        return one
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return few
    return many


def cores_text(n: int) -> str:
    return f"{n} " + plural_pl(n, _tr("rdzeń"), _tr("rdzenie"), _tr("rdzeni"))


def memory_text(mib: int) -> str:
    if mib >= 1024:
        gib = mib / 1024
        return f"{gib:.0f} GB" if gib == int(gib) else f"{gib:.1f} GB"
    return f"{mib} MB"


def size_text(size: int) -> str:
    gib = size / GB
    if gib >= 1:
        return f"{gib:.0f} GB" if abs(gib - round(gib)) < 0.05 else f"{gib:.1f} GB"
    return f"{size // (1024 ** 2)} MB"


def network_text(kind: NetworkKind | None) -> str:
    return {
        NetworkKind.NAT: _tr("Jak przez router (NAT)"),
        NetworkKind.BRIDGE: _tr("Jak zwykła karta"),
        NetworkKind.INTERNAL: _tr("Sieć wewnętrzna"),
        NetworkKind.OTHER: _tr("Inna"),
        None: _tr("Brak"),
    }[kind]


class ScreenView(QLabel):
    """Podgląd ekranu w proporcji 16:10. Bez zrzutu pokazuje krótki opis."""

    def __init__(self) -> None:
        super().__init__(objectName="screen")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setMinimumHeight(120)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self._image: QImage | None = None

    def hasHeightForWidth(self) -> bool:  # noqa: N802 (nazwa z Qt)
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return width * 10 // 16

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(320, 200)

    def show_message(self, text: str) -> None:
        self._image = None
        self.setPixmap(QPixmap())
        self.setText(text)

    def show_image(self, image: QImage) -> None:
        self._image = image
        self.setText("")
        self._render()

    def resizeEvent(self, event) -> None:  # noqa: ANN001, N802
        super().resizeEvent(event)
        self._render()

    def _render(self) -> None:
        if self._image is None or self.width() <= 0:
            return
        dpr = self.devicePixelRatioF()
        scaled = self._image.scaled(int(self.width() * dpr), int(self.height() * dpr),
                                    Qt.AspectRatioMode.KeepAspectRatio,
                                    Qt.TransformationMode.SmoothTransformation)
        pixmap = QPixmap.fromImage(scaled)
        pixmap.setDevicePixelRatio(dpr)
        self.setPixmap(pixmap)


def card(title: str, note: str = "") -> tuple[QFrame, QVBoxLayout]:
    """Biała karta z tytułem (jak sekcje w makiecie). Zwraca ramkę i jej układ."""
    frame = QFrame(objectName="card")
    layout = QVBoxLayout(frame)
    pad = theme.METRICS.card_padding
    layout.setContentsMargins(pad, pad, pad, pad)
    layout.setSpacing(12)
    head = QHBoxLayout()
    head.addWidget(QLabel(title, objectName="cardHeading"))
    head.addStretch(1)
    if note:
        head.addWidget(QLabel(note, objectName="cardNote"))
    layout.addLayout(head)
    return frame, layout


class ResourceRow(QWidget):
    def __init__(self, label: str) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel(label, objectName="rowLabel"))
        row.addStretch(1)
        self.value = QLabel("—", objectName="rowValue")
        self.value.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self.value)


class OverviewTab(QScrollArea):
    """Zakładka "Przegląd": karty Ekran i Zasoby (+ karty dokładane z zewnątrz)."""

    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        body = QWidget(objectName="scrollBody")
        self._grid = QGridLayout(body)
        self._grid.setContentsMargins(0, theme.METRICS.gap, theme.METRICS.scroll_gap, 0)  # odstęp od paska przewijania
        self._grid.setSpacing(theme.METRICS.gap)
        self.setWidget(body)

        screen_card, screen_layout = card(_tr("Ekran"), _tr("podgląd na żywo, co 5 s"))
        self.screen = ScreenView()
        screen_layout.addWidget(self.screen)
        self.screen_hint = QLabel(objectName="cardNote")
        self.screen_hint.setWordWrap(True)
        screen_layout.addWidget(self.screen_hint)

        res_card, res_layout = card(_tr("Zasoby"))
        res_layout.setSpacing(14)
        self.cpu = ResourceRow(_tr("Procesor"))
        self.memory = ResourceRow(_tr("Pamięć"))
        self.disk = ResourceRow(_tr("Dysk"))
        self.network = ResourceRow(_tr("Sieć"))
        self.firmware = ResourceRow(_tr("Uruchamianie"))
        for row in (self.cpu, self.memory, self.disk, self.network, self.firmware):
            res_layout.addWidget(row)
        res_layout.addStretch(1)

        self._grid.addWidget(screen_card, 0, 0)
        self._grid.addWidget(res_card, 0, 1)
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, 1)
        self._next = 2   # następne wolne miejsce w siatce (2 kolumny)
        self._grid.setRowStretch(10, 1)

    def add_card(self, widget: QWidget) -> None:
        self._grid.addWidget(widget, self._next // 2, self._next % 2)
        self._next += 1

    def set_details(self, details: MachineDetails) -> None:
        info = details.info
        self.cpu.value.setText(cores_text(info.vcpus))
        memory = memory_text(info.memory_mib)
        if details.memory_locked:
            memory += _tr(", zablokowana")
        self.memory.value.setText(memory)
        sizes = [d.capacity_bytes for d in details.disks if d.device == "disk"]
        known = [s for s in sizes if s]
        self.disk.value.setText(size_text(sum(known)) if known else (_tr("brak") if not sizes else "—"))
        self.network.value.setText(network_text(details.nics[0].kind if details.nics else None))
        self.firmware.value.setText("UEFI" if details.uefi else "BIOS")


def guest_tools_hint(windows: bool) -> str:
    if windows:
        return _tr("Zainstaluj w maszynie program virtio-win-guest-tools z płyty ze "
                   "sterownikami virtio-win.")
    return _tr("Zainstaluj w maszynie pakiety spice-vdagent i qemu-guest-agent, np.:\n"
               "sudo apt install spice-vdagent qemu-guest-agent")


class GuestCard(QWidget):
    """Karta "Schowek i rozdzielczość": czy działa wspólny schowek i co doinstalować."""

    enable_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame, col = card(_tr("Schowek i rozdzielczość"))
        outer.addWidget(frame)
        self.pill = QLabel(objectName="pill")
        col.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignLeft)
        self.text = QLabel(objectName="muted")
        self.text.setWordWrap(True)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        col.addWidget(self.text)
        col.addStretch(1)
        self.enable = QPushButton(icons.icon("check"), _tr("Włącz"))
        self.enable.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
        self.enable.clicked.connect(self.enable_requested)
        col.addWidget(self.enable, 0, Qt.AlignmentFlag.AlignLeft)

    def _pill(self, kind: str, text: str) -> None:
        self.pill.setProperty("kind", kind)
        self.pill.setText(text)
        self.pill.setVisible(bool(text))
        repolish(self.pill)

    def set_details(self, details: MachineDetails) -> None:
        from kvimo.core.guest import integration_from

        running = details.info.state in (MachineState.RUNNING, MachineState.PAUSED)
        g = integration_from(details.channels, details.graphics, running)
        self.enable.setVisible(g.spice_graphics and not (g.spice_channel and g.agent_channel))
        if not g.spice_graphics:
            self._pill("", "")
            self.text.setText(_tr("Ta maszyna ma ekran VNC. Wspólny schowek działa tylko "
                                  "z ekranem SPICE."))
        elif not g.spice_channel:
            self._pill("warn", _tr("Wyłączone"))
            self.text.setText(_tr("Wspólny schowek i dopasowanie rozdzielczości do okna są "
                                  "wyłączone w ustawieniach tej maszyny."))
        elif g.spice_connected:
            self._pill("ok", _tr("Działa"))
            self.text.setText(_tr("Wspólny schowek i dopasowanie rozdzielczości do okna "
                                  "są aktywne."))
        elif running:
            self._pill("warn", _tr("Brakuje programu w maszynie"))
            # Program bywa zainstalowany, ale nie działa: np. kanał dodany na żywo,
            # a usługa agenta w maszynie startuje tylko przy starcie systemu.
            self.text.setText(guest_tools_hint(details.is_windows) + "\n"
                              + _tr("Jeśli program już jest, uruchom maszynę ponownie."))
        else:
            self._pill("", "")
            self.text.setText(_tr("Zadziała po uruchomieniu maszyny, jeśli jest w niej "
                                  "odpowiedni program.") + "\n" + guest_tools_hint(details.is_windows))


class VmDetails(QWidget):
    """Panel wybranej maszyny. `action_requested(nazwa)`: open_screen, start, pause,
    resume, shutdown, force_off, delete. `snapshot_requested(akcja, nazwa)`: create,
    revert, delete."""

    action_requested = pyqtSignal(str)
    snapshot_requested = pyqtSignal(str, str)
    guest_channels_requested = pyqtSignal()
    usb_toggled = pyqtSignal(object, bool)        # (UsbDevice, podpiąć?)
    usb_rule_changed = pyqtSignal(object, bool)   # (UsbDevice, zawsze do tej maszyny?)
    share_add_requested = pyqtSignal()
    share_remove_requested = pyqtSignal(str)      # tag folderu

    def __init__(self, window: object = None) -> None:
        super().__init__()
        pad = theme.METRICS.page_padding
        col = QVBoxLayout(self)
        col.setContentsMargins(pad, pad, pad, pad)
        col.setSpacing(20)

        # Nagłówek: nazwa, stan, przyciski
        head = QHBoxLayout()
        head.setSpacing(12)
        names = QVBoxLayout()
        names.setSpacing(4)
        self.title = QLabel(objectName="vmTitle")
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.state = QLabel(objectName="vmState")
        names.addWidget(self.title)
        names.addWidget(self.state)
        head.addLayout(names, 1)

        def button(text: str, shape: str, action: str, primary: bool = False) -> QPushButton:
            b = QPushButton(icons.icon(shape, on_accent=primary), text)
            b.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
            if primary:
                b.setProperty("primary", True)
            b.clicked.connect(lambda: self.action_requested.emit(action))
            head.addWidget(b)
            return b

        self.b_open = button(_tr("Otwórz ekran"), "monitor", "open_screen", primary=True)
        self.b_open.setToolTip(_tr("Ekran w osobnym oknie. {keys} zwalnia mysz i klawiaturę, "
                                   "{full} przełącza pełny ekran.").format(
            keys=keys_text(console.RELEASE_KEYS), full=keys_text(console.FULLSCREEN_KEYS)))
        self.b_start = button(_tr("Uruchom"), "play", "start", primary=True)
        self.b_resume = button(_tr("Wznów"), "play", "resume")
        self.b_pause = button(_tr("Wstrzymaj"), "pause", "pause")
        self.b_shutdown = button(_tr("Wyłącz"), "power", "shutdown")
        self.b_force = button(_tr("Wymuś wyłączenie"), "stop", "force_off")
        self.b_delete = button(_tr("Usuń"), "trash", "delete")

        # Menu "więcej" przy działającej maszynie: rzadkie i groźne akcje schowane.
        self.b_more = QToolButton(objectName="action")
        self.b_more.setText("⋯")
        self.b_more.setToolTip(_tr("Więcej akcji"))
        self.b_more.setAccessibleName(_tr("Więcej akcji"))
        self.b_more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.b_more)
        self.a_force = menu.addAction(icons.icon("stop"), _tr("Wymuś wyłączenie"),
                                      lambda: self.action_requested.emit("force_off"))
        menu.addAction(icons.icon("monitor"), _tr("Pomoc: okno ekranu"),
                       lambda: self.action_requested.emit("screen_help"))
        self.b_more.setMenu(menu)
        head.addWidget(self.b_more)
        col.addLayout(head)

        # Ramka po "Wyłącz": system gościa może prośbę zignorować.
        self.banner = QFrame(objectName="banner")
        banner_row = QHBoxLayout(self.banner)
        banner_row.setContentsMargins(16, 10, 12, 10)
        banner_text = QLabel(_tr("Wysłano prośbę o wyłączenie. Jeśli system w maszynie nie "
                                 "reaguje, możesz wymusić wyłączenie."), objectName="muted")
        banner_text.setWordWrap(True)
        banner_row.addWidget(banner_text, 1)
        force = QPushButton(icons.icon("stop"), _tr("Wymuś wyłączenie"))
        force.clicked.connect(lambda: self.action_requested.emit("force_off"))
        banner_row.addWidget(force)
        self.banner.hide()
        col.addWidget(self.banner)

        # Ogólny pasek informacji (np. pomocnik instalatora Windows).
        self.info_banner = QLabel(objectName="infoBanner")
        self.info_banner.setWordWrap(True)
        self.info_banner.hide()
        self._info_uuid = ""
        self._info_timer = QTimer(self)
        self._info_timer.setSingleShot(True)
        self._info_timer.timeout.connect(self.info_banner.hide)
        col.addWidget(self.info_banner)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.overview = OverviewTab()
        self.tabs.addTab(self.overview, _tr("Przegląd"))
        # Import tutaj: snapshots_tab korzysta z funkcji tego modułu (card, plural_pl).
        from kvimo.ui.snapshots_tab import SnapshotsCard, SnapshotsTab
        from kvimo.ui.shares_tab import SharesCard, SharesTab
        from kvimo.ui.usb_tab import UsbCard, UsbTab
        # Karty w kolejności z makiety: Ekran, Zasoby, Grafika, USB, Foldery, Snapshoty,
        # a na końcu schowek (nowa karta etapu 2).
        from kvimo.ui.graphics_card import GraphicsCard
        self.graphics_card = GraphicsCard()
        self.overview.add_card(self.graphics_card)
        self.usb_card = UsbCard()
        self.overview.add_card(self.usb_card)
        from kvimo.ui.iso_library import CdDrivesCard
        self.cd_card = CdDrivesCard()
        self.overview.add_card(self.cd_card)
        self.shares_card = SharesCard()
        self.shares_card.add_requested.connect(self.share_add_requested)
        self.overview.add_card(self.shares_card)
        self.snapshots_card = SnapshotsCard()
        self.snapshots_card.requested.connect(self.snapshot_requested)
        self.overview.add_card(self.snapshots_card)
        self.guest_card = GuestCard()
        self.guest_card.enable_requested.connect(self.guest_channels_requested)
        self.overview.add_card(self.guest_card)

        from kvimo.ui.network_tab import NetworkTab
        from kvimo.ui.terminal_tab import TerminalTab
        self.terminal_tab = TerminalTab(window)
        self.tabs.addTab(self.terminal_tab, _tr("Terminal"))
        self.network_tab = NetworkTab()
        self.tabs.addTab(self.network_tab, _tr("Sieć"))
        self.usb_tab = UsbTab()
        self.tabs.addTab(self.usb_tab, _tr("USB"))
        self.shares_tab = SharesTab()
        self.shares_tab.add_requested.connect(self.share_add_requested)
        self.shares_tab.remove_requested.connect(self.share_remove_requested)
        self.tabs.addTab(self.shares_tab, _tr("Foldery"))
        self.snapshots_tab = SnapshotsTab()
        self.snapshots_tab.requested.connect(self.snapshot_requested)
        self.tabs.addTab(self.snapshots_tab, _tr("Snapshoty"))
        for usb_list in (self.usb_card.list, self.usb_tab.list):
            usb_list.toggled.connect(self.usb_toggled)
            usb_list.rule_changed.connect(self.usb_rule_changed)
        col.addWidget(self.tabs, 1)

        self.info: MachineInfo | None = None

    # --- stan ------------------------------------------------------------------

    def set_info(self, info: MachineInfo) -> None:
        """Nazwa, stan i widoczne przyciski dla stanu maszyny."""
        changed_machine = self.info is None or self.info.uuid != info.uuid
        self.info = info
        self.title.setText(info.name)
        self.state.setText(state_text(info.state))
        self.state.setProperty("state", state_key(info.state))
        repolish(self.state)

        s = info.state
        running, paused, off = (s is MachineState.RUNNING, s is MachineState.PAUSED,
                                s is MachineState.SHUTOFF)
        self.b_open.setVisible(running or paused)
        self.b_start.setVisible(off)
        self.b_resume.setVisible(paused)
        self.b_pause.setVisible(running)
        self.b_shutdown.setVisible(running)
        # Wstrzymana maszyna nie odbierze prośby o wyłączenie, więc tylko wymuszenie.
        self.b_force.setVisible(paused or s is MachineState.OTHER)
        self.b_more.setVisible(running or paused)
        self.a_force.setVisible(running)   # przy wstrzymanej jest osobny przycisk
        self.b_delete.setVisible(off)
        if changed_machine or not running:
            self.banner.hide()
        if changed_machine:
            self.info_banner.setVisible(info.uuid == self._info_uuid and bool(self.info_banner.text()))

        if not (running or paused):
            self.overview.screen.show_message(_tr("Maszyna jest wyłączona."))
            self.overview.screen_hint.setText(_tr('Kliknij "Uruchom", żeby ją włączyć.'))
        else:
            if changed_machine:
                self.overview.screen.show_message(_tr("Pobieram obraz ekranu…"))
            self.overview.screen_hint.setText(
                _tr('Kliknij "Otwórz ekran", żeby pracować w maszynie. {keys} zwalnia mysz '
                    "i klawiaturę.").format(keys=keys_text(console.RELEASE_KEYS)))

    def set_details(self, details: MachineDetails) -> None:
        if self.info is not None and details.info.uuid == self.info.uuid:
            self.set_info(details.info)
            self.overview.set_details(details)
            self.guest_card.set_details(details)
            if details.accel3d and details.info.state in (MachineState.RUNNING,
                                                           MachineState.PAUSED):
                # QEMU nie robi zrzutu ekranu karty 3D (obraz powstaje na karcie hosta).
                self.overview.screen.show_message(
                    _tr("Podgląd ekranu nie działa przy akceleracji 3D.\nKliknij "
                        "„Otwórz ekran”, żeby zobaczyć maszynę."))

    def set_usb(self, devices: list, rules: set, names: dict) -> None:
        """Lista USB dla wybranej maszyny (rules: producent/model z regułą dla niej)."""
        if self.info is None:
            return
        running = self.info.state in (MachineState.RUNNING, MachineState.PAUSED)
        for usb_list in (self.usb_card.list, self.usb_tab.list):
            usb_list.set_data(devices, self.info.uuid, running, rules, names)
        self.usb_tab.set_running(running)

    def set_shares(self, uuid: str, items: list, windows: bool) -> None:
        if self.info is not None and self.info.uuid == uuid:
            self.shares_card.list.set_shares(items)
            self.shares_tab.set_shares(items, windows)

    def set_snapshots(self, uuid: str, items: list) -> None:
        if self.info is not None and self.info.uuid == uuid:
            self.snapshots_card.set_snapshots(items)
            self.snapshots_tab.set_snapshots(items)

    def show_info(self, uuid: str, text: str, hide_after_ms: int = 0) -> None:
        """Pasek informacji dla maszyny `uuid` (znika przy wyborze innej maszyny)."""
        self._info_uuid = uuid
        self.info_banner.setText(text)
        self.info_banner.setVisible(self.info is not None and self.info.uuid == uuid)
        self._info_timer.stop()
        if hide_after_ms:
            self._info_timer.start(hide_after_ms)

    def show_shutdown_banner(self) -> None:
        self.banner.show()

    def set_screenshot(self, uuid: str, image: QImage) -> None:
        if self.info is not None and self.info.uuid == uuid and self.info.state in (
                MachineState.RUNNING, MachineState.PAUSED):
            self.overview.screen.show_image(image)
