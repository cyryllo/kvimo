"""Kreator nowej maszyny w 4 krokach: System, Plik instalacyjny, Zasoby, Podsumowanie.

Układ i teksty według makiety (docs/mockup.html, "Kreator nowej maszyny").
Kreator nie woła libvirt: dane o komputerze i samo tworzenie maszyny idą przez
funkcje core w wątku tła (MainWindow.run_task).

Zmiany w systemie (założenie magazynu dysków, włączenie sieci "default")
kreator wypisuje w podsumowaniu i robi dopiero po kliknięciu "Utwórz maszynę".
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from typing import Any

from PyQt6.QtCore import QCoreApplication, QObject, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QProgressBar, QPushButton, QScrollArea,
    QStackedWidget, QVBoxLayout, QWidget,
)

from kvimo.core import builder, isos, machines, networks, storage, systems
from kvimo.core.builder import (
    PROFILES, HostResources, MachineSpec, NameProblem, ResourceLimits, Stage,
)
from kvimo.ui import icons, theme
from kvimo.ui.dialogs import show_error
from kvimo.ui.machine_list import repolish
from kvimo.ui.vm_details import cores_text, size_text
from kvimo.ui.widgets import ChoiceButton, ToggleSwitch, ZoneSlider, ignore_wheel

log = logging.getLogger(__name__)
GIB = 1024 ** 3


def _tr(text: str) -> str:
    return QCoreApplication.translate("wizard", text)


def profile_label(key: str) -> str:
    return {"linux": "Linux", "windows11": "Windows 11", "windows10": "Windows 10"}[key]


def profile_description(key: str) -> str:
    return {
        "linux": _tr("Debian, Ubuntu, Fedora, Mint i inne. Szybkie urządzenia virtio."),
        "windows11": _tr("UEFI z Secure Boot i moduł TPM 2.0, jak wymaga Microsoft."),
        "windows10": _tr("UEFI z Secure Boot i moduł TPM 2.0."),
    }[key]


def auto_settings(key: str) -> list[str]:
    """Co kreator ustawia sam (ramka "Ustawione automatycznie")."""
    if key == "linux":
        return [_tr("UEFI"), _tr("Dysk i karta sieciowa virtio"), _tr("Sieć NAT"),
                _tr("Oddawanie wolnej pamięci hostowi"), _tr("Konsola szeregowa"),
                _tr("Kanał wspólnego schowka")]
    return [_tr("UEFI z Secure Boot"), _tr("Wirtualny moduł TPM 2.0"),
            _tr("Dysk SATA (instalator działa bez dodatkowych sterowników)"), _tr("Sieć NAT"),
            _tr("Kanał wspólnego schowka")]


def name_problem_text(problem: NameProblem | None) -> str:
    """Zdanie o problemie z nazwą maszyny (kreator i zmiana nazwy w ustawieniach)."""
    return {
        None: "",
        NameProblem.EMPTY: _tr("Wpisz nazwę maszyny."),
        NameProblem.TOO_LONG: _tr("Nazwa jest za długa."),
        NameProblem.BAD_CHARS: _tr("Nazwa nie może zawierać ukośnika „/”."),
        NameProblem.TAKEN: _tr("Maszyna o tej nazwie już jest."),
    }[problem]


@dataclass
class HostState:
    """Dane o komputerze zebrane w tle po otwarciu kreatora."""

    resources: HostResources
    pool: storage.PoolInfo
    network: networks.NetworkInfo
    names: set[str]


def _load_host_state(conn: Any) -> HostState:
    return HostState(
        resources=builder.host_resources(conn),
        pool=storage.pool_info(conn),
        network=networks.network_info(conn),
        names={m.name for m in machines.list_machines(conn)},
    )


class _Progress(QObject):
    """Przenosi postęp z wątku zadania do wątku okna."""

    # qint64: bajty kopiowanej płyty (Windows to ok. 6 GB) nie mieszczą się w 32 bitach.
    changed = pyqtSignal(object, "qint64", "qint64")   # (Stage albo napis, zrobione, razem)


def _button(text: str, shape: str = "", primary: bool = False) -> QPushButton:
    b = QPushButton(icons.icon(shape, on_accent=primary), text) if shape else QPushButton(text)
    b.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
    if primary:
        b.setProperty("primary", True)
    return b


class NewMachineWizard(QDialog):
    """Kreator. Po sukcesie `created_uuid` i `start_after` mówią, co zrobić dalej."""

    STEPS = 4

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self._window = window                # MainWindow: connection i run_task
        self.setWindowTitle(_tr("Nowa maszyna"))
        self.setMinimumWidth(theme.METRICS.wizard_width)
        self.resize(theme.METRICS.wizard_width, 820)

        self.host: HostState | None = None
        self.limits: ResourceLimits | None = None
        self.iso_path = ""
        self.iso_copy = False
        self.created_uuid = ""
        self.start_after = True
        self._name_edited = False
        self._cancel = threading.Event()
        self._busy = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        head = QVBoxLayout()
        head.setContentsMargins(28, 24, 28, 0)
        head.setSpacing(16)
        head.addWidget(QLabel(_tr("Nowa maszyna"), objectName="wizardTitle"))
        steps = QHBoxLayout()
        steps.setSpacing(8)
        self._step_labels = []
        for text in (_tr("1. System"), _tr("2. Plik instalacyjny"), _tr("3. Zasoby"),
                     _tr("4. Podsumowanie")):
            label = QLabel(text, objectName="step")
            self._step_labels.append(label)
            steps.addWidget(label)
        steps.addStretch(1)
        head.addLayout(steps)
        outer.addLayout(head)

        self.pages = QStackedWidget()
        for build in (self._build_system, self._build_iso, self._build_resources,
                      self._build_summary, self._build_progress):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            body = QWidget(objectName="scrollBody")
            col = QVBoxLayout(body)
            col.setContentsMargins(28, 24, 28, 24)
            col.setSpacing(24)
            build(col)
            col.addStretch(1)
            scroll.setWidget(body)
            self.pages.addWidget(scroll)
        outer.addWidget(self.pages, 1)

        footer = QFrame(objectName="wizardFooter")
        row = QHBoxLayout(footer)
        row.setContentsMargins(28, 16, 28, 16)
        row.setSpacing(12)
        self.b_cancel = _button(_tr("Anuluj"), "close")
        self.b_cancel.clicked.connect(self._on_cancel)
        self.b_back = _button(_tr("Wstecz"), "back")
        self.b_back.clicked.connect(self._back)
        self.b_next = _button(_tr("Dalej"), "next", primary=True)
        self.b_next.setLayoutDirection(Qt.LayoutDirection.RightToLeft)  # strzałka za tekstem
        self.b_next.clicked.connect(self._next)
        row.addWidget(self.b_cancel)
        row.addStretch(1)
        row.addWidget(self.b_back)
        row.addWidget(self.b_next)
        outer.addWidget(footer)

        self._go(0)
        self._load_host()

    # --- dane o komputerze -------------------------------------------------------

    def _load_host(self) -> None:
        conn = self._window.connection
        if conn is None:
            return
        self.b_next.setEnabled(False)
        self.loading.show()

        def done(state: HostState) -> None:
            self.host = state
            self.loading.hide()
            self._load_images()
            if not self._name_edited:
                self._suggest_name(profile_label(self.profile()))
            self._update()

        def error(exc: Exception) -> None:
            self.loading.setText(_tr("Nie udało się sprawdzić komputera."))
            show_error(self, exc, _tr("Nie udało się sprawdzić komputera"))

        self._window.run_task(lambda: _load_host_state(conn), done, error)

    # --- krok 1: system -----------------------------------------------------------

    def _build_system(self, col: QVBoxLayout) -> None:
        col.addWidget(QLabel(_tr("Jaki system zainstalujesz?"), objectName="cardHeading"))
        grid = QGridLayout()
        grid.setSpacing(12)
        self._profiles = QButtonGroup(self)
        self._profiles.setExclusive(True)
        for i, key in enumerate(("linux", "windows11", "windows10")):
            b = ChoiceButton(profile_label(key), profile_description(key))
            b.setProperty("profile", key)
            self._profiles.addButton(b)
            grid.addWidget(b, 0, i)
            grid.setColumnStretch(i, 1)   # trzy kafelki tej samej szerokości
            if key == "linux":
                b.setChecked(True)
        self._profiles.buttonClicked.connect(self._on_profile)
        col.addLayout(grid)

        name_box = QVBoxLayout()
        name_box.setSpacing(6)
        name_box.addWidget(QLabel(_tr("Nazwa maszyny"), objectName="cardHeading"))
        self.name_edit = QLineEdit()
        self.name_edit.setMaxLength(builder.MAX_NAME)
        self.name_edit.textEdited.connect(self._on_name_edited)
        name_box.addWidget(self.name_edit)
        self.name_error = QLabel(objectName="cardNote")
        self.name_error.setProperty("state", "error")
        name_box.addWidget(self.name_error)
        col.addLayout(name_box)
        col.addWidget(self._build_security())
        self.loading = QLabel(_tr("Sprawdzam ten komputer…"), objectName="muted")
        col.addWidget(self.loading)

    def _build_security(self) -> QFrame:
        """TPM i Secure Boot do wyboru. Tylko dla Linuksa; Windows ma je zawsze."""
        self.security = QFrame(objectName="infoBox")
        col = QVBoxLayout(self.security)
        col.setContentsMargins(16, 12, 16, 12)
        col.setSpacing(12)
        self.tpm = ToggleSwitch()
        self.secure_boot = ToggleSwitch()
        for switch, title, hint in (
                (self.tpm, _tr("Moduł TPM 2.0 (opcjonalnie)"),
                 _tr("Przechowuje klucze, np. do automatycznego odblokowania zaszyfrowanego "
                     "dysku. Możesz go dodać także później.")),
                (self.secure_boot, _tr("Secure Boot (opcjonalnie)"),
                 _tr("Uruchamia tylko podpisany system. Debian, Ubuntu i Fedora to obsługują; "
                     "Arch i część mniejszych dystrybucji nie wystartuje. Wybór jest "
                     "tylko teraz, przy tworzeniu maszyny."))):
            row = QHBoxLayout()
            text = QVBoxLayout()
            text.setSpacing(4)
            text.addWidget(QLabel(title, objectName="rowValue"))
            note = QLabel(hint, objectName="cardNote")
            note.setWordWrap(True)
            text.addWidget(note)
            row.addLayout(text, 1)
            switch.setAccessibleName(title)
            row.addWidget(switch)
            col.addLayout(row)
        return self.security

    def _chosen_security(self) -> list[str]:
        """Włączone opcje do podsumowania. Puste dla Windows (tam są w „Ustawione automatycznie”)."""
        if self.profile() != "linux":
            return []
        return [name for switch, name in ((self.tpm, _tr("Moduł TPM 2.0")),
                                          (self.secure_boot, _tr("Secure Boot")))
                if switch.isChecked()]

    def profile(self) -> str:
        button = self._profiles.checkedButton()
        return button.property("profile") if button is not None else "linux"

    def _on_profile(self) -> None:
        if not self._name_edited:
            self._suggest_name(profile_label(self.profile()))
        self.security.setVisible(self.profile() == "linux")
        self._update()

    def _on_name_edited(self, _text: str) -> None:
        self._name_edited = True
        self._update()

    def _suggest_name(self, base: str) -> None:
        names = self.host.names if self.host else set()
        self.name_edit.setText(builder.unique_name(base, names))

    def _name_problem_text(self) -> str:
        names = self.host.names if self.host else set()
        return name_problem_text(builder.name_problem(self.name_edit.text(), names))

    # --- krok 2: plik ISO -------------------------------------------------------------

    def _build_iso(self, col: QVBoxLayout) -> None:
        from kvimo.ui.iso_library import ImageUploader

        col.addWidget(QLabel(_tr("Plik instalacyjny"), objectName="cardHeading"))
        intro = QLabel(_tr("Wybierz obraz płyty z biblioteki Kvimo albo dodaj nowy z dysku. "
                           "Dodany obraz zostaje w bibliotece dla kolejnych maszyn."),
                       objectName="muted")
        intro.setWordWrap(True)
        col.addWidget(intro)
        self.iso_list = QListWidget()
        self.iso_list.setMinimumHeight(150)
        self.iso_list.itemSelectionChanged.connect(self._on_iso_selected)
        col.addWidget(self.iso_list)
        row = QHBoxLayout()
        self.b_add_iso = _button(_tr("Dodaj obraz z dysku…"), "plus")
        self.b_add_iso.clicked.connect(self._add_iso)
        self.b_download = _button(_tr("Pobierz system…"), "download")
        self.b_download.clicked.connect(self._download_iso)
        self.b_pool = _button(_tr("Załóż magazyn maszyn"), "plus")
        self.b_pool.clicked.connect(self._make_pool)
        self.b_stop_iso = _button(_tr("Przerwij"), "close")
        self.b_stop_iso.clicked.connect(lambda: self.uploader.cancel())
        for b in (self.b_add_iso, self.b_download, self.b_pool, self.b_stop_iso):
            row.addWidget(b)
        row.addStretch(1)
        col.addLayout(row)
        self.iso_bar = QProgressBar()
        self.iso_bar.setTextVisible(False)
        self.iso_bar.setRange(0, 1000)
        self.iso_bar.hide()
        col.addWidget(self.iso_bar)
        self.iso_note = QLabel(objectName="cardNote")
        self.iso_note.setWordWrap(True)
        col.addWidget(self.iso_note)

        # Płyta virtio-win (tylko Windows): narzędzia gościa i sterowniki virtio.
        self.drivers_box = QFrame(objectName="infoBox")
        dcol = QVBoxLayout(self.drivers_box)
        dcol.setContentsMargins(16, 16, 16, 16)
        dcol.setSpacing(8)
        dcol.addWidget(QLabel(_tr("Płyta ze sterownikami virtio-win (zalecana)"),
                              objectName="cardHeading"))
        info = QLabel(_tr("Są na niej narzędzia dla Windows w maszynie: wspólny schowek, "
                          "dopasowanie rozdzielczości, wspólne foldery i szybsze sterowniki. "
                          "Instalator Windows działa i bez niej."), objectName="cardNote")
        info.setWordWrap(True)
        dcol.addWidget(info)
        self.drivers_combo = QComboBox()
        ignore_wheel(self.drivers_combo)
        self.drivers_combo.currentIndexChanged.connect(self._on_drivers_changed)
        dcol.addWidget(self.drivers_combo)
        self.drivers_link = QLabel(objectName="cardNote")
        self.drivers_link.setTextFormat(Qt.TextFormat.RichText)
        self.drivers_link.setOpenExternalLinks(True)   # przeglądarka dopiero po kliknięciu
        self.drivers_link.setWordWrap(True)
        self.drivers_link.setText(_tr('W bibliotece nie ma płyty virtio-win. Pobierz '
                                      '<a href="{url}">virtio-win.iso</a> i dodaj go przyciskiem '
                                      '„Dodaj obraz z dysku…”.').format(url=builder.VIRTIO_WIN_URL))
        dcol.addWidget(self.drivers_link)
        col.addWidget(self.drivers_box)
        self.drivers_iso = ""
        self._drivers_chosen = False
        self._images: list = []
        self._pool_ready = True

        self.uploader = ImageUploader(self._window)
        self.uploader.progress.connect(self._on_upload_progress)
        self.uploader.finished.connect(lambda path: self._load_images(select=path))
        self.uploader.failed.connect(self._on_upload_failed)

    # --- biblioteka obrazów w kroku 2 ---------------------------------------------------

    def _load_images(self, select: str = "") -> None:
        conn = self._window.connection
        if conn is None:
            return

        def work() -> tuple[bool, list]:
            ready = storage.pool_info(conn).status is storage.PoolStatus.READY
            return ready, isos.list_images(conn) if ready else []

        def done(result: tuple[bool, list]) -> None:
            self._pool_ready, self._images = result
            keep = select or self.iso_path
            self.iso_list.blockSignals(True)
            self.iso_list.clear()
            for img in self._images:
                item = QListWidgetItem(f"{img.name}  ·  {size_text(img.size)}")
                item.setData(Qt.ItemDataRole.UserRole, img.path)
                self.iso_list.addItem(item)
                if img.path == keep:
                    item.setSelected(True)
            self.iso_list.blockSignals(False)
            self._fill_drivers()
            self._update_iso_buttons()
            if select:
                self.set_iso(select)
            elif not self._pool_ready:
                self.iso_note.setText(_tr("Nie ma jeszcze magazynu maszyn, w którym Kvimo trzyma "
                                          "obrazy płyt i dyski. Kliknij „Załóż magazyn maszyn” "
                                          "(katalog /var/lib/libvirt/images)."))
            elif not self._images:
                self.iso_note.setText(_tr("Biblioteka jest pusta. Dodaj obraz z dysku "
                                          "albo pobierz system."))
            self._update()

        self._window.run_task(work, done, lambda exc: show_error(
            self, exc, _tr("Nie udało się odczytać biblioteki obrazów")))

    def _update_iso_buttons(self) -> None:
        busy = self.uploader.busy
        self.b_add_iso.setVisible(self._pool_ready)
        self.b_add_iso.setEnabled(not busy)
        # Lista do pobrania to same Linuksy; Windows trzeba pobrać ze strony Microsoftu.
        self.b_download.setVisible(self._pool_ready and self.profile() == "linux")
        self.b_download.setEnabled(not busy)
        self.b_pool.setVisible(not self._pool_ready)
        self.b_stop_iso.setVisible(busy)
        self.iso_bar.setVisible(busy)

    def _make_pool(self) -> None:
        conn = self._window.connection
        if conn is None:
            return
        self._window.run_task(lambda: storage.prepare_pool(conn), lambda _r: self._load_images(),
                              lambda exc: show_error(self, exc, _tr("Nie udało się założyć magazynu")))

    def _add_iso(self) -> None:
        from kvimo.ui.iso_library import pick_iso_file

        path = pick_iso_file(self)
        if not path:
            return
        self.iso_bar.setValue(0)
        self.iso_note.setText(_tr("Wgrywam {name} do biblioteki…").format(name=os.path.basename(path)))
        self.uploader.start(path)
        self._update_iso_buttons()

    def _download_iso(self) -> None:
        from kvimo.ui.download_dialog import pick_system

        image = pick_system(self._window, self)
        if image is None:
            return
        self.iso_bar.setValue(0)
        self.iso_note.setText(_tr("Pobieram {name}…").format(name=image.label))
        self.uploader.download(image)
        self._update_iso_buttons()

    def _on_upload_progress(self, done: int, total: int) -> None:
        self.iso_bar.setValue(int(done * 1000 / total) if total else 0)
        self.iso_note.setText(self.uploader.progress_text(done, total))

    def _on_upload_failed(self, exc: Exception) -> None:
        from kvimo.ui.iso_library import show_image_error

        self._update_iso_buttons()
        if isinstance(exc, InterruptedError):
            self.iso_note.setText(_tr("Przerwane."))
            return
        show_image_error(self, exc)

    def _on_iso_selected(self) -> None:
        items = self.iso_list.selectedItems()
        if items:
            self.set_iso(items[0].data(Qt.ItemDataRole.UserRole))

    def _fill_drivers(self) -> None:
        """Lista płyt do drugiego napędu (Windows); virtio-win zaznaczona, jeśli jest."""
        current = self.drivers_iso
        self.drivers_combo.blockSignals(True)
        self.drivers_combo.clear()
        self.drivers_combo.addItem(_tr("Bez płyty ze sterownikami"), "")
        virtio = [i for i in self._images if i.name.lower().startswith("virtio-win")]
        for img in self._images:
            self.drivers_combo.addItem(img.name, img.path)
        if not self._drivers_chosen and virtio:
            current = virtio[-1].path
        index = self.drivers_combo.findData(current)
        self.drivers_combo.setCurrentIndex(max(index, 0))
        self.drivers_combo.blockSignals(False)
        self.drivers_iso = self.drivers_combo.currentData() or ""
        self.drivers_link.setVisible(not virtio)

    def _on_drivers_changed(self, _index: int) -> None:
        self._drivers_chosen = True
        self.drivers_iso = self.drivers_combo.currentData() or ""

    def _update_drivers_box(self) -> None:
        self.drivers_box.setVisible(PROFILES[self.profile()].template == "windows.xml")

    def _set_drivers(self, path: str) -> None:
        """Ustawia płytę ze sterownikami (także spoza biblioteki, np. w testach)."""
        self._drivers_chosen = True
        if self.drivers_combo.findData(path) < 0 and path:
            self.drivers_combo.addItem(os.path.basename(path), path)
        self.drivers_combo.setCurrentIndex(max(self.drivers_combo.findData(path), 0))
        self.drivers_iso = path

    def set_iso(self, path: str) -> None:
        self.iso_path = path
        in_library = path in {img.path for img in self._images}
        # Obraz z biblioteki leży w magazynie, więc maszyna ma do niego dostęp.
        self.iso_copy = False if in_library else builder.iso_needs_copy(path)
        size = next((img.size for img in self._images if img.path == path), 0) or \
            (os.path.getsize(path) if os.path.exists(path) else 0)
        self.iso_note.setText(_tr("Wybrany obraz: {name} ({size}).").format(
            name=os.path.basename(path), size=size_text(size)))
        guess = builder.guess_from_iso(path)
        if guess is not None and not self._name_edited:
            self._suggest_name(guess[0])
        self._update()

    # --- krok 3: zasoby -----------------------------------------------------------------

    def _build_resources(self, col: QVBoxLayout) -> None:
        self.res_intro = QLabel(objectName="muted")
        self.res_intro.setWordWrap(True)
        col.addWidget(self.res_intro)

        legend = QHBoxLayout()
        legend.setSpacing(20)
        p = theme.current()
        for color, text in ((p.zone_safe, _tr("bezpiecznie")),
                            (p.zone_warn, _tr("host może zwolnić")),
                            (p.zone_blocked, _tr("zablokowane, zostaje dla hosta"))):
            item = QHBoxLayout()
            item.setSpacing(6)
            swatch = QLabel()
            swatch.setFixedSize(18, 8)
            swatch.setStyleSheet(f"background: {color}; border-radius: 4px;")  # kolor z theme
            item.addWidget(swatch)
            item.addWidget(QLabel(text, objectName="cardNote"))
            legend.addLayout(item)
        legend.addStretch(1)
        col.addLayout(legend)

        self.cpu = ZoneSlider(_tr("Procesor"), self._cpu_text)
        self.ram = ZoneSlider(_tr("Pamięć"), self._ram_text)
        self.disk = ZoneSlider(_tr("Dysk"), lambda v: f"{v} GB")
        col.addWidget(self.cpu)

        ram_box = QVBoxLayout()
        ram_box.setSpacing(10)
        ram_box.addWidget(self.ram)
        lock = QFrame(objectName="infoBox")
        lock_row = QHBoxLayout(lock)
        lock_row.setContentsMargins(16, 12, 16, 12)
        lock_text = QVBoxLayout()
        lock_text.setSpacing(4)
        lock_title = QLabel(_tr("Zablokuj tę pamięć dla maszyny"), objectName="rowValue")
        self.lock_hint = QLabel(objectName="cardNote")
        self.lock_hint.setWordWrap(True)
        lock_text.addWidget(lock_title)
        lock_text.addWidget(self.lock_hint)
        lock_row.addLayout(lock_text, 1)
        self.lock = ToggleSwitch()
        self.lock.setAccessibleName(lock_title.text())
        self.lock.toggled.connect(self._update_lock_hint)
        lock_row.addWidget(self.lock)
        ram_box.addWidget(lock)
        col.addLayout(ram_box)
        col.addWidget(self.disk)
        self._update_lock_hint()

        auto = QFrame(objectName="infoBox")
        auto_col = QVBoxLayout(auto)
        auto_col.setContentsMargins(16, 16, 16, 16)
        auto_col.setSpacing(12)
        self.auto_title = QLabel(objectName="cardHeading")
        auto_col.addWidget(self.auto_title)
        self.auto_grid = QGridLayout()
        self.auto_grid.setSpacing(10)
        auto_col.addLayout(self.auto_grid)
        col.addWidget(auto)

        self.res_error = QLabel(objectName="cardNote")
        self.res_error.setProperty("state", "error")
        self.res_error.setWordWrap(True)
        col.addWidget(self.res_error)

    def _cpu_text(self, v: int) -> str:
        total = self.host.resources.cpus if self.host else 0
        return _tr("{n} z {total}").format(n=v, total=cores_text(total))

    def _ram_text(self, v: int) -> str:
        total = self.host.resources.memory_mib / 1024 if self.host else 0
        return _tr("{n} z {total:.0f} GB").format(n=v, total=total)

    def _update_lock_hint(self) -> None:
        self.lock_hint.setText(
            _tr("Włączone: maszyna dostaje całą pamięć od razu i host jej nie odbierze.")
            if self.lock.isChecked() else
            _tr("Wyłączone: maszyna oddaje hostowi pamięć, której akurat nie używa."))

    def _prepare_resources(self) -> None:
        """Liczy limity dla wybranego systemu i ustawia suwaki (wartości zostają, jeśli się da)."""
        if self.host is None:
            return
        key = self.profile()
        profile = PROFILES[key]
        extra = os.path.getsize(self.iso_path) if (self.iso_copy and self.iso_path) else 0
        library = {img.path for img in self._images}
        if self.drivers_iso and PROFILES[key].template == "windows.xml" \
                and self.drivers_iso not in library and builder.iso_needs_copy(self.drivers_iso):
            extra += os.path.getsize(self.drivers_iso)
        old = self.limits
        self.limits = builder.resource_limits(self.host.resources, profile, extra_disk_bytes=extra)
        lim = self.limits
        self.cpu.set_limits(lim.cpu, self.cpu.value() if old else None)
        self.ram.set_limits(lim.ram, self.ram.value() if old else None)
        self.disk.set_limits(lim.disk, self.disk.value() if old else None)

        label = profile_label(key)
        iso = os.path.basename(self.iso_path)
        self.res_intro.setText(_tr("{system} z pliku {iso}. Wartości poniżej to propozycja "
                                   "dopasowana do tego komputera, możesz je zmienić."
                                   ).format(system=label, iso=iso))
        cpu_hint = _tr("Skok co 1 rdzeń. Najwyżej {max}, bo {reserve} zawsze zostają dla hosta."
                       ).format(max=lim.cpu.max_allowed, reserve=cores_text(builder.HOST_RESERVE_CPUS))
        if profile.min_cpus > 1:
            cpu_hint += " " + _tr("Najmniej {min} (wymóg {system}).").format(
                min=profile.min_cpus, system=label)
        self.cpu.hint.setText(cpu_hint)
        self.ram.hint.setText(_tr(
            "Skok co {step} GB. Najmniej {min} GB, najwyżej {max} GB, bo {reserve} GB zawsze "
            "zostają dla hosta.").format(step=builder.RAM_STEP_GIB, min=lim.ram.min_allowed,
                                         max=lim.ram.max_allowed,
                                         reserve=builder.HOST_RESERVE_RAM_GIB))
        free_gib = max(0, self.host.resources.free_disk_bytes - extra) // GIB
        blocked_big = [s for s in lim.disk.values if s > lim.disk.max_allowed]
        disk_hint = _tr("Gotowe rozmiary zamiast płynnego suwaka.")
        if blocked_big:
            disk_hint += " " + _tr("{size} GB jest zablokowane, bo na dysku hosta jest {free} GB "
                                   "wolnego.").format(size=blocked_big[0], free=free_gib)
        if profile.min_disk_gib > lim.disk.values[0]:
            disk_hint += " " + _tr("{system} potrzebuje co najmniej {min} GB.").format(
                system=label, min=profile.min_disk_gib)
        disk_hint += " " + _tr("Plik dysku rośnie w miarę zapełniania.")
        self.disk.hint.setText(disk_hint)

        self.auto_title.setText(_tr("Ustawione automatycznie dla {system}").format(system=label))
        while self.auto_grid.count():
            widget = self.auto_grid.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        for i, text in enumerate(auto_settings(key)):
            self.auto_grid.addWidget(QLabel(text), i // 2, i % 2)

        problems = []
        if not lim.ram.possible:
            problems.append(_tr("Ten komputer ma za mało pamięci dla {system}.").format(system=label))
        if not lim.disk.possible:
            problems.append(_tr("Na dysku komputera jest za mało miejsca dla {system}.").format(
                system=label))
        if not lim.cpu.possible:
            problems.append(_tr("Ten komputer ma za mało rdzeni procesora dla {system}.").format(
                system=label))
        self.res_error.setText("\n".join(problems))
        self.res_error.setVisible(bool(problems))

    # --- krok 4: podsumowanie -------------------------------------------------------

    def _build_summary(self, col: QVBoxLayout) -> None:
        col.addWidget(QLabel(_tr("Sprawdź i utwórz maszynę"), objectName="cardHeading"))
        self.summary = QGridLayout()
        self.summary.setHorizontalSpacing(24)
        self.summary.setVerticalSpacing(10)
        col.addLayout(self.summary)

        self.changes = QFrame(objectName="infoBox")
        ch = QVBoxLayout(self.changes)
        ch.setContentsMargins(16, 16, 16, 16)
        ch.setSpacing(8)
        ch.addWidget(QLabel(_tr("Zmiany w systemie"), objectName="cardHeading"))
        self.changes_text = QLabel(objectName="cardBody")
        self.changes_text.setWordWrap(True)
        ch.addWidget(self.changes_text)
        col.addWidget(self.changes)

        self.start_box = QCheckBox(_tr("Uruchom maszynę i otwórz jej ekran po utworzeniu"))
        self.start_box.setChecked(True)
        col.addWidget(self.start_box)

    def _fill_summary(self) -> None:
        while self.summary.count():
            widget = self.summary.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        key = self.profile()
        iso = os.path.basename(self.iso_path)
        if self.iso_copy:   # tylko obraz spoza biblioteki
            iso += _tr(" (zostanie skopiowany do magazynu maszyn)")
        memory = f"{self.ram.value()} GB" + (_tr(", zablokowana") if self.lock.isChecked() else "")
        rows = [
            (_tr("Nazwa"), self.name_edit.text().strip()),
            (_tr("System"), profile_label(key)),
            (_tr("Plik instalacyjny"), iso),
            (_tr("Procesor"), cores_text(self.cpu.value())),
            (_tr("Pamięć"), memory),
            (_tr("Dysk"), _tr("{n} GB (plik rośnie w miarę zapełniania)").format(n=self.disk.value())),
            (_tr("Ustawione automatycznie"), ", ".join(auto_settings(key))),
        ]
        if security := self._chosen_security():
            rows.insert(-1, (_tr("Zabezpieczenia"), ", ".join(security)))
        if PROFILES[key].template == "windows.xml":
            rows.insert(3, (_tr("Płyta virtio-win"),
                            os.path.basename(self.drivers_iso) if self.drivers_iso
                            else _tr("bez płyty")))
        for i, (label, value) in enumerate(rows):
            name = QLabel(label, objectName="rowLabel")
            text = QLabel(value, objectName="rowValue")
            text.setWordWrap(True)
            text.setTextFormat(Qt.TextFormat.PlainText)
            self.summary.addWidget(name, i, 0, Qt.AlignmentFlag.AlignTop)
            self.summary.addWidget(text, i, 1)
        self.summary.setColumnStretch(1, 1)

        changes = []
        if self.host is not None:
            if self.host.pool.status is storage.PoolStatus.MISSING:
                changes.append(_tr("• Założy magazyn dysków maszyn w katalogu {path} (usługa "
                                   "libvirt tworzy tam pliki dysków).").format(path=storage.POOL_PATH))
            elif self.host.pool.status is storage.PoolStatus.INACTIVE:
                changes.append(_tr("• Włączy magazyn dysków maszyn i ustawi jego automatyczny start."))
            if self.host.network.status is not networks.NetworkStatus.READY:
                changes.append(_tr("• Włączy sieć wirtualną „default” (NAT, adresy 192.168.122.x) "
                                   "i ustawi jej automatyczny start. Usługa libvirt założy kartę "
                                   "virbr0 i reguły zapory."))
        if changes:
            changes.append(_tr("Kliknięcie „Utwórz maszynę” oznacza zgodę na te zmiany. Program "
                               "nie zmienia niczego więcej."))
            self.changes_text.setText("\n".join(changes))
        self.changes.setVisible(bool(changes))

    # --- tworzenie ---------------------------------------------------------------

    def _build_progress(self, col: QVBoxLayout) -> None:
        self.progress_title = QLabel(_tr("Tworzę maszynę…"), objectName="cardHeading")
        col.addWidget(self.progress_title)
        self.progress_text = QLabel(objectName="muted")
        self.progress_text.setWordWrap(True)
        col.addWidget(self.progress_text)
        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(False)
        col.addWidget(self.progress_bar)

    def spec(self) -> MachineSpec:
        linux = self.profile() == "linux"
        return MachineSpec(
            name=self.name_edit.text().strip(),
            profile=self.profile(),
            iso_path=self.iso_path,
            vcpus=self.cpu.value(),
            memory_gib=self.ram.value(),
            disk_gib=self.disk.value(),
            lock_memory=self.lock.isChecked(),
            drivers_iso=self.drivers_iso if PROFILES[self.profile()].template == "windows.xml" else "",
            tpm=linux and self.tpm.isChecked(),
            secure_boot=linux and self.secure_boot.isChecked(),
            os_id=self._os_id() if linux else "",
        )

    def _os_id(self) -> str:
        """Dystrybucja rozpoznana po nazwie płyty; pusty napis, gdy to po prostu Linux."""
        guess = builder.guess_from_iso(self.iso_path)
        return systems.from_name(guess[0]) if guess is not None else ""

    def _create(self) -> None:
        conn = self._window.connection
        if conn is None or self.host is None:
            return
        spec = self.spec()
        host = self.host
        self.start_after = self.start_box.isChecked()
        self._cancel.clear()
        self._busy = True
        self._go(4)

        progress = _Progress(self)
        progress.changed.connect(self._on_progress)
        cancelled = self._cancel.is_set

        def work() -> str:
            # Zmiany w systemie wypisane w podsumowaniu, robione po kliknięciu "Utwórz".
            if host.pool.status is not storage.PoolStatus.READY:
                progress.changed.emit("pool", 0, 0)
                storage.prepare_pool(conn)
            if host.network.status is not networks.NetworkStatus.READY:
                progress.changed.emit("network", 0, 0)
                networks.enable_network(conn)
            return builder.create_machine(
                conn, spec, progress=lambda st, d, t: progress.changed.emit(st, d, t),
                cancelled=cancelled)

        def done(uuid: str) -> None:
            self._busy = False
            self.created_uuid = uuid
            self.accept()

        def error(exc: Exception) -> None:
            self._busy = False
            self._go(3)
            if isinstance(exc, InterruptedError):
                return  # użytkownik przerwał kopiowanie; niepełna kopia jest już usunięta
            show_error(self, exc, _tr("Nie udało się utworzyć maszyny"))
            self._load_host()   # stan magazynu i sieci mógł się zmienić

        self._window.run_task(work, done, error)

    def _on_progress(self, stage: object, done: int, total: int) -> None:
        texts = {
            "pool": _tr("Zakładam magazyn dysków…"),
            "network": _tr("Włączam sieć „default”…"),
            Stage.DISK: _tr("Tworzę dysk maszyny…"),
            Stage.FIRMWARE: _tr("Przygotowuję UEFI…"),
            Stage.DEFINE: _tr("Zapisuję maszynę…"),
        }
        if stage in (Stage.COPY_ISO, Stage.COPY_DRIVERS):
            text = (_tr("Kopiuję plik ISO do magazynu maszyn: {done} z {total}")
                    if stage is Stage.COPY_ISO else
                    _tr("Kopiuję płytę virtio-win do magazynu maszyn: {done} z {total}"))
            self.progress_text.setText(text.format(done=size_text(done), total=size_text(total)))
            self.progress_bar.setRange(0, 1000)
            self.progress_bar.setValue(int(done * 1000 / total) if total else 0)
            self.b_cancel.setEnabled(True)
            return
        self.progress_text.setText(texts.get(stage, ""))
        self.progress_bar.setRange(0, 0)   # bez znanego czasu: pasek "w ruchu"
        # Po skopiowaniu ISO przerwanie nic by nie dało (reszta trwa sekundy).
        self.b_cancel.setEnabled(stage in ("pool", "network"))

    # --- nawigacja -------------------------------------------------------------------

    def _go(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        for i, label in enumerate(self._step_labels):
            label.setProperty("status", "done" if i < index else ("current" if i == index else ""))
            repolish(label)
        if index == 1:
            self._update_drivers_box()
            self._update_iso_buttons()
        if index == 2:
            self._prepare_resources()
        if index == 3:
            self._fill_summary()
        self._update()

    def _update(self) -> None:
        index = self.pages.currentIndex()
        creating = index == 4
        self.b_back.setVisible(0 < index < 4)
        self.b_next.setVisible(not creating)
        self.b_next.setText(_tr("Utwórz maszynę") if index == 3 else _tr("Dalej"))
        self.b_next.setIcon(icons.icon("check" if index == 3 else "next", on_accent=True))
        if not creating:
            self.b_cancel.setEnabled(True)
        ok = self.host is not None
        if index == 0:
            problem = self._name_problem_text() if self.host else ""
            self.name_error.setText(problem)
            self.name_error.setVisible(bool(problem))
            ok = ok and not problem
        elif index == 1:
            ok = ok and bool(self.iso_path)
        elif index == 2:
            ok = ok and self.limits is not None and all(
                lim.possible for lim in (self.limits.cpu, self.limits.ram, self.limits.disk))
        self.b_next.setEnabled(ok)

    def _next(self) -> None:
        index = self.pages.currentIndex()
        if index < 3:
            self._go(index + 1)
        elif index == 3:
            self._create()

    def _back(self) -> None:
        index = self.pages.currentIndex()
        if 0 < index < 4:
            self._go(index - 1)

    def _on_cancel(self) -> None:
        if self._busy:
            self._cancel.set()   # kopiowanie ISO przerwie się przy następnym kawałku
            self.progress_text.setText(_tr("Przerywam…"))
            self.b_cancel.setEnabled(False)
            return
        self.reject()

    def reject(self) -> None:
        # Esc w trakcie tworzenia ma przerwać kopiowanie, a nie zamknąć okno
        # z zadaniem w tle.
        if self._busy:
            self._on_cancel()
            return
        super().reject()
