"""Okna importu i eksportu: ustawienia maszyny z pliku dysku, maszyna z katalogu, postęp.

Okna nie wołają libvirt; dane zbiera w tle ui/window/transfer.py.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton, QWidget,
)

from kvimo.core import systems
from kvimo.core.builder import (
    MAX_NAME, HostResources, name_problem, profile_for, resource_limits, unique_name,
)
from kvimo.core.diskimage import EXTENSIONS, DiskImage, ImageProblem
from kvimo.core.exporter import MANIFEST
from kvimo.core.importer import Bundle, ImportSpec
from kvimo.core.systems import OsFamily
from kvimo.ui import icons, theme
from kvimo.ui.dialogs import _Dialog
from kvimo.ui.widgets import ZoneSlider, ignore_wheel


def _tr(text: str) -> str:
    return QCoreApplication.translate("transfer", text)


@dataclass(frozen=True)
class ImportView:
    """Dane do okien importu, zebrane w tle."""

    host: HostResources
    identity_free: bool = True            # nie ma tu maszyny o tym identyfikatorze
    networks: frozenset[str] = frozenset()


def file_filter() -> str:
    disks = " ".join(f"*.{e} *.{e.upper()}" for e in EXTENSIONS)
    return ";;".join((
        _tr("Dyski i maszyny ({patterns})").format(patterns=f"{disks} {MANIFEST}"),
        _tr("Wszystkie pliki (*)")))


def image_error_text(problem: ImageProblem) -> tuple[str, str]:
    """Tytuł i podpowiedź dla pliku, którego nie da się użyć."""
    return {
        ImageProblem.TOOL_MISSING: (
            _tr("Brakuje programu qemu-img"),
            _tr("Zainstaluj pakiet qemu-utils i spróbuj ponownie:\nsudo apt install qemu-utils")),
        ImageProblem.UNREADABLE: (
            _tr("Nie udało się odczytać dysku"),
            _tr("Sprawdź, czy plik jest cały i czy możesz go otworzyć. Jeśli używa go teraz "
                "inny program, wyłącz w nim maszynę.")),
        ImageProblem.UNKNOWN_FORMAT: (
            _tr("To nie jest znany plik dysku"),
            _tr("Kvimo czyta pliki VDI, VMDK, VHD, VHDX, qcow2 oraz surowe obrazy .img i .raw.")),
        ImageProblem.NEEDS_OTHER_FILE: (
            _tr("Ten plik to tylko część dysku"),
            _tr("Reszta danych jest w innym pliku, tak jest np. przy snapshotach. W programie, "
                "z którego pochodzi dysk, usuń snapshoty albo zapisz pełną kopię dysku.")),
        ImageProblem.ENCRYPTED: (
            _tr("Ten plik dysku jest zaszyfrowany"),
            _tr("Wyłącz szyfrowanie w programie, z którego pochodzi, i spróbuj ponownie.")),
        ImageProblem.CONVERT_FAILED: (
            _tr("Nie udało się przerobić dysku"),
            _tr("Plik może być uszkodzony. Szczegóły są pod przyciskiem poniżej.")),
    }[problem]


def uefi_shell_steps() -> str:
    """Co zrobić, gdy Linux z innego programu nie startuje w trybie UEFI."""
    return _tr(
        "Wpis startowy systemu został w poprzednim programie. Trzeba raz wskazać go ręcznie.\n\n"
        "1. Przy napisie „Shell>” wpisz kolejno (zamiast debian nazwa Twojego systemu):\n"
        "   FS0:\n"
        "   \\EFI\\debian\\grubx64.efi\n\n"
        "2. Gdy system wstanie, zapisz wpis na stałe. W terminalu maszyny (Debian, Ubuntu):\n"
        "   sudo grub-install")


class _NamedDialog(_Dialog):
    """Wspólna część: pole nazwy, uwagi na dole, przyciski."""

    def _add_name(self, proposed: str, existing: set[str]) -> None:
        self._existing = existing
        self._label(_tr("Nazwa"))
        self.name = QLineEdit(unique_name(proposed[:MAX_NAME - 5].strip() or "Maszyna", existing))
        self.name.setMaxLength(MAX_NAME)
        self.name.selectAll()
        self._layout.addWidget(self.name)
        self.problem = QLabel(objectName="cardNote")
        self._layout.addWidget(self.problem)

    def _label(self, text: str) -> None:
        self._layout.addWidget(QLabel(text, objectName="rowLabel"))

    def _note(self, text: str) -> QLabel:
        label = QLabel(text, objectName="cardNote")
        label.setWordWrap(True)
        self._layout.addWidget(label)
        return label

    def _space_note(self, needed: int, free: int) -> None:
        from kvimo.ui.vm_details import size_text

        self._fits = needed < free
        text = (_tr("Dyski zajmą około {needed} (wolne: {free}). Pliki źródłowe zostają bez zmian.")
                if self._fits else
                _tr("Za mało miejsca: dyski zajmą około {needed}, a wolne jest {free}."))
        self._note(text.format(needed=size_text(needed), free=size_text(free)))

    def _finish(self) -> None:
        cancel = QPushButton(icons.icon("close"), _tr("Anuluj"))
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        self.confirm = QPushButton(icons.icon("download", on_accent=True), _tr("Importuj"))
        self.confirm.setProperty("primary", True)
        self.confirm.setDefault(True)
        self.confirm.clicked.connect(self.accept)
        self._buttons.addWidget(cancel)
        self._buttons.addWidget(self.confirm)
        self._finish_layout()
        self.name.textChanged.connect(self._check)
        self._check()

    def _check(self, _text: str = "") -> None:
        from kvimo.ui.wizard_new_vm import name_problem_text

        problem = name_problem_text(name_problem(self.name.text(), self._existing))
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))
        self.confirm.setEnabled(self._fits and not problem)

    def new_name(self) -> str:
        return self.name.text().strip()


class ImportDiskDialog(_NamedDialog):
    """Maszyna z jednego pliku dysku. Plik nie mówi, jaki to system, więc pytamy."""

    def __init__(self, parent: QWidget | None, image: DiskImage, view: ImportView,
                 existing: set[str]) -> None:
        from kvimo.ui.vm_details import size_text

        file = os.path.basename(image.path)
        super().__init__(parent, _tr("Importuj dysk „{name}”").format(name=file), _tr(
            "Powstanie nowa maszyna z kopią tego dysku ({size}).").format(
                size=size_text(image.virtual_size)))
        self.setMinimumWidth(theme.METRICS.steps_width)
        self.image, self._view = image, view
        base = os.path.splitext(file)[0]
        self._add_name(base, existing)

        self.os_box = self._combo(_tr("System na dysku"),
                                  [(label, os_id) for os_id, label in systems.CHOICES])
        lower = base.lower()
        guess = ("http://microsoft.com/win/10" if "win" in lower and "10" in lower else
                 "http://microsoft.com/win/11" if "win" in lower else
                 next((s.uri for s in systems.SYSTEMS if s.key in lower), systems.GENERIC_LINUX))
        self.os_box.setCurrentIndex(max(0, self.os_box.findData(guess)))

        self.boot_box = self._combo(_tr("Sposób startu"), [
            (_tr("UEFI (nowsze systemy)"), True), (_tr("BIOS (starsze systemy)"), False)])
        self.boot_box.setCurrentIndex(0 if image.uefi else 1)
        self._note(_tr("Kvimo rozpoznało to po dysku. Zmień, jeśli system nie wystartuje.")
                   if image.uefi is not None else
                   _tr("Na dysku nie widać partycji. Jeśli system nie wystartuje, zmień to ustawienie."))

        self.device_box = self._combo(_tr("Dysk i karta sieciowa"), [
            (_tr("Zgodne z każdym systemem (zalecane)"), True),
            (_tr("Szybkie (virtio), jeśli system ma już sterowniki"), False)])

        self.cpu = ZoneSlider(_tr("Procesor"), lambda v: _tr("{n} z {total}").format(
            n=v, total=view.host.cpus))
        self.ram = ZoneSlider(_tr("Pamięć"), lambda v: f"{v} GB")
        sliders = QHBoxLayout()
        sliders.setSpacing(24)
        sliders.addWidget(self.cpu, 1)
        sliders.addWidget(self.ram, 1)
        self._layout.addLayout(sliders)
        self.os_box.currentIndexChanged.connect(self._limits)
        self._limits()
        self._space_note(image.file_size, view.host.free_disk_bytes)
        self._finish()

    def _combo(self, label: str, items: list[tuple[str, object]]) -> QComboBox:
        self._label(label)
        box = QComboBox()
        ignore_wheel(box)
        for text, data in items:
            box.addItem(text, data)
        self._layout.addWidget(box)
        return box

    def _limits(self, _index: int = 0) -> None:
        profile = profile_for(self.os_box.currentData())
        limits = resource_limits(self._view.host, profile)
        self.cpu.set_limits(limits.cpu, profile.default_cpus)
        self.ram.set_limits(limits.ram, profile.default_ram_gib)

    def spec(self) -> ImportSpec:
        os_id = self.os_box.currentData()
        return ImportSpec(self.new_name(), profile_for(os_id).key, self.cpu.value(),
                          self.ram.value(), self.image, self.boot_box.currentData(),
                          self.device_box.currentData(), os_id)

    def needs_uefi_hint(self) -> bool:
        """Linux w trybie UEFI bywa zależny od wpisu startowego, którego nie ma na dysku."""
        return (self.boot_box.currentData()
                and systems.family(self.os_box.currentData()) is not OsFamily.WINDOWS)


def skipped_text(tags: tuple[str, ...]) -> str:
    """Nazwy urządzeń, których Kvimo nie przeniesie, zrozumiale dla użytkownika."""
    known = {"hostdev": _tr("urządzenia przekazane z komputera (np. karta graficzna, USB)"),
             "filesystem": _tr("wspólne foldery"), "redirdev": _tr("przekazywanie USB do ekranu")}
    names = [known[t] for t in tags if t in known]
    if other := [t for t in tags if t not in known]:
        names.append(_tr("inne urządzenia ({names})").format(names=", ".join(other)))
    return ", ".join(names)


class ImportBundleDialog(_NamedDialog):
    """Maszyna z katalogu zapisanego przez „Eksportuj do plików”."""

    def __init__(self, parent: QWidget | None, bundle: Bundle, view: ImportView,
                 existing: set[str]) -> None:
        from kvimo.ui.vm_details import cores_text, size_text

        parts = [systems.label(bundle.os_id), cores_text(bundle.vcpus),
                 size_text(bundle.memory_mib * 1024 ** 2),
                 _tr("dyski: {sizes}").format(
                     sizes=", ".join(size_text(d.virtual_size) for d in bundle.disks))]
        super().__init__(parent, _tr("Importuj maszynę „{name}”").format(name=bundle.name),
                         "  ·  ".join(p for p in parts if p))
        self.setMinimumWidth(theme.METRICS.steps_width)
        self._add_name(bundle.name, existing)
        self.same = QCheckBox(_tr("To ta sama maszyna, przenoszona na ten komputer"))
        self.same.setChecked(view.identity_free)
        self.same.setEnabled(view.identity_free)
        self._layout.addWidget(self.same)
        self._note(_tr("Zachowa identyfikator i adresy kart sieciowych. Odznacz, jeśli oryginał "
                       "będzie dalej używany.") if view.identity_free else
                   _tr("Ta maszyna już jest na tym komputerze, więc powstanie jej kopia z nowym "
                       "identyfikatorem i adresami kart sieciowych."))
        if bundle.has_tpm:
            self._note(_tr("Maszyna dostanie nowy, pusty TPM. Jeśli jej dysk jest zaszyfrowany "
                           "(BitLocker), przygotuj klucz odzyskiwania."))
        if any(n not in view.networks for n in bundle.networks):
            self._note(_tr("Sieci tej maszyny nie ma na tym komputerze, więc jej karta trafi do "
                           "zwykłej sieci (default)."))
        if bundle.skipped:
            self._note(_tr("Nie zostaną przeniesione: {names}.").format(
                names=skipped_text(bundle.skipped)))
        self._space_note(sum(d.file_size for d in bundle.disks), view.host.free_disk_bytes)
        self._finish()


class ProgressDialog(_Dialog):
    """Postęp kopiowania. Nie blokuje reszty programu; kończy je tylko „Przerwij”."""

    def __init__(self, parent: QWidget | None, title: str, cancel: Callable[[], None]) -> None:
        super().__init__(parent, title, _tr("Możesz w tym czasie korzystać z innych maszyn."))
        self._cancel = cancel
        self.status = QLabel(_tr("Przygotowuję…"), objectName="muted")
        self._layout.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 0)
        self._layout.addWidget(self.bar)
        self.b_stop = QPushButton(icons.icon("close"), _tr("Przerwij"))
        self.b_stop.setAutoDefault(False)
        self.b_stop.clicked.connect(self._stop)
        self._buttons.addWidget(self.b_stop)
        self._finish_layout()

    def show_progress(self, text: str, done: int, total: int) -> None:
        from kvimo.ui.vm_details import size_text

        if not self.b_stop.isEnabled():
            return   # już przerywamy
        if total <= 0:
            self.bar.setRange(0, 0)
            self.status.setText(text)
            return
        self.bar.setRange(0, 1000)
        self.bar.setValue(done * 1000 // total)
        self.status.setText(_tr("{what}: {done} z {total}").format(
            what=text, done=size_text(done), total=size_text(total)))

    def _stop(self) -> None:
        self.b_stop.setEnabled(False)
        self.status.setText(_tr("Przerywam…"))
        self._cancel()

    def reject(self) -> None:
        """Esc i krzyżyk nic nie robią: przypadkiem nie przerwą długiego kopiowania."""

    def finish(self) -> None:
        self.hide()
        self.deleteLater()
