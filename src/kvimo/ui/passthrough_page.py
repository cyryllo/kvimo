"""Strona "Karta graficzna" w ustawieniach maszyny (etap 4B).

Pokazuje, czy na tym komputerze jest karta do oddania, czy jest przygotowana
(przy vfio-pci) i czy ta maszyna ją ma. Przyciski: "Oddaj kartę tej maszynie"
i "Zabierz kartę" (tylko przy wyłączonej maszynie) albo "Otwórz Mój komputer",
gdy kartę trzeba najpierw przygotować. Dane liczy core.passthrough.view w tle.
"""

from __future__ import annotations

from PyQt6.QtCore import QCoreApplication, QSize, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from kvimo.hw.report import PCI_CLASS_3D
from kvimo.hw.vfio import CardState
from kvimo.ui import icons, theme


def _tr(text: str) -> str:
    return QCoreApplication.translate("passthrough", text)


class PassthroughPage(QWidget):
    assign_requested = pyqtSignal()
    unassign_requested = pyqtSignal()
    hardware_requested = pyqtSignal()    # "Otwórz Mój komputer…"

    def __init__(self) -> None:
        super().__init__()
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(14)
        intro = QLabel(_tr("Maszyna może dostać całą kartę graficzną na wyłączność, np. do gier "
                           "albo obliczeń. Komputer jej wtedy nie używa."), objectName="cardNote")
        intro.setWordWrap(True)
        col.addWidget(intro)
        self.status = QLabel(objectName="cardTitle")
        self.status.setWordWrap(True)
        col.addWidget(self.status)
        self.note = QLabel(objectName="cardNote")
        self.note.setWordWrap(True)
        col.addWidget(self.note)
        row = QHBoxLayout()
        row.addStretch(1)
        size = QSize(theme.METRICS.icon_size, theme.METRICS.icon_size)
        self.b_hardware = QPushButton(icons.icon("chip"), _tr("Otwórz „Mój komputer”…"))
        self.b_hardware.setIconSize(size)
        self.b_hardware.clicked.connect(self.hardware_requested)
        self.b_unassign = QPushButton(icons.icon("close"), _tr("Zabierz kartę"))
        self.b_unassign.setIconSize(size)
        self.b_unassign.clicked.connect(self.unassign_requested)
        self.b_assign = QPushButton(icons.icon("check", on_accent=True),
                                    _tr("Oddaj kartę tej maszynie"))
        self.b_assign.setProperty("primary", True)
        self.b_assign.setIconSize(size)
        self.b_assign.clicked.connect(self.assign_requested)
        for button in (self.b_hardware, self.b_unassign, self.b_assign):
            row.addWidget(button)
        col.addLayout(row)
        col.addStretch(1)
        self.set_view(None)

    def set_view(self, view: object | None) -> None:
        """Stan z core.passthrough.view (PassthroughView); None: trwa sprawdzanie."""
        for button in (self.b_hardware, self.b_unassign, self.b_assign):
            button.hide()
        if view is None:
            self.status.setText(_tr("Sprawdzam kartę graficzną…"))
            self.note.setText("")
            return
        card, name, running = view.card, view.card_name, view.running
        notes: list[str] = []
        if view.assigned:
            self.status.setText(_tr("Ta maszyna ma kartę {gpu}.").format(gpu=name or ", ".join(view.assigned)))
            if card is None or card.state is not CardState.READY:
                notes.append(_tr("Komputer jeszcze nie oddał tej karty, więc maszyna nie wystartuje. "
                                 "Przygotuj kartę w „Mój komputer” albo zabierz ją tej maszynie."))
                self.b_hardware.show()
            self.b_unassign.show()
            self.b_unassign.setEnabled(not running)
        elif card is None and view.monitor_card:
            self.status.setText(_tr("Do karty {gpu} jest podłączony monitor.").format(
                gpu=view.monitor_card))
            notes.append(_tr("Może wyświetlać pulpit, więc Kvimo jej nie odda. Przepnij monitor do "
                             "drugiej karty, a potem przygotuj tę w „Mój komputer”."))
            self.b_hardware.show()
        elif card is None:
            self.status.setText(_tr("Na tym komputerze nie ma karty, którą można oddać maszynie."))
            notes.append(_tr("Potrzebna jest druga karta graficzna, która nie wyświetla pulpitu "
                             "i ma osobną grupę IOMMU. Szczegóły są w „Mój komputer”."))
            self.b_hardware.show()
        elif card.state is CardState.READY:
            self.status.setText(_tr("Karta {gpu} jest gotowa dla maszyn.").format(gpu=name))
            self.b_assign.show()
            self.b_assign.setEnabled(not running)
        else:
            self.status.setText(_tr("Karta {gpu} nie jest jeszcze przygotowana.").format(gpu=name))
            notes.append(_tr("Komputer wciąż jej używa. Przygotuj ją w „Mój komputer” i uruchom "
                             "komputer ponownie."))
            self.b_hardware.show()
        if card is not None and card.functions and card.functions[0].pci_class >> 8 == PCI_CLASS_3D:
            notes.append(_tr("Ta karta nie ma wyjścia na monitor: obraz maszyny zostaje w oknie "
                             "Kvimo, a karta liczy w tle (np. CUDA, 3D)."))
        if running and (self.b_assign.isVisibleTo(self) or self.b_unassign.isVisibleTo(self)
                        or view.assigned or (card is not None and card.state is CardState.READY)):
            notes.append(_tr("Wyłącz maszynę, żeby to zmienić."))
        self.note.setText("\n\n".join(notes))
