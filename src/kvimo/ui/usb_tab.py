"""Urządzenia USB w oknie: zakładka "USB" i karta w "Przeglądzie".

Każde urządzenie ma przełącznik "podpięte do tej maszyny" (działa na włączonej
maszynie), a w zakładce także pole "Zawsze do tej maszyny" (reguła).
Widżety nie wołają core: wysyłają sygnały, resztę robi okno główne.
"""

from __future__ import annotations

from PyQt6.QtCore import QCoreApplication, Qt, pyqtSignal
from PyQt6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from kvimo.core.usb import UsbDevice, UsbKind
from kvimo.ui import theme
from kvimo.ui.vm_details import card
from kvimo.ui.widgets import ToggleSwitch


def _tr(text: str) -> str:
    return QCoreApplication.translate("usb", text)


def kind_text(kind: UsbKind) -> str:
    return {
        UsbKind.INPUT: _tr("klawiatura, mysz albo odbiornik"),
        UsbKind.STORAGE: _tr("pamięć USB"),
        UsbKind.CAMERA: _tr("kamera"),
        UsbKind.AUDIO: _tr("dźwięk"),
        UsbKind.OTHER: "",
    }[kind]


class UsbRow(QWidget):
    toggled = pyqtSignal(object, bool)        # (UsbDevice, podpiąć?)
    rule_changed = pyqtSignal(object, bool)   # (UsbDevice, zawsze do tej maszyny?)

    def __init__(self, dev: UsbDevice, *, attached: bool, can_toggle: bool, rule: bool,
                 note: str, with_rule: bool) -> None:
        super().__init__()
        self.dev = dev
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        text = QVBoxLayout()
        text.setSpacing(2)
        name = QLabel(dev.label)
        name.setTextFormat(Qt.TextFormat.PlainText)
        text.addWidget(name)
        if note:
            sub = QLabel(note, objectName="cardNote")
            sub.setWordWrap(True)
            text.addWidget(sub)
        row.addLayout(text, 1)
        if with_rule:
            self.rule = QCheckBox(_tr("Zawsze do tej maszyny"))
            self.rule.setChecked(rule)
            self.rule.toggled.connect(lambda on: self.rule_changed.emit(self.dev, on))
            row.addWidget(self.rule)
        self.switch = ToggleSwitch()
        self.switch.setChecked(attached)
        self.switch.setEnabled(can_toggle)
        self.switch.setAccessibleName(_tr("{name}: podpięte do maszyny").format(name=dev.label))
        # clicked, nie toggled: reagujemy tylko na użytkownika, nie na odświeżenie listy.
        self.switch.clicked.connect(lambda on: self.toggled.emit(self.dev, on))
        row.addWidget(self.switch)
        self.setMinimumHeight(48)


class UsbList(QWidget):
    """Lista urządzeń USB dla wybranej maszyny."""

    toggled = pyqtSignal(object, bool)
    rule_changed = pyqtSignal(object, bool)

    def __init__(self, *, with_rule: bool) -> None:
        super().__init__()
        self._with_rule = with_rule
        self._col = QVBoxLayout(self)
        self._col.setContentsMargins(0, 0, 0, 0)
        self._col.setSpacing(6)
        self.rows: list[UsbRow] = []

    def set_data(self, devices: list[UsbDevice], machine: str, running: bool,
                 rules: set[tuple[int, int]], names: dict[str, str]) -> None:
        """`rules`: producent i model z regułą dla TEJ maszyny; `names`: UUID -> nazwa maszyny."""
        while self._col.count():
            widget = self._col.takeAt(0).widget()
            if widget is not None:
                # Chowamy od razu: samo deleteLater zostawiało stary wiersz na chwilę
                # pod nowym i napisy mogły się nakładać.
                widget.hide()
                widget.deleteLater()
        self.rows = []
        if not devices:
            self._col.addWidget(QLabel(_tr("Nie widać żadnych urządzeń USB."), objectName="muted"))
            return
        for dev in devices:
            mine = dev.used_by == machine
            other = bool(dev.used_by) and not mine
            notes = [kind_text(dev.kind)] if kind_text(dev.kind) else []
            if other:
                notes.append(_tr("używa go maszyna „{name}”").format(
                    name=names.get(dev.used_by, "?")))
            row = UsbRow(dev, attached=mine, can_toggle=running and not other,
                         rule=dev.key in rules, note=", ".join(notes), with_rule=self._with_rule)
            row.toggled.connect(self.toggled)
            row.rule_changed.connect(self.rule_changed)
            self._col.addWidget(row)
            self.rows.append(row)


class UsbTab(QWidget):
    """Zakładka "USB": pełna lista z regułami i wyjaśnieniem."""

    def __init__(self) -> None:
        super().__init__()
        col = QVBoxLayout(self)
        col.setContentsMargins(0, theme.METRICS.gap, 0, 0)
        col.setSpacing(12)
        self.note = QLabel(objectName="muted")
        self.note.setWordWrap(True)
        col.addWidget(self.note)
        self.list = UsbList(with_rule=True)
        col.addWidget(self.list)
        hint = QLabel(_tr("„Zawsze do tej maszyny”: urządzenie podepnie się samo, gdy maszyna "
                          "wystartuje albo gdy włożysz je do komputera przy działającej maszynie. "
                          "Rozpoznawane jest po producencie i modelu."), objectName="cardNote")
        hint.setWordWrap(True)
        col.addWidget(hint)
        col.addStretch(1)

    def set_running(self, running: bool) -> None:
        self.note.setText(
            _tr("Przełącznik podpina urządzenie do maszyny. Komputer nie widzi go, dopóki go nie "
                "odepniesz albo nie wyłączysz maszyny.") if running else
            _tr("Maszyna jest wyłączona. Urządzenia podepniesz, gdy będzie działać."))


class UsbCard(QWidget):
    """Karta "Urządzenia USB" w Przeglądzie: same przełączniki, jak w makiecie."""

    def __init__(self) -> None:
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame, col = card(_tr("Urządzenia USB"))
        outer.addWidget(frame)
        self.list = UsbList(with_rule=False)
        col.addWidget(self.list)
        col.addStretch(1)
