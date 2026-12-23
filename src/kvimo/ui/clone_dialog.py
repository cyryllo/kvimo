"""Okno "Klonuj maszynę": nazwa kopii, potrzebne miejsce i ostrzeżenia."""

from __future__ import annotations

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QLabel, QLineEdit, QPushButton, QWidget

from kvimo.core.builder import MAX_NAME, name_problem, unique_name
from kvimo.core.clone import CloneInfo
from kvimo.ui import icons
from kvimo.ui.dialogs import _Dialog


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


class CloneDialog(_Dialog):
    def __init__(self, parent: QWidget | None, name: str, info: CloneInfo, windows: bool,
                 existing: set[str]) -> None:
        from kvimo.ui.vm_details import size_text

        super().__init__(parent, _tr("Klonuj maszynę „{name}”").format(name=name),
                         _tr("Powstanie niezależna kopia z własnymi dyskami. Snapshoty nie są "
                             "kopiowane, tylko obecny stan maszyny."))
        self._existing = existing
        self._fits = info.fits
        self._layout.addWidget(QLabel(_tr("Nazwa kopii"), objectName="rowLabel"))
        self.name = QLineEdit(proposed_name(name, existing))
        self.name.setMaxLength(MAX_NAME)
        self.name.selectAll()
        self._layout.addWidget(self.name)
        self.problem = QLabel(objectName="cardNote")
        self._layout.addWidget(self.problem)

        needed, free = size_text(info.needed_bytes), size_text(info.free_bytes)
        if info.fits:
            space = _tr("Kopia zajmie około {needed} (wolne: {free}).").format(
                needed=needed, free=free)
        else:
            space = _tr("Za mało miejsca: kopia zajmie około {needed}, a wolne jest {free}."
                        ).format(needed=needed, free=free)
        self.notes = [space]
        if windows:
            self.notes.append(_tr("Windows w kopii może poprosić o ponowną aktywację."))
        if info.has_tpm:
            self.notes.append(_tr(
                "Kopia dostaje nowy, pusty TPM. Jeśli dysk jest zaszyfrowany BitLockerem, "
                "przygotuj klucz odzyskiwania: kopia poprosi o niego przy starcie. Logowanie "
                "kodem PIN trzeba będzie ustawić od nowa."))
        for text in self.notes:
            label = QLabel(text, objectName="cardNote")
            label.setWordWrap(True)
            self._layout.addWidget(label)

        cancel = QPushButton(icons.icon("close"), _tr("Anuluj"))
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        self.confirm = QPushButton(icons.icon("copy", on_accent=True), _tr("Klonuj"))
        self.confirm.setProperty("primary", True)
        self.confirm.setDefault(True)
        self.confirm.clicked.connect(self.accept)
        self._buttons.addWidget(cancel)
        self._buttons.addWidget(self.confirm)
        self._finish_layout()
        self.name.textChanged.connect(self._update)
        self._update()

    def _update(self, _text: str = "") -> None:
        from kvimo.ui.wizard_new_vm import name_problem_text

        problem = name_problem_text(name_problem(self.name.text(), self._existing))
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))
        if self.isVisible():
            self._fit_height()
        self.confirm.setEnabled(self._fits and not problem)

    def new_name(self) -> str:
        return self.name.text().strip()
