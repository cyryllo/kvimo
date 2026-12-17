"""Okno "Ustawienia" programu (przycisk w górnym pasku, jak w makiecie)."""

from __future__ import annotations

from PyQt6.QtCore import QCoreApplication, QSize
from PyQt6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from kvimo.core.settings import Settings
from kvimo.ui import icons, theme


def _tr(text: str) -> str:
    return QCoreApplication.translate("settings", text)


class SettingsDialog(QDialog):
    """Zmienia kopię ustawień; po "Zapisz" okno główne zapisuje je do pliku."""

    def __init__(self, parent: QWidget | None, settings: Settings, tray_available: bool) -> None:
        super().__init__(parent)
        self.setWindowTitle(_tr("Ustawienia"))
        self.setMinimumWidth(theme.METRICS.card_width - 80)
        col = QVBoxLayout(self)
        col.setContentsMargins(28, 24, 28, 20)
        col.setSpacing(12)
        col.addWidget(QLabel(_tr("Ustawienia"), objectName="cardTitle"))

        self.close_to_tray = QCheckBox(_tr("Zamknięcie okna chowa Kvimo do zasobnika systemowego"))
        self.close_to_tray.setChecked(settings.close_to_tray)
        self.close_to_tray.setEnabled(tray_available)
        col.addWidget(self.close_to_tray)
        note = QLabel(_tr("Maszyny działają dalej, a Kvimo wraca po kliknięciu ikony w zasobniku. "
                          "Program zamkniesz z menu tej ikony albo skrótem Ctrl+Q.")
                      if tray_available else
                      _tr("Ten pulpit nie ma zasobnika systemowego, więc zamknięcie okna kończy "
                          "program."), objectName="cardNote")
        note.setWordWrap(True)
        col.addWidget(note)

        self.console_tips = QCheckBox(_tr("Pokazuj podpowiedź przed otwarciem ekranu maszyny"))
        self.console_tips.setChecked(settings.show_console_tips)
        col.addWidget(self.console_tips)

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
        col.addSpacing(8)
        col.addLayout(buttons)

    def apply_to(self, settings: Settings) -> None:
        settings.close_to_tray = self.close_to_tray.isChecked()
        settings.show_console_tips = self.console_tips.isChecked()
