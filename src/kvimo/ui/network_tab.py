"""Zakładka "Sieć": karty sieciowe maszyny i sieci wirtualne na tym komputerze.

Według ekranu "Sieć" z makiety: dla każdej karty trzy rodzaje połączenia
(jak przez router, jak zwykła karta, sieć wewnętrzna), adres maszyny,
"Dodaj drugą kartę", a niżej lista sieci wirtualnych i formularz nowej sieci.
Widżety nie wołają core: wysyłają sygnały, resztę robi okno główne.
"""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import QCoreApplication, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QRadioButton, QScrollArea, QVBoxLayout, QWidget,
)

from kvimo.core.hostbridge import BRIDGE
from kvimo.core.machines import NetworkKind
from kvimo.core.networks import NetworkSummary, Nic, NicTarget
from kvimo.hw.hostnet import HostInterface, IfaceKind
from kvimo.ui import icons, theme
from kvimo.ui.vm_details import card
from kvimo.ui.widgets import ChoiceButton, ignore_wheel


def _tr(text: str) -> str:
    return QCoreApplication.translate("network", text)


@dataclass(frozen=True)
class NetworkView:
    """Wszystko, czego potrzebuje zakładka (zbierane w tle przez okno główne)."""

    nics: list[Nic]
    networks: list[NetworkSummary]
    uplink: HostInterface | None
    bridge_exists: bool
    bridge_active: bool
    suggested_subnet: str
    bridge_filtered: bool       # zapora filtruje ruch mostów (np. po Dockerze)
    running: bool


def kind_text(kind: NetworkKind) -> str:
    return {NetworkKind.NAT: _tr("z internetem (NAT)"),
            NetworkKind.INTERNAL: _tr("wewnętrzna"),
            NetworkKind.BRIDGE: _tr("most"),
            NetworkKind.OTHER: _tr("inna")}[kind]


def _button(text: str, shape: str, primary: bool = False) -> QPushButton:
    b = QPushButton(icons.icon(shape, on_accent=primary), text)
    b.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
    if primary:
        b.setProperty("primary", True)
    return b


class NicCard(QWidget):
    """Jedna karta sieciowa maszyny: rodzaj połączenia i jego warianty."""

    apply_requested = pyqtSignal(str, object)   # (MAC, NicTarget)
    remove_requested = pyqtSignal(str)          # MAC
    bridge_create_requested = pyqtSignal()
    bridge_remove_requested = pyqtSignal()

    def __init__(self, index: int, nic: Nic, view: NetworkView, removable: bool) -> None:
        super().__init__()
        self.nic = nic
        self.view = view
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame, col = card(_tr("Karta sieciowa {n}").format(n=index))
        outer.addWidget(frame)

        if nic.addresses:
            address = _tr("Adres maszyny: {ip}").format(ip=", ".join(nic.addresses))
        elif view.running:
            address = (_tr("Adres pojawi się, gdy system w maszynie połączy się z siecią.")
                       if nic.type == "network" else
                       _tr("Adres widać, gdy w maszynie działa qemu-guest-agent."))
        else:
            address = _tr("Maszyna jest wyłączona.")
        addr = QLabel(address, objectName="muted")
        addr.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        col.addWidget(addr)

        tiles = QGridLayout()
        tiles.setSpacing(12)
        self.group = QButtonGroup(self)
        wifi = view.uplink is not None and view.uplink.kind is IfaceKind.WIFI
        self.t_nat = ChoiceButton(_tr("Jak przez router"), _tr(
            "Maszyna wychodzi do internetu przez ten komputer. Z sieci domowej jej nie widać. "
            "Działa zawsze, także na Wi-Fi."))
        bridge_desc = _tr("Maszyna dostaje adres IP z domowego routera, jak osobny komputer "
                          "w sieci.")
        if wifi:
            bridge_desc += " " + _tr("Wymaga kabla. Ten komputer jest teraz na Wi-Fi.")
        self.t_bridge = ChoiceButton(_tr("Jak zwykła karta"), bridge_desc)
        self.t_bridge.setEnabled(not wifi and view.uplink is not None)
        self.t_internal = ChoiceButton(_tr("Sieć wewnętrzna"), _tr(
            "Maszyny widzą siebie nawzajem i ten komputer. Bez internetu. Dobre do testów "
            "i ćwiczeń."))
        for i, tile in enumerate((self.t_nat, self.t_bridge, self.t_internal)):
            self.group.addButton(tile)
            tiles.addWidget(tile, 0, i)
            tiles.setColumnStretch(i, 1)
        col.addLayout(tiles)

        # Warianty: która sieć NAT, który most, która sieć wewnętrzna.
        self.nat_combo = QComboBox()
        self.internal_combo = QComboBox()
        ignore_wheel(self.nat_combo)
        ignore_wheel(self.internal_combo)
        for net in view.networks:
            if net.kind is NetworkKind.NAT:
                self.nat_combo.addItem(f"{net.name} ({net.subnet})", net.name)
            elif net.kind is NetworkKind.INTERNAL:
                self.internal_combo.addItem(f"{net.name} ({net.subnet})", net.name)
        self.nat_row = self._labeled(_tr("Sieć:"), self.nat_combo)
        self.internal_row = self._labeled(_tr("Sieć wewnętrzna:"), self.internal_combo)
        self.no_internal = QLabel(_tr("Nie ma jeszcze sieci wewnętrznej. Utwórz ją niżej, "
                                      "w części „Sieci wirtualne na tym komputerze”."),
                                  objectName="cardNote")
        self.no_internal.setWordWrap(True)
        col.addWidget(self.nat_row)
        col.addWidget(self.internal_row)
        col.addWidget(self.no_internal)

        self.bridge_box = QWidget()
        bcol = QVBoxLayout(self.bridge_box)
        bcol.setContentsMargins(0, 0, 0, 0)
        bcol.setSpacing(6)
        up = view.uplink.name if view.uplink else "?"
        self.r_quick = QRadioButton(_tr("Szybko, bez zmian w systemie (karta {iface}). Ten "
                                        "komputer i maszyna nie widzą się nawzajem.").format(iface=up))
        self.r_full = QRadioButton(_tr("Pełny most: maszyna i ten komputer widzą się nawzajem. "
                                       "Wymaga mostu na tym komputerze."))
        for r in (self.r_quick, self.r_full):
            r.toggled.connect(self._update)
            bcol.addWidget(r)
        self.bridge_status = QLabel(objectName="cardNote")
        self.bridge_status.setWordWrap(True)
        bcol.addWidget(self.bridge_status)
        brow = QHBoxLayout()
        self.b_make_bridge = _button(_tr("Utwórz most na tym komputerze…"), "network")
        self.b_make_bridge.clicked.connect(self.bridge_create_requested)
        self.b_drop_bridge = _button(_tr("Usuń most…"), "trash")
        self.b_drop_bridge.clicked.connect(self.bridge_remove_requested)
        brow.addWidget(self.b_make_bridge)
        brow.addWidget(self.b_drop_bridge)
        brow.addStretch(1)
        bcol.addLayout(brow)
        col.addWidget(self.bridge_box)

        actions = QHBoxLayout()
        actions.addStretch(1)
        if removable:
            remove = _button(_tr("Usuń kartę"), "trash")
            remove.clicked.connect(lambda: self.remove_requested.emit(self.nic.mac))
            actions.addWidget(remove)
        self.b_apply = _button(_tr("Zastosuj"), "check", primary=True)
        self.b_apply.clicked.connect(self._apply)
        actions.addWidget(self.b_apply)
        col.addLayout(actions)

        self._select_current()
        self.group.buttonClicked.connect(self._update)
        self.nat_combo.currentIndexChanged.connect(self._update)
        self.internal_combo.currentIndexChanged.connect(self._update)
        self._update()

    @staticmethod
    def _labeled(text: str, widget: QWidget) -> QWidget:
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel(text))
        row.addWidget(widget, 1)
        return box

    def _current_kind(self) -> str:
        nic = self.nic
        if nic.type in ("direct", "bridge"):
            return "bridge"
        net = next((n for n in self.view.networks if n.name == nic.source), None)
        if net is not None and net.kind is NetworkKind.INTERNAL:
            return "internal"
        return "nat"

    def _select_current(self) -> None:
        kind = self._current_kind()
        {"nat": self.t_nat, "bridge": self.t_bridge, "internal": self.t_internal}[kind].setChecked(True)
        for combo in (self.nat_combo, self.internal_combo):
            i = combo.findData(self.nic.source)
            if i >= 0:
                combo.setCurrentIndex(i)
        if self.nic.type == "bridge" or (self.view.bridge_exists and self.nic.type != "direct"):
            self.r_full.setChecked(True)
        else:
            self.r_quick.setChecked(True)

    def target(self) -> NicTarget | None:
        """Wybrane podłączenie albo None, gdy wyboru nie da się teraz zastosować."""
        button = self.group.checkedButton()
        if button is self.t_nat:
            name = self.nat_combo.currentData()
            return NicTarget("network", name) if name else None
        if button is self.t_internal:
            name = self.internal_combo.currentData()
            return NicTarget("network", name) if name else None
        if button is self.t_bridge and self.view.uplink is not None:
            if self.r_full.isChecked():
                return NicTarget("bridge", BRIDGE) if self.view.bridge_active else None
            # Szybki wariant: karta fizyczna; gdy most już jest, karta siedzi w moście.
            iface = self.view.uplink.ports[0] if self.view.uplink.ports else self.view.uplink.name
            return NicTarget("direct", iface)
        return None

    def _update(self) -> None:
        button = self.group.checkedButton()
        self.nat_row.setVisible(button is self.t_nat and self.nat_combo.count() > 1)
        self.internal_row.setVisible(button is self.t_internal and self.internal_combo.count() > 0)
        self.no_internal.setVisible(button is self.t_internal and self.internal_combo.count() == 0)
        self.bridge_box.setVisible(button is self.t_bridge)
        full = self.r_full.isChecked()
        self.b_make_bridge.setVisible(full and not self.view.bridge_exists)
        self.b_drop_bridge.setVisible(full and self.view.bridge_exists)
        if self.view.bridge_active:
            status = _tr("Most {name} działa na tym komputerze.").format(name=BRIDGE)
            if self.view.bridge_filtered:
                status += " " + _tr("Uwaga: zapora tego komputera filtruje ruch mostów (często "
                                    "po instalacji Dockera), więc maszyna może nie mieć sieci.")
        elif self.view.bridge_exists:
            status = _tr("Most {name} jest skonfigurowany, ale nie działa.").format(name=BRIDGE)
        else:
            status = _tr("Na tym komputerze nie ma jeszcze mostu.")
        self.bridge_status.setText(status if full else "")
        self.bridge_status.setVisible(full)
        target = self.target()
        current = NicTarget(self.nic.type, self.nic.source)
        self.b_apply.setEnabled(target is not None and target != current)

    def _apply(self) -> None:
        target = self.target()
        if target is not None:
            self.apply_requested.emit(self.nic.mac, target)


class NetworksSection(QWidget):
    """Sieci wirtualne na tym komputerze i formularz nowej sieci."""

    create_requested = pyqtSignal(str, bool, str, bool)   # (nazwa, internet?, zakres, DHCP?)
    delete_requested = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(16)
        frame, self._list = card(_tr("Sieci wirtualne na tym komputerze"))
        col.addWidget(frame)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(8)
        self._list.addLayout(self._rows)

        form_frame, form = card(_tr("Nowa sieć wirtualna"))
        col.addWidget(form_frame)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(10)
        self.name = QLineEdit()
        self.name.setPlaceholderText(_tr("np. laboratorium"))
        self.name.setMaxLength(31)
        self.subnet = QLineEdit()
        grid.addWidget(QLabel(_tr("Nazwa")), 0, 0)
        grid.addWidget(self.name, 0, 1)
        grid.addWidget(QLabel(_tr("Zakres adresów")), 1, 0)
        grid.addWidget(self.subnet, 1, 1)
        hint = QLabel(_tr("Program podpowiada wolny zakres, który nie koliduje z siecią domową."),
                      objectName="cardNote")
        hint.setWordWrap(True)
        grid.addWidget(hint, 2, 1)
        grid.setColumnStretch(1, 1)
        form.addLayout(grid)
        kinds = QHBoxLayout()
        self.internet = QRadioButton(_tr("Z internetem"))
        self.internal = QRadioButton(_tr("Wewnętrzna"))
        self.internal.setChecked(True)
        kinds.addWidget(self.internet)
        kinds.addWidget(self.internal)
        kinds.addStretch(1)
        form.addLayout(kinds)
        self.dhcp = QCheckBox(_tr("Rozdawaj adresy automatycznie (DHCP)"))
        self.dhcp.setChecked(True)
        form.addWidget(self.dhcp)
        create = _button(_tr("Utwórz sieć"), "plus", primary=True)
        create.clicked.connect(self._create)
        form.addWidget(create, 0, Qt.AlignmentFlag.AlignLeft)

    def _create(self) -> None:
        self.create_requested.emit(self.name.text().strip(), self.internet.isChecked(),
                                   self.subnet.text().strip(), self.dhcp.isChecked())

    def set_networks(self, items: list[NetworkSummary], suggested: str) -> None:
        while self._rows.count():
            widget = self._rows.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        for net in items:
            row_widget = QWidget()
            row = QHBoxLayout(row_widget)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(16)
            name = QLabel(net.name, objectName="rowValue")
            name.setMinimumWidth(140)
            row.addWidget(name)
            parts = [kind_text(net.kind), net.subnet or "—",
                     _tr("adresy automatycznie") if net.dhcp else _tr("adresy ręcznie"),
                     _tr("{n} maszyn").format(n=len(net.machines)) if len(net.machines) != 1
                     else _tr("1 maszyna")]
            if not net.active:
                parts.append(_tr("wyłączona"))
            info = QLabel("  ·  ".join(parts), objectName="muted")
            info.setToolTip(", ".join(net.machines))
            row.addWidget(info, 1)
            remove = _button(_tr("Usuń"), "trash")
            remove.clicked.connect(lambda _=False, n=net.name: self.delete_requested.emit(n))
            row.addWidget(remove)
            self._rows.addWidget(row_widget)
        if not self.subnet.text() or self.subnet.property("suggested") == self.subnet.text():
            self.subnet.setText(suggested)
            self.subnet.setProperty("suggested", suggested)

    def reset_form(self) -> None:
        self.name.clear()
        self.subnet.clear()


class NetworkTab(QScrollArea):
    apply_requested = pyqtSignal(str, object)
    remove_requested = pyqtSignal(str)
    add_requested = pyqtSignal()
    bridge_create_requested = pyqtSignal()
    bridge_remove_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget(objectName="scrollBody")
        col = QVBoxLayout(body)
        col.setContentsMargins(0, theme.METRICS.gap, theme.METRICS.scroll_gap, 0)  # odstęp od paska przewijania
        col.setSpacing(theme.METRICS.gap)
        self.intro = QLabel(objectName="muted")
        self.intro.setWordWrap(True)
        col.addWidget(self.intro)
        self._cards = QVBoxLayout()
        self._cards.setSpacing(theme.METRICS.gap)
        col.addLayout(self._cards)
        add = _button(_tr("Dodaj drugą kartę"), "plus")
        add.clicked.connect(self.add_requested)
        self.b_add = add
        col.addWidget(add, 0, Qt.AlignmentFlag.AlignLeft)
        self.section = NetworksSection()
        col.addWidget(self.section)
        col.addStretch(1)
        self.setWidget(body)
        self.cards: list[NicCard] = []

    def set_view(self, machine: str, view: NetworkView) -> None:
        self.intro.setText(_tr("Jak maszyna {name} łączy się ze światem i jakie sieci wirtualne "
                               "są na tym komputerze.").format(name=machine))
        while self._cards.count():
            widget = self._cards.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        self.cards = []
        if not view.nics:
            self._cards.addWidget(QLabel(_tr("Ta maszyna nie ma karty sieciowej."), objectName="muted"))
        for i, nic in enumerate(view.nics, start=1):
            c = NicCard(i, nic, view, removable=len(view.nics) > 1)
            c.apply_requested.connect(self.apply_requested)
            c.remove_requested.connect(self.remove_requested)
            c.bridge_create_requested.connect(self.bridge_create_requested)
            c.bridge_remove_requested.connect(self.bridge_remove_requested)
            self._cards.addWidget(c)
            self.cards.append(c)
        self.b_add.setText(_tr("Dodaj drugą kartę") if len(view.nics) == 1 else _tr("Dodaj kartę"))
        self.section.set_networks(view.networks, view.suggested_subnet)
