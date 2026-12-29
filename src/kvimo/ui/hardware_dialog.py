"""Okno "Co potrafi mój komputer" (etap 4, jak w makiecie).

Dwie części: "Co możesz zrobić na tym komputerze" (TAK / WYMAGA ZMIANY / NIE)
i lista sprawdzeń (W porządku / Do włączenia / Niedostępne). Okno tylko
pokazuje wynik core.hardware.check; sprawdzenie robi okno główne w tle.
Teksty powstają tutaj z kodów hw/report.py, żeby przeszły przez tłumaczenia.
"""

from __future__ import annotations

from PyQt6.QtCore import QCoreApplication, QEvent, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from kvimo.hw.probe import KvmState
from kvimo.hw.vfio import CardState
from kvimo.hw.report import Item, Status, Verdict
from kvimo.ui import icons, theme
from kvimo.ui.machine_list import repolish


def _tr(text: str) -> str:
    return QCoreApplication.translate("hardware", text)


def pill_for(state: Verdict | Status) -> tuple[str, str]:
    """(rodzaj znaczka, tekst) dla odpowiedzi albo stanu sprawdzenia."""
    return {
        Verdict.YES: ("ok", _tr("TAK")),
        Verdict.NEEDS_CHANGE: ("warn", _tr("WYMAGA ZMIANY")),
        Verdict.ADVANCED: ("warn", _tr("DLA ZAAWANSOWANYCH")),
        Verdict.NO: ("off", _tr("NIE")),
        Status.OK: ("ok", _tr("W porządku")),
        Status.TO_ENABLE: ("warn", _tr("Do włączenia")),
        Status.UNAVAILABLE: ("off", _tr("Niedostępne")),
        Status.INFO: ("off", _tr("Informacja")),
    }[state]


def _opengl_problem_text(reason: str) -> str:
    return {
        "virt": _tr("Najpierw trzeba włączyć wirtualizację w procesorze."),
        "kvm_access": _tr("Najpierw trzeba naprawić dostęp maszyn do KVM."),
        "no_gpu": _tr("Nie znaleziono karty graficznej, która może rysować dla maszyn."),
        "no_qemu_gl": _tr("QEMU nie ma modułu OpenGL. W Debianie zainstaluj pakiet "
                          "qemu-system-modules-opengl."),
    }.get(reason, _tr("Nie udało się sprawdzić."))


def _sriov_text(item: Item) -> str:
    if item.state in (Verdict.YES, Status.OK):
        return _tr("Karta Intel może utworzyć do {count} kart wirtualnych dla maszyn.").format(
            count=item.params.get("count", "?"))
    if item.reason == "intel_unsupported":
        return _tr("Ta karta Intel albo jej sterownik tego nie obsługuje.")
    return _tr("Dotyczy tylko zintegrowanych kart Intel.")


def describe(item: Item, names: dict[str, str]) -> tuple[str, str]:
    """(tytuł, opis) jednego punktu raportu."""
    gpu = names.get(item.params.get("gpu", ""), item.params.get("gpu", ""))
    key, reason = item.key, item.reason
    if key == "linux3d":
        return (_tr("Linux z akceleracją 3D"),
                _tr("Karta dzielona z hostem, tryb OpenGL.") if item.state is Verdict.YES
                else _opengl_problem_text(reason))
    if key == "passthrough":
        title = _tr("Windows z własną kartą")
        if item.state is Verdict.YES:
            return title, _tr("Karta {gpu} może trafić do maszyny. Host zostaje na karcie, "
                              "która wyświetla pulpit.").format(gpu=gpu)
        return title, {
            "iommu": _tr("Karta {gpu} mogłaby trafić do maszyny, ale najpierw trzeba "
                         "włączyć IOMMU.").format(gpu=gpu),
            "monitor": _tr("Karta {gpu} może trafić do maszyny, ale najpierw odłącz od niej "
                           "monitor.").format(gpu=gpu),
            "group": _tr("Karta {gpu} dzieli grupę IOMMU z innymi urządzeniami, więc nie da "
                         "się jej bezpiecznie oddać maszynie.").format(gpu=gpu),
            "single": _tr("Ten komputer ma jedną kartę ({gpu}). Po oddaniu jej maszynie host "
                          "straci obraz na czas pracy maszyny.").format(gpu=gpu),
            "virt": _tr("Najpierw trzeba włączyć wirtualizację w procesorze."),
            "kvm_access": _tr("Najpierw trzeba naprawić dostęp maszyn do KVM."),
            "no_gpu": _tr("Nie znaleziono karty graficznej."),
        }.get(reason, "")
    if key == "sriov":
        return _tr("Podział karty Intel (SR-IOV)"), _sriov_text(item)
    if key == "virt":
        return _tr("Wirtualizacja w procesorze"), {
            "": _tr("Włączona w BIOS-ie, KVM działa."),
            "bios": _tr("Procesor jej nie zgłasza. Włącz w ustawieniach BIOS/UEFI opcję SVM "
                        "(AMD) albo VT-x (Intel)."),
            "kvm": _tr("Procesor ją ma, ale /dev/kvm jest niedostępne. Sprawdź, czy moduł "
                       "kvm jest załadowany."),
            "denied": _tr("Działa w komputerze, ale maszyny nie mają dostępu do /dev/kvm (plik ma "
                          "złą grupę albo prawa), więc żadna nie wystartuje."),
        }.get(reason, "")
    if key == "iommu":
        if item.state is Status.OK:
            return "IOMMU", _tr("Włączone, grup urządzeń: {groups}.").format(
                groups=item.params.get("groups", "?"))
        return "IOMMU", {
            "bios": _tr("Jądro działa bez IOMMU. Włącz IOMMU (AMD-Vi) w ustawieniach BIOS/UEFI."),
            "intel": _tr("Jądro działa bez IOMMU. Włącz VT-d w ustawieniach BIOS/UEFI; jeśli to "
                         "nie wystarczy, potrzebny jest parametr jądra intel_iommu=on."),
        }.get(reason, "")
    if key == "gpu":
        return _tr("Karta: {gpu}").format(gpu=gpu), {
            "host": _tr("Wyświetla pulpit hosta. Zostaje przy hoście."),
            "monitor": _tr("Ma podłączony monitor, więc może wyświetlać pulpit. Żeby oddać ją "
                           "maszynie, przepnij monitor do drugiej karty i sprawdź ponownie. "
                           "Po przygotowaniu karty i restarcie możesz podłączyć go z powrotem."),
            "free": _tr("Nie wyświetla pulpitu i ma osobną grupę IOMMU: nadaje się do oddania "
                        "maszynie."),
            "shared": _tr("Dzieli grupę IOMMU z: {members}. Razem z kartą trzeba by oddać "
                          "maszynie te urządzenia.").format(members=item.params.get("members", "")),
            "unknown": _tr("Bez IOMMU nie da się sprawdzić, czy nadaje się do oddania maszynie."),
        }.get(reason, "")
    if key == "prepare":
        title = _tr("Przygotowanie karty {gpu} dla maszyny").format(gpu=gpu)
        text = {
            "ready": _tr("Gotowa: komputer już jej nie używa, można ją oddać maszynie "
                         "(Ustawienia maszyny → Karta graficzna)."),
            "restart": _tr("Zmiany zapisane. Uruchom komputer ponownie, żeby zaczęły działać."),
            "todo": _tr("Komputer jeszcze jej używa. Kliknij „Przygotuj kartę…”, żeby ją zwolnić "
                        "dla maszyn (potrzebny restart komputera)."),
            "conflict": _tr("Taki sam identyfikator ma też: {members}. Kvimo nie może zwolnić "
                            "tylko tej jednej karty.").format(members=item.params.get("members", "")),
        }.get(reason, "")
        if item.params.get("outputs") == "no":
            text += " " + _tr("Ta karta nie ma wyjścia na monitor: obraz maszyny zostaje w oknie "
                              "Kvimo, a karta liczy w tle (np. CUDA, 3D).")
        return title, text
    if key == "opengl":
        return (_tr("Akceleracja 3D dla Linuksa (OpenGL)"),
                _tr("Działa: karta dzielona z hostem.") if item.state is Status.OK
                else _opengl_problem_text(reason))
    return key, ""


# Szerokość kolumny znaczków: ta sama we wszystkich wierszach, żeby tytuły
# zaczynały się w jednej linii (najdłuższy znaczek to "DLA ZAAWANSOWANYCH").
PILL_COLUMN = 200


class _Row(QWidget):
    """Znaczek, tytuł i opis jednego punktu."""

    def __init__(self, kind: str, label: str, title: str, text: str) -> None:
        super().__init__()
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 6, 0, 6)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(2)
        self.pill = QLabel(label, objectName="pill")
        self.pill.setProperty("kind", kind)
        repolish(self.pill)
        grid.addWidget(self.pill, 0, 0, 2, 1,
                       Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.title = QLabel(title, objectName="cardHeading")
        self.title.setWordWrap(True)
        grid.addWidget(self.title, 0, 1)
        self.text = QLabel(text, objectName="muted")
        self.text.setWordWrap(True)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        grid.addWidget(self.text, 1, 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnMinimumWidth(0, PILL_COLUMN)


class HardwareDialog(QDialog):
    """Wynik sprawdzenia komputera. `refresh_requested`: przycisk "Sprawdź ponownie"."""

    refresh_requested = pyqtSignal()
    repair_requested = pyqtSignal()   # przycisk "Napraw dostęp do KVM…"
    prepare_requested = pyqtSignal(object)   # "Przygotuj kartę…" (vfio.PassthroughCard)
    undo_requested = pyqtSignal()            # "Cofnij przygotowanie karty…"

    def __init__(self, parent: QWidget | None) -> None:
        super().__init__(parent)
        from kvimo.ui.vm_details import card   # vm_details importuje sporo okien

        self.setWindowTitle(_tr("Co potrafi mój komputer"))
        self.resize(theme.METRICS.card_width + 260, 720)
        col = QVBoxLayout(self)
        col.setContentsMargins(28, 24, 28, 20)
        col.setSpacing(12)

        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(4)
        titles.addWidget(QLabel(_tr("Co potrafi mój komputer"), objectName="cardTitle"))
        self.subtitle = QLabel(_tr("Program sprawdza sprzęt i system. Niczego nie zmienia."),
                               objectName="muted")
        self.subtitle.setWordWrap(True)
        titles.addWidget(self.subtitle)
        head.addLayout(titles, 1)
        self.b_refresh = QPushButton(icons.icon("refresh"), _tr("Sprawdź ponownie"))
        self.b_refresh.clicked.connect(self.refresh_requested)
        # Bez przycisku "Zamknij": okno ma krzyżyk na pasku tytułu.
        self.b_refresh.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
        self.b_repair = QPushButton(icons.icon("settings", on_accent=True),
                                    _tr("Napraw dostęp do KVM…"))
        self.b_repair.setProperty("primary", True)
        self.b_repair.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
        self.b_repair.clicked.connect(self.repair_requested)
        self.b_repair.hide()
        self._card = None
        self.b_prepare = QPushButton(icons.icon("settings", on_accent=True),
                                     _tr("Przygotuj kartę…"))
        self.b_prepare.setProperty("primary", True)
        self.b_prepare.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
        self.b_prepare.clicked.connect(lambda: self.prepare_requested.emit(self._card))
        self.b_prepare.hide()
        self.b_undo = QPushButton(_tr("Cofnij przygotowanie karty…"))
        self.b_undo.clicked.connect(self.undo_requested)
        self.b_undo.hide()
        head.addWidget(self.b_repair, 0, Qt.AlignmentFlag.AlignTop)
        head.addWidget(self.b_prepare, 0, Qt.AlignmentFlag.AlignTop)
        head.addWidget(self.b_undo, 0, Qt.AlignmentFlag.AlignTop)
        head.addWidget(self.b_refresh, 0, Qt.AlignmentFlag.AlignTop)
        col.addLayout(head)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self._scroll = scroll
        body = QWidget(objectName="scrollBody")
        self._body_widget = body
        self._body = QVBoxLayout(body)
        self._body.setContentsMargins(0, 0, theme.METRICS.scroll_gap, 0)
        self._body.setSpacing(theme.METRICS.gap)
        caps_card, self._caps = card(_tr("Co możesz zrobić na tym komputerze"))
        checks_card, self._checks = card(_tr("Sprawdzenia"))
        self._body.addWidget(caps_card)
        self._body.addWidget(checks_card)
        self._body.addStretch(1)
        scroll.setWidget(body)
        scroll.viewport().installEventFilter(self)
        col.addWidget(scroll, 1)
        self.rows: list[_Row] = []
        self.show_busy()

    def eventFilter(self, obj: object, event: object) -> bool:  # noqa: N802 (nazwa z Qt)
        if obj is self._scroll.viewport() and event.type() == QEvent.Type.Resize:
            self._fit_body()
        return super().eventFilter(obj, event)

    def _fit_body(self) -> None:
        """Wysokość treści dla bieżącej szerokości.

        DLACZEGO ręcznie: QScrollArea dopasowuje treść do widocznej wysokości
        i nie pyta o wysokość zawijanego tekstu, więc wiersze w drugiej karcie
        były ściśnięte i ucięte. Liczymy ją z układu (heightForWidth).
        """
        width = self._scroll.viewport().width()
        if self._body.hasHeightForWidth():
            self._body_widget.setMinimumHeight(self._body.totalHeightForWidth(width))

    def _clear(self) -> None:
        for row in self.rows:
            row.setParent(None)
            row.deleteLater()
        self.rows = []

    def show_busy(self) -> None:
        self.b_refresh.setEnabled(False)
        self.subtitle.setText(_tr("Sprawdzam komputer…"))

    def show_error(self, text: str) -> None:
        self.b_refresh.setEnabled(True)
        self.subtitle.setText(text)

    def set_state(self, state: object) -> None:
        """Pokazuje wynik core.hardware.check (HardwareState)."""
        self._clear()
        self.b_repair.setVisible(state.kvm is KvmState.DENIED)
        # Etap 4B: przygotowanie tylko z włączonym IOMMU; cofanie tylko pliku Kvimo.
        card = getattr(state, "card", None)
        self._card = card
        self.b_prepare.setVisible(card is not None and state.iommu.enabled
                                  and card.state is CardState.NOT_PREPARED)
        self.b_undo.setVisible(bool(getattr(state, "kvimo_config", False)))
        cpu = state.cpu.model or _tr("procesor nieznany")
        self.subtitle.setText(_tr("Program sprawdził sprzęt i system. Niczego nie zmienił.")
                              + "\n" + _tr("Procesor: {cpu}").format(cpu=cpu))
        for items, layout in ((state.report.capabilities, self._caps),
                              (state.report.checks, self._checks)):
            for item in items:
                kind, label = pill_for(item.state)
                title, text = describe(item, state.names)
                row = _Row(kind, label, title, text)
                layout.addWidget(row)
                self.rows.append(row)
        self._fit_body()
        # Jeszcze raz po nałożeniu stylu na nowe wiersze (czcionki i odstępy
        # z arkusza znane są dopiero przy pierwszym rysowaniu).
        QTimer.singleShot(0, self._fit_body)
        self.b_refresh.setEnabled(True)
