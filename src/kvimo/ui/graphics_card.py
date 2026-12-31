"""Karta "Grafika" w przeglądzie maszyny i okno wyboru trybu (etap 3).

Jak w makiecie: znaczek "Akceleracja 3D włączona", opis trybu i przycisk
"Zmień tryb". Okno wyboru pokazuje wszystkie poziomy z planu: zwykła grafika,
OpenGL (VirGL), Vulkan (Venus) i native context. Dwa ostatnie są wyszarzone
z wyjaśnieniem, bo na Debianie 13 nie da się ich włączyć bezpiecznie
(szczegóły w core/gpu.py i docs/plan.md).
"""

from __future__ import annotations

from PyQt6.QtCore import QCoreApplication, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QButtonGroup, QDialog, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from kvimo.core.gpu import QXL_VGAMEM_KIB, HostSupport, needs_virtio_video
from kvimo.core.machines import MachineDetails, MachineState
from kvimo.ui import icons, theme
from kvimo.ui.machine_list import repolish
from kvimo.ui.widgets import ChoiceButton


def _tr(text: str) -> str:
    return QCoreApplication.translate("graphics", text)


def support_problem(support: HostSupport | None) -> str:
    """Dlaczego OpenGL nie zadziała na tym komputerze; pusty napis, gdy zadziała."""
    if support is None:
        return _tr("Sprawdzam możliwości tego komputera…")
    if not support.gpus:
        return _tr("Nie znaleziono karty graficznej, która może rysować dla maszyn "
                   "(urządzenia /dev/dri/renderD*).")
    if not support.qemu_gl:
        return _tr("QEMU nie ma modułu OpenGL. W Debianie zainstaluj pakiet "
                   "qemu-system-modules-opengl.")
    return ""


def gpu_label(support: HostSupport | None) -> str:
    gpu = support.gpu if support is not None else None
    return gpu.label if gpu is not None else _tr("karta hosta")


class GraphicsCard(QWidget):
    """Stan grafiki maszyny. `change_requested`: użytkownik chce zmienić tryb."""

    change_requested = pyqtSignal()
    video_memory_requested = pyqtSignal()   # zwiększ pamięć obrazu karty QXL
    video_model_requested = pyqtSignal(bool)   # Windows: True karta virtio, False QXL

    def __init__(self) -> None:
        super().__init__()
        from kvimo.ui.vm_details import card   # vm_details importuje ten moduł

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame, col = card("")   # tytuł daje strona "Ekran" okna ustawień
        outer.addWidget(frame)
        outer.addStretch(1)     # ramka tak wysoka jak treść, bez pustego pola pod nią
        self.pill = QLabel(objectName="pill")
        col.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignLeft)
        self.text = QLabel(objectName="cardBody")
        self.text.setWordWrap(True)
        col.addWidget(self.text)
        self.note = QLabel(objectName="cardNote")
        self.note.setWordWrap(True)
        col.addWidget(self.note)
        col.addStretch(1)
        self.change = QPushButton(icons.icon("settings"), _tr("Zmień tryb"))
        self.change.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
        self.change.clicked.connect(self.change_requested)
        self.more_memory = QPushButton(icons.icon("monitor"), _tr("Zwiększ pamięć obrazu do 64 MB"))
        self.more_memory.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
        self.more_memory.clicked.connect(self.video_memory_requested)
        self.more_memory.hide()
        self._to_virtio = True
        self.video_model = QPushButton(icons.icon("monitor"), "")
        self.video_model.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
        self.video_model.clicked.connect(
            lambda: self.video_model_requested.emit(self._to_virtio))
        self.video_model.hide()
        buttons = QHBoxLayout()
        buttons.addWidget(self.change)
        buttons.addWidget(self.video_model)
        buttons.addWidget(self.more_memory)
        buttons.addStretch(1)
        col.addLayout(buttons)

    def _pill(self, kind: str, text: str) -> None:
        self.pill.setProperty("kind", kind)
        self.pill.setText(text)
        self.pill.setVisible(bool(text))
        repolish(self.pill)

    def set_state(self, details: MachineDetails, support: HostSupport | None) -> None:
        off = details.info.state is MachineState.SHUTOFF
        notes = []
        if details.accel3d:
            self._pill("ok", _tr("Akceleracja 3D włączona"))
            self.text.setText(_tr("Karta dzielona z hostem, tryb OpenGL."))
            notes.append(_tr("Host zachowuje obraz. Podgląd ekranu w Kvimo i snapshot "
                             "działającej maszyny nie działają w tym trybie."))
            if details.spice_gl:
                self._pill("warn", _tr("Starsze ustawienie 3D"))
                notes.append(_tr("Przy tym ustawieniu restart maszyny z otwartym oknem ekranu "
                                 "może ją wyłączyć, a pulpit może startować bez akceleracji "
                                 "(czarny obraz). Wyłącz maszynę, kliknij „Zmień tryb” i zapisz "
                                 "OpenGL, żeby przejść na nowe ustawienie."))
        elif details.is_windows:
            self._pill("", "")
            self.text.setText(_tr("Zwykła grafika."))
            notes.append(_tr("Dla Windows akceleracja 3D przez dzielenie karty nie ma "
                             "stabilnych sterowników. Jeśli masz drugą kartę graficzną, "
                             "możesz oddać ją tej maszynie na stronie „Karta graficzna”."))
        else:
            self._pill("", "")
            self.text.setText(_tr("Zwykła grafika, bez akceleracji 3D."))
            problem = support_problem(support)
            notes.append(problem or _tr("Ten komputer może dać tej maszynie płynny pulpit "
                                        "i 3D (OpenGL) na karcie {gpu}.").format(
                gpu=gpu_label(support)))
        # Pamięć obrazu karty QXL (Windows): od niej zależy najwyższa rozdzielczość.
        small = (details.video_model == "qxl" and details.vgamem_kib is not None
                 and details.vgamem_kib < QXL_VGAMEM_KIB)
        if details.video_model == "qxl" and details.vgamem_kib:
            notes.append(_tr("Pamięć obrazu karty: {mb} MB.").format(mb=details.vgamem_kib // 1024))
            if small:
                notes.append(_tr("To starcza do ok. 2560×1440. Na szerszym monitorze albo 4K "
                                 "system w maszynie nie pokaże jego rozdzielczości; zwiększ "
                                 "pamięć obrazu do 64 MB."))
        self.more_memory.setVisible(small)
        self.more_memory.setEnabled(off)
        # Windows z oddaną kartą: z QXL obraz nie dopasowuje się do okna (core/gpu.py).
        self._to_virtio = needs_virtio_video(details)
        back = details.is_windows and details.video_model == "virtio" and not details.accel3d
        if self._to_virtio:
            notes.append(_tr("Maszyna ma własną kartę graficzną, więc z obecną kartą ekranu (QXL) "
                             "Windows nie dopasuje rozdzielczości do okna. Pomaga zmiana karty "
                             "ekranu na virtio."))
            self.video_model.setText(_tr("Zmień kartę ekranu na virtio…"))
        elif back:
            notes.append(_tr("Karta ekranu: virtio."))
            self.video_model.setText(_tr("Wróć do karty QXL…"))
        self.video_model.setVisible(self._to_virtio or back)
        self.video_model.setEnabled(off)
        # Windows bez 3D nie ma czego zmieniać; z 3D (np. włączone ręcznie) może je wyłączyć.
        can_change = details.accel3d or not details.is_windows
        self.change.setVisible(can_change)
        self.change.setEnabled(off)
        if (can_change or small or self._to_virtio or back) and not off:
            notes.append(_tr("Wyłącz maszynę, żeby zmienić ustawienia ekranu."))
        self.note.setText("\n".join(notes))


class GraphicsModeDialog(QDialog):
    """Wybór trybu grafiki. `opengl()` po zatwierdzeniu: czy włączyć OpenGL."""

    def __init__(self, parent: QWidget | None, machine: str, accel3d: bool,
                 support: HostSupport | None) -> None:
        super().__init__(parent)
        self.setWindowTitle(_tr("Tryb grafiki"))
        self.setMinimumWidth(theme.METRICS.card_width)
        col = QVBoxLayout(self)
        col.setContentsMargins(28, 24, 28, 20)
        col.setSpacing(14)
        col.addWidget(QLabel(_tr("Grafika maszyny „{name}”").format(name=machine),
                             objectName="cardTitle"))

        problem = support_problem(support)
        self.plain = ChoiceButton(
            _tr("Zwykła"),
            _tr("Do pracy biurowej i instalacji systemu. Działa na każdym komputerze, "
                "z podglądem ekranu i snapshotami w każdej chwili."))
        self.opengl_choice = ChoiceButton(
            _tr("OpenGL (VirGL)"),
            problem or _tr("Płynny pulpit i programy 3D. Karta {gpu} rysuje dla maszyny, "
                           "a host dalej z niej korzysta. Bez podglądu ekranu w Kvimo i bez "
                           "snapshotu działającej maszyny.").format(gpu=gpu_label(support)))
        venus = ChoiceButton(
            _tr("Vulkan (Venus)"),
            _tr("Jeszcze niedostępny. libvirt nie ma tego trybu, a obejście wymaga "
                "wyłączenia ochrony seccomp dla wszystkich maszyn na tym komputerze."))
        native = ChoiceButton(
            _tr("Native context"),
            _tr("Niedostępny. Wymaga nowszych wersji QEMU i virglrenderer niż w tym systemie."))

        self._group = QButtonGroup(self)
        grid = QGridLayout()
        grid.setSpacing(12)
        for i, b in enumerate((self.plain, self.opengl_choice, venus, native)):
            self._group.addButton(b)
            grid.addWidget(b, i // 2, i % 2)
        for c in range(2):
            grid.setColumnStretch(c, 1)
        col.addLayout(grid)
        self.opengl_choice.setEnabled(not problem or accel3d)
        venus.setEnabled(False)
        native.setEnabled(False)
        (self.opengl_choice if accel3d else self.plain).setChecked(True)

        note = QLabel(_tr("Akceleracja działa w maszynach z Linuksem: potrzebne są w nich "
                          "sterowniki Mesa, które mają wszystkie popularne dystrybucje."),
                      objectName="cardNote")
        note.setWordWrap(True)
        col.addWidget(note)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton(icons.icon("close"), _tr("Anuluj"))
        cancel.clicked.connect(self.reject)
        save = QPushButton(icons.icon("check", on_accent=True), _tr("Zapisz"))
        save.setProperty("primary", True)
        save.setDefault(True)
        save.clicked.connect(self.accept)
        for b in (cancel, save):
            b.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
            buttons.addWidget(b)
        col.addSpacing(4)
        col.addLayout(buttons)

    def opengl(self) -> bool:
        return self.opengl_choice.isChecked()
