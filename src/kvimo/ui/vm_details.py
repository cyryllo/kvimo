"""Prawa część okna głównego: wybrana maszyna, przyciski akcji i widoki.

Widoki: Szczegóły (lista parametrów w sekcjach), Snapshoty i Terminal. Ustawienia
maszyny są w osobnym oknie z listą stron (ui/machine_settings.py).
Panel nie woła core: wysyła sygnał `action_requested`, a resztę robi okno główne.
"""

from __future__ import annotations

from PyQt6.QtCore import QCoreApplication, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap, QWheelEvent
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy,
    QTabBar, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from kvimo.core import console
from kvimo.core.machines import MachineDetails, MachineInfo, MachineState, NetworkKind
from kvimo.ui import icons, theme
from kvimo.ui.console_tips import keys_text
from kvimo.ui.vm_summary import (
    PAGE_DISPLAY, PAGE_GENERAL, PAGE_GPU, PAGE_GUEST, PAGE_NETWORK, PAGE_SHARES, PAGE_STORAGE,
    PAGE_SYSTEM, PAGE_USB,
)
from kvimo.ui.machine_list import machine_state_text, repolish, state_key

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


class _TabBar(QTabBar):
    """Pasek zakładek, na którym kółko myszy nic nie robi.

    DLACZEGO: Qt przełącza kółkiem zakładki. Kto przewijał Szczegóły z myszą przy
    górnej krawędzi, lądował niechcący w Snapshotach albo Terminalu.
    """

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 (nazwa z Qt)
        event.accept()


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
    """Biała karta z tytułem (jak sekcje w makiecie). Zwraca ramkę i jej układ.

    Pusty `title` i `note`: karta bez nagłówka (np. strona okna ustawień ma już tytuł).
    """
    frame = QFrame(objectName="card")
    layout = QVBoxLayout(frame)
    pad = theme.METRICS.card_padding
    layout.setContentsMargins(pad, pad, pad, pad)
    layout.setSpacing(12)
    if title or note:
        head = QHBoxLayout()
        head.addWidget(QLabel(title, objectName="cardHeading"))
        head.addStretch(1)
        if note:
            head.addWidget(QLabel(note, objectName="cardNote"))
        layout.addLayout(head)
    return frame, layout


def guest_tools_hint(windows: bool) -> str:
    if windows:
        return _tr("Zainstaluj w maszynie program virtio-win-guest-tools z płyty ze "
                   "sterownikami virtio-win.")
    return _tr("Zainstaluj w maszynie pakiety spice-vdagent i qemu-guest-agent, np.:\n"
               "sudo apt install spice-vdagent qemu-guest-agent")


class GuestCard(QWidget):
    """Karta "Schowek" (wspólny schowek i dopasowanie rozdzielczości): czy działa wspólny schowek i co doinstalować."""

    enable_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame, col = card("")   # tytuł daje strona okna ustawień
        outer.addWidget(frame)
        outer.addStretch(1)     # ramka tak wysoka jak treść, bez pustego pola pod nią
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
    """Panel wybranej maszyny: nagłówek z akcjami i widoki Szczegóły, Snapshoty, Terminal.

    Ustawienia (system, ekran, dyski i napędy, sieć, USB, foldery, schowek) są
    w osobnym oknie "Ustawienia maszyny" (ui/machine_settings.py).
    Widżety stron (np. `network_tab`, `cd_card`) są polami tej klasy, więc okno
    główne obsługuje je tak jak wcześniej.

    Sygnały: `action_requested(nazwa)`: open_screen, start, pause, resume, reboot,
    reset, shutdown, force_off, clone, make_template, unmake_template,
    delete, screen_help. `snapshot_requested(akcja, nazwa)`: create,
    revert, delete.
    """

    action_requested = pyqtSignal(str)
    snapshot_requested = pyqtSignal(str, str)
    guest_channels_requested = pyqtSignal()
    usb_toggled = pyqtSignal(object, bool)        # (UsbDevice, podpiąć?)
    usb_rule_changed = pyqtSignal(object, bool)   # (UsbDevice, zawsze do tej maszyny?)
    share_add_requested = pyqtSignal()
    share_remove_requested = pyqtSignal(str)      # tag folderu
    resources_change_requested = pyqtSignal(int, int)   # (rdzenie, pamięć MiB)
    rename_requested = pyqtSignal(str)            # nowa nazwa maszyny
    autostart_requested = pyqtSignal(bool)        # start razem z komputerem
    note_requested = pyqtSignal(str)              # nowa treść notatki
    os_requested = pyqtSignal(str)                # system maszyny wybrany z listy
    tpm_requested = pyqtSignal(bool)              # dodanie albo usunięcie modułu TPM
    host_resources_needed = pyqtSignal()          # strona System potrzebuje danych komputera
    gpu_page_shown = pyqtSignal()                 # strona Karta graficzna (etap 4B) potrzebuje danych
    apps_shown = pyqtSignal()                     # zakładka Programy (Windows): trzeba ją wczytać
    network_shown = pyqtSignal()                  # otwarto stronę Sieć: trzeba ją wczytać

    def __init__(self, window: object = None) -> None:
        super().__init__()
        pad = theme.METRICS.page_padding
        col = QVBoxLayout(self)
        col.setContentsMargins(pad, pad, pad, pad)
        col.setSpacing(16)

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

        # Pasek akcji: ikona nad krótkim podpisem, zwarty.
        tools = QHBoxLayout()
        tools.setSpacing(2)
        head.addLayout(tools)

        def tool(text: str, shape: str, primary: bool = False) -> QToolButton:
            b = QToolButton(objectName="tool")
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setIcon(icons.icon(shape, accent=primary))
            b.setIconSize(QSize(theme.METRICS.tool_icon_size, theme.METRICS.tool_icon_size))
            b.setText(text)
            b.setProperty("primary", primary)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            tools.addWidget(b)
            return b

        def button(text: str, shape: str, action: str, primary: bool = False) -> QToolButton:
            b = tool(text, shape, primary)
            b.clicked.connect(lambda: self.action_requested.emit(action))
            return b

        self.b_open = button(_tr("Otwórz ekran"), "monitor", "open_screen", primary=True)
        self.b_open.setToolTip(_tr("Ekran w osobnym oknie. {keys} zwalnia mysz i klawiaturę, "
                                   "{full} przełącza pełny ekran.").format(
            keys=keys_text(console.RELEASE_KEYS), full=keys_text(console.FULLSCREEN_KEYS)))
        self.b_start = button(_tr("Uruchom"), "play", "start", primary=True)
        self.b_create = button(_tr("Utwórz maszynę"), "plus", "clone", primary=True)
        self.b_create.setToolTip(_tr("Nowa maszyna na podstawie tego szablonu."))
        self.b_resume = button(_tr("Wznów"), "play", "resume")
        self.b_pause = button(_tr("Wstrzymaj"), "pause", "pause")
        self.b_reboot = button(_tr("Restart"), "refresh", "reboot")
        self.b_reboot.setToolTip(_tr("Prosi system w maszynie o ponowne uruchomienie."))
        self.b_shutdown = button(_tr("Wyłącz"), "power", "shutdown")
        self.b_shutdown.setToolTip(_tr("Prosi system w maszynie o wyłączenie."))
        self.b_force = button(_tr("Wymuś wyłączenie"), "stop", "force_off")
        self.b_settings = tool(_tr("Ustawienia"), "settings")
        self.b_settings.setToolTip(_tr("Procesor, pamięć, ekran, dyski i napędy, sieć, USB, "
                                       "foldery wspólne"))
        self.b_settings.clicked.connect(lambda: self.open_settings(PAGE_GENERAL))
        self.b_clone = button(_tr("Klonuj"), "copy", "clone")
        self.b_clone.setToolTip(_tr("Tworzy niezależną kopię maszyny razem z dyskami."))
        self.b_delete = button(_tr("Usuń"), "trash", "delete")

        # Menu "Więcej": rzadkie i groźne akcje schowane.
        self.b_more = tool(_tr("Więcej"), "more")
        self.b_more.setToolTip(_tr("Więcej akcji"))
        self.b_more.setAccessibleName(_tr("Więcej akcji"))
        self.b_more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.b_more)
        self.a_rdp = menu.addAction(icons.icon("monitor"), _tr("Otwórz przez RDP"),
                                    lambda: self.action_requested.emit("open_rdp"))
        self.a_reset = menu.addAction(icons.icon("refresh"), _tr("Wymuś ponowne uruchomienie"),
                                      lambda: self.action_requested.emit("reset"))
        self.a_force = menu.addAction(icons.icon("stop"), _tr("Wymuś wyłączenie"),
                                      lambda: self.action_requested.emit("force_off"))
        self.a_export = menu.addAction(icons.icon("folder"), _tr("Eksportuj do plików…"),
                                       lambda: self.action_requested.emit("export"))
        self.a_template = menu.addAction(icons.icon("copy"), _tr("Zmień w szablon…"),
                                         lambda: self.action_requested.emit("make_template"))
        self.a_untemplate = menu.addAction(
            icons.icon("restore"), _tr("Zmień z powrotem w zwykłą maszynę"),
            lambda: self.action_requested.emit("unmake_template"))
        menu.addAction(icons.icon("monitor"), _tr("Pomoc: okno ekranu"),
                       lambda: self.action_requested.emit("screen_help"))
        self.b_more.setMenu(menu)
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

        # Ogólny pasek informacji (np. pomocnik instalatora Windows, awaria maszyny).
        self.info_banner = QLabel(objectName="infoBanner")
        self.info_banner.setWordWrap(True)
        self.info_banner.hide()
        self._info_uuid = ""
        self._info_timer = QTimer(self)
        self._info_timer.setSingleShot(True)
        self._info_timer.timeout.connect(self.info_banner.hide)
        col.addWidget(self.info_banner)

        # Widoki: Szczegóły (lista parametrów), Snapshoty, Terminal.
        from kvimo.ui.network_tab import NetworkTab
        from kvimo.ui.shares_tab import SharesTab
        from kvimo.ui.snapshots_tab import SnapshotsTab
        from kvimo.ui.terminal_tab import TerminalTab
        from kvimo.ui.usb_tab import UsbTab
        from kvimo.ui.vm_summary import SummaryView

        self.tabs = QTabWidget()
        self.tabs.setTabBar(_TabBar())
        self.tabs.setDocumentMode(True)
        self.summary = SummaryView()
        self.summary.settings_requested.connect(self.open_settings)
        self.tabs.addTab(self.summary, _tr("Szczegóły"))
        self.snapshots_tab = SnapshotsTab()
        self.snapshots_tab.requested.connect(self.snapshot_requested)
        self.tabs.addTab(self.snapshots_tab, _tr("Snapshoty"))
        self.terminal_tab = TerminalTab(window)
        self.tabs.addTab(self.terminal_tab, _tr("Terminal"))
        from kvimo.ui.apps_page import AppsPage
        self.apps_page = AppsPage()
        self.tabs.addTab(self.apps_page, _tr("Programy"))
        self.tabs.setTabVisible(self.tabs.indexOf(self.apps_page), False)   # tylko Windows
        self.tabs.currentChanged.connect(self._load_apps_if_shown)
        col.addWidget(self.tabs, 1)

        # Strony okna ustawień (te same widżety, które wcześniej były kartami i zakładkami).
        from kvimo.ui.graphics_card import GraphicsCard
        from kvimo.ui.iso_library import CdDrivesCard
        from kvimo.ui.disks_card import DisksCard
        from kvimo.ui.machine_settings import (
            GeneralPage, MachineSettingsDialog, StoragePage, SystemPage,
        )
        self.general_page = GeneralPage()
        self.general_page.rename_requested.connect(self.rename_requested)
        self.general_page.autostart_requested.connect(self.autostart_requested)
        self.general_page.note_requested.connect(self.note_requested)
        self.general_page.os_requested.connect(self.os_requested)
        self.system_page = SystemPage()
        self.system_page.save_requested.connect(self.resources_change_requested)
        self.system_page.tpm_requested.connect(self.tpm_requested)
        self.graphics_card = GraphicsCard()
        self.cd_card = CdDrivesCard()
        self.disks_card = DisksCard()
        self.storage_page = StoragePage(self.disks_card, self.cd_card)
        self.network_tab = NetworkTab()
        self.usb_tab = UsbTab()
        self.usb_tab.list.toggled.connect(self.usb_toggled)
        self.usb_tab.list.rule_changed.connect(self.usb_rule_changed)
        self.shares_tab = SharesTab()
        self.shares_tab.add_requested.connect(self.share_add_requested)
        self.shares_tab.remove_requested.connect(self.share_remove_requested)
        self.guest_card = GuestCard()
        self.guest_card.enable_requested.connect(self.guest_channels_requested)
        from kvimo.ui.passthrough_page import PassthroughPage
        self.passthrough_page = PassthroughPage()
        self.settings_dialog = MachineSettingsDialog(self, [
            (PAGE_GENERAL, _tr("Ogólne"), self.general_page, "info"),
            (PAGE_SYSTEM, _tr("System"), self.system_page, "chip"),
            (PAGE_DISPLAY, _tr("Ekran"), self.graphics_card, "monitor"),
            (PAGE_GPU, _tr("Karta graficzna"), self.passthrough_page, "chip"),
            (PAGE_STORAGE, _tr("Dyski i napędy"), self.storage_page, "disc"),
            (PAGE_NETWORK, _tr("Sieć"), self.network_tab, "network"),
            (PAGE_USB, _tr("USB"), self.usb_tab, "usb"),
            (PAGE_SHARES, _tr("Foldery wspólne"), self.shares_tab, "folder"),
            (PAGE_GUEST, _tr("Schowek"), self.guest_card, "clipboard"),
        ])
        self.settings_dialog.page_shown.connect(self._on_settings_page)

        self.info: MachineInfo | None = None
        # Karty z komputera oddane pokazywanej maszynie (do ostrzeżenia przy wymuszaniu).
        self.host_cards: tuple[str, ...] = ()

    # --- okno ustawień ---------------------------------------------------------------

    def open_settings(self, page: str) -> None:
        if self.info is None:
            return
        self.settings_dialog.set_machine(self.info.name)
        self.settings_dialog.open_page(page)

    def _load_apps_if_shown(self) -> None:
        if self.tabs.currentWidget() is self.apps_page and self.info is not None:
            self.apps_shown.emit()

    def _on_settings_page(self, key: str) -> None:
        if key == PAGE_NETWORK:
            self.network_shown.emit()
        elif key == PAGE_SYSTEM:
            self.host_resources_needed.emit()
        elif key == PAGE_GPU:
            self.passthrough_page.set_view(None)
            self.gpu_page_shown.emit()

    def network_visible(self) -> bool:
        """Czy użytkownik patrzy na stronę Sieć (adresy IP warto wtedy odświeżać)."""
        return (self.settings_dialog.isVisible()
                and self.settings_dialog.current_key() == PAGE_NETWORK)

    def set_host_resources(self, host: object) -> None:
        self.system_page.set_host(host)

    # --- stan ------------------------------------------------------------------

    def set_info(self, info: MachineInfo) -> None:
        """Nazwa, stan i widoczne przyciski dla stanu maszyny."""
        changed_machine = self.info is None or self.info.uuid != info.uuid
        changed_state = self.info is None or self.info.state != info.state
        self.info = info
        if changed_machine:
            self.host_cards = ()      # nowe przyjdą z set_details()
        self.tabs.setTabVisible(self.tabs.indexOf(self.apps_page), info.is_windows)
        if changed_machine or changed_state:
            self._load_apps_if_shown()
        self.title.setText(info.name)
        self.state.setText(machine_state_text(info))
        self.state.setProperty("state", state_key(info.state))
        repolish(self.state)
        self.summary.set_info(info, machine_state_text(info))
        if self.settings_dialog.isVisible():
            self.settings_dialog.set_machine(info.name)

        s = info.state
        running, paused, off = (s is MachineState.RUNNING, s is MachineState.PAUSED,
                                s is MachineState.SHUTOFF)
        self.b_open.setVisible(running or paused)
        self.b_start.setVisible(off and not info.template)
        self.b_create.setVisible(off and info.template)
        self.b_resume.setVisible(paused)
        self.b_pause.setVisible(running)
        self.b_reboot.setVisible(running)
        self.b_shutdown.setVisible(running)
        # Wstrzymana maszyna nie odbierze prośby o wyłączenie, więc tylko wymuszenie.
        self.b_force.setVisible(paused or s is MachineState.OTHER)
        self.b_more.setVisible(running or paused or off)
        self.a_rdp.setVisible(running and info.is_windows)
        self.a_export.setVisible(off)
        self.a_template.setVisible(off and not info.template)
        self.a_untemplate.setVisible(off and info.template)
        self.a_force.setVisible(running)   # przy wstrzymanej jest osobny przycisk
        self.a_reset.setVisible(running or paused)
        self.b_clone.setVisible(off and not info.template)
        self.b_delete.setVisible(off)
        if changed_machine or not running:
            self.banner.hide()
        if changed_machine:
            self.info_banner.setVisible(info.uuid == self._info_uuid and bool(self.info_banner.text()))

        screen, hint = self.summary.screen, self.summary.screen_hint
        if off and info.template:
            screen.show_message(_tr("To jest szablon."))
            hint.setText(_tr("Kliknij „Utwórz maszynę”, żeby zrobić z niego nową maszynę."))
        elif not (running or paused):
            screen.show_message(_tr("Maszyna jest wyłączona."))
            hint.setText(_tr('Kliknij "Uruchom", żeby ją włączyć.'))
        else:
            if changed_machine:
                screen.show_message(_tr("Pobieram obraz ekranu…"))
            hint.setText(_tr('Kliknij "Otwórz ekran", żeby pracować w maszynie. {keys} '
                             "zwalnia mysz i klawiaturę.").format(
                keys=keys_text(console.RELEASE_KEYS)))

    def set_details(self, details: MachineDetails) -> None:
        if self.info is None or details.info.uuid != self.info.uuid:
            return
        self.set_info(details.info)
        self.host_cards = details.host_cards
        self.summary.set_details(details, machine_state_text(details.info))
        self.guest_card.set_details(details)
        self.shares_tab.set_windows(details.is_windows)
        self.general_page.set_details(details)
        self.storage_page.set_details(details)
        self.system_page.set_details(details)
        if details.accel3d and details.info.state in (MachineState.RUNNING, MachineState.PAUSED):
            # QEMU nie robi zrzutu ekranu karty 3D (obraz powstaje na karcie hosta).
            self.summary.screen.show_message(
                _tr("Podgląd ekranu nie działa przy akceleracji 3D.\nKliknij "
                    "„Otwórz ekran”, żeby zobaczyć maszynę."))

    def set_graphics(self, details: MachineDetails, support: object) -> None:
        """Karta "Ekran" w ustawieniach i wiersz Grafika w Szczegółach."""
        if self.info is None or details.info.uuid != self.info.uuid:
            return
        self.graphics_card.set_state(details, support)
        if details.accel3d:
            gpu = getattr(support, "gpu", None)
            text = (_tr("Akceleracja 3D (OpenGL) na karcie {gpu}").format(gpu=gpu.label)
                    if gpu is not None else _tr("Akceleracja 3D (OpenGL)"))
            if details.spice_gl:
                text += _tr(", starsze ustawienie")
        else:
            text = _tr("Zwykła")
        memory = (_tr("{mb} MB").format(mb=details.vgamem_kib // 1024)
                  if details.video_model == "qxl" and details.vgamem_kib else "")
        self.summary.set_graphics(text, memory, details.host_cards)

    def set_usb(self, devices: list, rules: set, names: dict) -> None:
        """Lista USB dla wybranej maszyny (rules: producent/model z regułą dla niej)."""
        if self.info is None:
            return
        running = self.info.state in (MachineState.RUNNING, MachineState.PAUSED)
        self.usb_tab.list.set_data(devices, self.info.uuid, running, rules, names)
        self.usb_tab.set_running(running)
        self.summary.set_usb([d.label for d in devices if d.used_by == self.info.uuid])

    def set_shares(self, uuid: str, items: list, windows: bool) -> None:
        if self.info is not None and self.info.uuid == uuid:
            self.shares_tab.set_shares(items, windows)
            self.summary.set_shares(items)

    def set_snapshots(self, uuid: str, items: list) -> None:
        if self.info is not None and self.info.uuid == uuid:
            self.snapshots_tab.set_snapshots(items)

    def set_drives(self, uuid: str, drives: list) -> None:
        if self.info is not None and self.info.uuid == uuid:
            self.cd_card.set_drives(drives)
            self.summary.set_drives(drives)

    def set_addresses(self, uuid: str, addresses: list[str]) -> None:
        if self.info is not None and self.info.uuid == uuid:
            self.summary.set_addresses(addresses)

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
            self.summary.screen.show_image(image)
