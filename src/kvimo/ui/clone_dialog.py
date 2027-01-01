"""Okno klonowania maszyny i tworzenia maszyny z szablonu: mały konfigurator.

CO: nazwa, procesor i pamięć (suwaki jak w kreatorze), karty sieciowe i rozmiar
dysku. Na starcie wszystko jest takie jak w oryginale; options() zwraca tylko to,
co użytkownik zmienił. Okno nie woła core poza zwykłymi obliczeniami.
"""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtCore import QCoreApplication, QSize, QTimer
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QSpinBox,
    QVBoxLayout, QWidget,
)

from kvimo.core.builder import (
    MAX_NAME, HostResources, name_problem, profile_for, resource_limits, unique_name,
)
from kvimo.core.clone import CloneInfo, CloneOptions, NicChoice
from kvimo.core.guest import AGENT_CHANNEL
from kvimo.core.identity import hostname_for
from kvimo.core.machines import MachineDetails, NetworkKind
from kvimo.core.networks import NetworkSummary, Nic, NicTarget
from kvimo.hw.hostnet import HostInterface, IfaceKind
from kvimo.ui import icons, theme
from kvimo.ui.dialogs import _Dialog
from kvimo.ui.widgets import ZoneSlider, ignore_wheel

GIB = 1024 ** 3
MAX_NICS = 4


def _tr(text: str) -> str:
    return QCoreApplication.translate("clone", text)


def proposed_name(name: str, existing: set[str]) -> str:
    """"Debian 13" -> "Debian 13 – kopia", a gdy zajęta: "Debian 13 – kopia (2)"."""
    suffix = _tr(" – kopia")
    room = MAX_NAME - len(suffix) - len(" (99)")
    return unique_name(name[:room].rstrip() + suffix, existing)


def identity_steps() -> str:
    """Co zmienić w sklonowanym Linuksie, żeby nie podszywał się pod oryginał."""
    return _tr(
        "Wpisz w terminalu kopii (Debian, Ubuntu i podobne):\n\n"
        "1. Nowa nazwa komputera:\n"
        "   sudo hostnamectl set-hostname nowa-nazwa\n"
        "   Popraw też starą nazwę w pliku /etc/hosts.\n\n"
        "2. Nowy identyfikator systemu:\n"
        "   sudo rm -f /etc/machine-id /var/lib/dbus/machine-id\n"
        "   sudo systemd-machine-id-setup\n\n"
        "3. Nowe klucze serwera SSH (jeśli go używasz):\n"
        "   sudo rm /etc/ssh/ssh_host_*\n"
        "   sudo ssh-keygen -A\n\n"
        "4. Uruchom kopię ponownie:\n"
        "   sudo reboot")


def template_steps(windows: bool) -> str:
    """Jak przygotować system, zanim maszyna zostanie szablonem."""
    if windows:
        return _tr(
            "Program sysprep przygotowuje Windows do powielania: każda nowa maszyna dostanie\n"
            "własną nazwę i identyfikator, a przy pierwszym starcie zapyta o konto i język.\n\n"
            "1. Zrób snapshot maszyny, żeby móc wrócić, gdyby coś poszło nie tak.\n\n"
            "2. Jeśli dysk jest zaszyfrowany BitLockerem, wyłącz szyfrowanie\n"
            "   (wiersz polecenia jako administrator) i poczekaj na koniec:\n"
            "   manage-bde -off C:\n"
            "   manage-bde -status C:\n\n"
            "3. Uruchom w tym samym oknie:\n"
            "   C:\\Windows\\System32\\Sysprep\\sysprep.exe /generalize /oobe /shutdown\n\n"
            "4. Windows sam się wyłączy. Nie uruchamiaj go już,\n"
            "   tylko zmień maszynę w szablon."
            "\n\n"
            "Jeśli sysprep pokaże błąd, otwórz plik:\n"
            "   C:\\Windows\\System32\\Sysprep\\Panther\\setuperr.log\n"
            "Zdanie „Package … was installed for a user, but not provisioned for all users”\n"
            "oznacza aplikację ze Sklepu, która przeszkadza. Usuń ją w PowerShell jako\n"
            "administrator (wpisz jej nazwę do pierwszego znaku _) i powtórz krok 3:\n"
            "   Get-AppxPackage -AllUsers NAZWA | Remove-AppxPackage -AllUsers\n"
            "Takich aplikacji może być kilka.")
    return _tr(
        "W terminalu maszyny (Debian, Ubuntu i podobne), tuż przed wyłączeniem:\n\n"
        "1. Zainstaluj agenta. Dzięki niemu Kvimo samo nada nowym maszynom nazwę i klucze SSH:\n"
        "   sudo apt install qemu-guest-agent\n\n"
        "2. Wyczyść identyfikator systemu. Każda nowa maszyna utworzy sobie własny:\n"
        "   sudo truncate -s 0 /etc/machine-id\n\n"
        "3. Wyłącz maszynę i nie uruchamiaj jej już, tylko zmień w szablon:\n"
        "   sudo poweroff\n\n"
        "Bez agenta w każdej nowej maszynie zmień nazwę i klucze serwera SSH ręcznie:\n"
        "   sudo hostnamectl set-hostname nowa-nazwa\n"
        "   sudo rm /etc/ssh/ssh_host_*\n"
        "   sudo ssh-keygen -A\n"
        "   sudo reboot")


@dataclass(frozen=True)
class CloneView:
    """Dane do okna, zebrane w tle przez okno główne."""

    info: CloneInfo
    details: MachineDetails
    host: HostResources
    nics: list[Nic]
    networks: list[NetworkSummary]
    uplink: HostInterface | None
    bridge: str                     # działający most hosta albo ""


def nic_targets(view: CloneView) -> list[tuple[str, NicTarget]]:
    """Dokąd można podłączyć kartę: (opis, cel). Tylko to, co teraz działa."""
    from kvimo.ui.network_tab import kind_text

    result = [(f"{n.name}: {kind_text(n.kind)}", NicTarget("network", n.name))
              for n in view.networks if n.active and n.kind is not NetworkKind.OTHER]
    if view.bridge:
        result.append((_tr("Jak zwykła karta (most {name})").format(name=view.bridge),
                       NicTarget("bridge", view.bridge)))
    up = view.uplink
    if up is not None and up.kind is not IfaceKind.WIFI:
        # Gdy komputer ma most, karta fizyczna siedzi w nim (tak samo robi strona Sieć).
        iface = up.ports[0] if up.ports else up.name
        result.append((_tr("Jak zwykła karta ({iface}); nie widzi się z tym komputerem").format(
            iface=iface), NicTarget("direct", iface)))
    return result


class NicList(QWidget):
    """Karty sieciowe nowej maszyny: wybór sieci dla każdej, dodawanie i usuwanie."""

    def __init__(self, view: CloneView, resized) -> None:  # noqa: ANN001
        super().__init__()
        self._targets = nic_targets(view)
        self._resized = resized
        # Wiersze zawsze w pełnej wysokości: to okno ma urosnąć, a nie lista się ścisnąć.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._col = QVBoxLayout(self)
        self._col.setContentsMargins(0, 0, 0, 0)
        self._col.setSpacing(8)
        self.rows: list[tuple[int | None, QComboBox, QWidget]] = []
        self.add = QPushButton(icons.icon("plus"), _tr("Dodaj kartę"))
        self.add.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
        self.add.setAutoDefault(False)
        self.add.clicked.connect(lambda: self.add_row(None, None))
        line = QHBoxLayout()
        line.addWidget(self.add)
        line.addStretch(1)
        self._col.addLayout(line)
        for i, nic in enumerate(view.nics):
            self.add_row(i, NicTarget(nic.type, nic.source))
        self._start = self._choices()

    def add_row(self, origin: int | None, current: NicTarget | None) -> None:
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        combo = QComboBox()
        ignore_wheel(combo)
        for text, target in self._targets:
            combo.addItem(text, target)
        if current is not None:
            index = next((i for i, (_t, target) in enumerate(self._targets) if target == current), -1)
            if index < 0:
                # Sieć wyłączona albo spoza listy: zostaje, dopóki użytkownik jej nie zmieni.
                combo.insertItem(0, _tr("Jak w oryginale ({name})").format(name=current.source),
                                 current)
                index = 0
            combo.setCurrentIndex(index)
        remove = QPushButton(icons.icon("trash"), "")
        remove.setAutoDefault(False)
        remove.setToolTip(_tr("Usuń kartę"))
        remove.setAccessibleName(_tr("Usuń kartę"))
        entry = (origin, combo, box)
        remove.clicked.connect(lambda: self._remove(entry))
        row.addWidget(combo, 1)
        row.addWidget(remove)
        self.rows.append(entry)
        self._col.insertWidget(len(self.rows) - 1, box)
        box.show()
        self._changed()

    def _remove(self, entry: tuple[int | None, QComboBox, QWidget]) -> None:
        self.rows.remove(entry)
        self._col.removeWidget(entry[2])
        entry[2].hide()
        entry[2].deleteLater()
        self._changed()

    def _changed(self) -> None:
        self.add.setEnabled(bool(self._targets) and len(self.rows) < MAX_NICS)
        self._resized()

    def _choices(self) -> tuple[NicChoice, ...]:
        return tuple(NicChoice(origin, combo.currentData()) for origin, combo, _b in self.rows)

    def choices(self) -> tuple[NicChoice, ...] | None:
        """Karty nowej maszyny albo None, gdy nic nie zmieniono."""
        chosen = self._choices()
        return None if chosen == self._start else chosen


class CloneDialog(_Dialog):
    def __init__(self, parent: QWidget | None, view: CloneView, existing: set[str]) -> None:
        from kvimo.ui.vm_details import cores_text, size_text

        name, info = view.details.info.name, view.info
        self.from_template = view.details.info.template
        if self.from_template:
            title = _tr("Nowa maszyna z szablonu „{name}”").format(name=name)
            text = _tr("Powstanie maszyna z własnymi dyskami, niezależna od szablonu.")
        else:
            title = _tr("Klonuj maszynę „{name}”").format(name=name)
            text = _tr("Powstanie niezależna kopia z własnymi dyskami. Snapshoty nie są "
                       "kopiowane, tylko obecny stan maszyny.")
        super().__init__(parent, title, text)
        self.setMinimumWidth(theme.METRICS.steps_width)
        self._existing = existing
        self._view = view

        self._label(_tr("Nazwa"))
        self.name = QLineEdit(unique_name(name, existing) if self.from_template
                              else proposed_name(name, existing))
        self.name.setMaxLength(MAX_NAME)
        self.name.selectAll()
        self._layout.addWidget(self.name)
        self.problem = QLabel(objectName="cardNote")
        self._layout.addWidget(self.problem)

        # Procesor i pamięć obok siebie: okno mieści się też na niskim ekranie laptopa.
        self.cpu = ZoneSlider(_tr("Procesor"), lambda v: _tr("{n} z {total}").format(
            n=v, total=cores_text(view.host.cpus)))
        self.ram = ZoneSlider(_tr("Pamięć"), lambda v: f"{v} GB")
        limits = resource_limits(view.host, profile_for(view.details.os_id))
        self.cpu.set_limits(limits.cpu, view.details.info.vcpus)
        self.ram.set_limits(limits.ram, round(view.details.info.memory_mib / 1024))
        self._loaded = (self.cpu.value(), self.ram.value())
        sliders = QHBoxLayout()
        sliders.setSpacing(24)
        sliders.addWidget(self.cpu, 1)
        sliders.addWidget(self.ram, 1)
        self._layout.addLayout(sliders)

        self._label(_tr("Karty sieciowe"))
        self.nics = NicList(view, self._refit)
        self._layout.addWidget(self.nics)

        # Dysk tylko w górę: zmniejszenie ucięłoby dane.
        self._disk_gib = -(-info.disk_bytes // GIB)
        room = max(0, info.free_bytes - info.needed_bytes - 1) // GIB
        self.disk = QSpinBox()
        ignore_wheel(self.disk)
        self.disk.setSuffix(" GB")
        self.disk.setRange(self._disk_gib, self._disk_gib + room)
        self.disk.setEnabled(bool(info.disk_bytes) and room > 0)
        row = QHBoxLayout()
        row.addWidget(QLabel(_tr("Rozmiar dysku"), objectName="rowLabel"))
        row.addWidget(self.disk)
        row.addStretch(1)
        self._layout.addLayout(row)
        self.disk_note = QLabel(_tr("Partycję w systemie trzeba potem powiększyć samemu."),
                                objectName="cardNote")
        self._layout.addWidget(self.disk_note)

        self.start_box = QCheckBox(_tr("Uruchom maszynę i otwórz jej ekran po utworzeniu"))
        self.start_box.setChecked(self.from_template)
        self._layout.addWidget(self.start_box)

        # Własna nazwa i klucze: tylko Linux i tylko z kanałem agenta (core/identity.py).
        self.identity_box = QCheckBox(_tr("Nadaj własną nazwę komputera i klucze SSH przy "
                                          "pierwszym starcie"))
        possible = (not view.details.is_windows and AGENT_CHANNEL in view.details.channels)
        self.identity_box.setVisible(possible)
        self.identity_box.setChecked(possible and self.from_template)
        self._layout.addWidget(self.identity_box)
        self.identity_note = QLabel(objectName="cardNote")
        self.identity_note.setWordWrap(True)
        self.identity_note.setVisible(possible)
        self._layout.addWidget(self.identity_note)

        needed, free = size_text(info.needed_bytes), size_text(info.free_bytes)
        if info.fits:
            space = _tr("Kopia zajmie około {needed} (wolne: {free}).").format(
                needed=needed, free=free)
        else:
            space = _tr("Za mało miejsca: kopia zajmie około {needed}, a wolne jest {free}."
                        ).format(needed=needed, free=free)
        self.notes = [space]
        if view.details.is_windows:
            self.notes.append(_tr("Windows w kopii może poprosić o ponowną aktywację."))
        if info.has_tpm and not view.details.is_windows:
            self.notes.append(_tr(
                "Kopia dostaje nowy, pusty TPM. Jeśli dysk odblokowuje się przez TPM, kopia "
                "poprosi o zwykłe hasło do dysku."))
        elif info.has_tpm:
            self.notes.append(_tr(
                "Kopia dostaje nowy, pusty TPM. Jeśli dysk jest zaszyfrowany BitLockerem, "
                "przygotuj klucz odzyskiwania: kopia poprosi o niego przy starcie. Logowanie "
                "kodem PIN trzeba będzie ustawić od nowa."))
        for note in self.notes:
            label = QLabel(note, objectName="cardNote")
            label.setWordWrap(True)
            self._layout.addWidget(label)

        cancel = QPushButton(icons.icon("close"), _tr("Anuluj"))
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        self.confirm = QPushButton(
            icons.icon("plus" if self.from_template else "copy", on_accent=True),
            _tr("Utwórz maszynę") if self.from_template else _tr("Klonuj"))
        self.confirm.setProperty("primary", True)
        self.confirm.setDefault(True)
        self.confirm.clicked.connect(self.accept)
        self._buttons.addWidget(cancel)
        self._buttons.addWidget(self.confirm)
        self._finish_layout()
        self.name.textChanged.connect(self._update)
        self.disk.valueChanged.connect(self._update)
        self.identity_box.toggled.connect(self._update)
        self._update()

    def _label(self, text: str) -> None:
        self._layout.addWidget(QLabel(text, objectName="rowLabel"))

    def _refit(self) -> None:
        # Dopiero po przeliczeniu układu: nowy wiersz nie ma jeszcze wysokości.
        QTimer.singleShot(0, self._refit_now)

    def _refit_now(self) -> None:
        if self.isVisible():
            self.setMinimumHeight(0)
            self._layout.activate()
            self._fit_height()

    def _update(self, _value: object = None) -> None:
        from kvimo.ui.wizard_new_vm import name_problem_text

        problem = name_problem_text(name_problem(self.name.text(), self._existing))
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))
        self.identity_note.setText(_tr(
            "Nazwa komputera: {name}. W maszynie musi być pakiet qemu-guest-agent; działa "
            "w Debianie, Ubuntu i podobnych.").format(name=hostname_for(self.name.text())))
        self.identity_note.setVisible(self.identity_box.isChecked())
        self.disk_note.setVisible(self.disk.value() > self._disk_gib)
        self.confirm.setEnabled(self._view.info.fits and not problem)
        self._refit()

    def new_name(self) -> str:
        return self.name.text().strip()

    def hostname(self) -> str:
        """Nazwa komputera do nadania przy pierwszym starcie. Pusta: bez zmian w systemie."""
        return hostname_for(self.new_name()) if self.identity_box.isChecked() else ""

    def options(self) -> CloneOptions:
        """Tylko to, co zmieniono: np. pamięć spoza podziałki (3 GB) zostaje bez zmian."""
        cpu, ram, disk = self.cpu.value(), self.ram.value(), self.disk.value()
        return CloneOptions(
            vcpus=cpu if cpu != self._loaded[0] else None,
            memory_mib=ram * 1024 if ram != self._loaded[1] else None,
            nics=self.nics.choices(),
            disk_bytes=disk * GIB if disk > self._disk_gib else None)
