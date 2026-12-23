"""Okno "Ustawienia" programu (przycisk w górnym pasku, jak w makiecie)."""

from __future__ import annotations

from PyQt6.QtCore import QCoreApplication, QSize
from PyQt6.QtWidgets import QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from kvimo.core.settings import LANGUAGES, Settings
from kvimo.ui import icons, theme
from kvimo.ui.widgets import ignore_wheel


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

        theme_row = QHBoxLayout()
        theme_row.addWidget(QLabel(_tr("Wygląd")))
        self.theme = QComboBox()
        ignore_wheel(self.theme)
        for key, name in (("", _tr("Jak w systemie")), ("light", _tr("Jasny")),
                          ("dark", _tr("Ciemny"))):
            self.theme.addItem(name, key)
        self.theme.setCurrentIndex(max(0, self.theme.findData(settings.theme)))
        theme_row.addWidget(self.theme)
        theme_row.addStretch(1)
        col.addSpacing(4)
        col.addLayout(theme_row)

        # Język: nazwy języków zawsze w ich własnym języku, żeby dało się je
        # rozpoznać niezależnie od obecnego tłumaczenia.
        lang_row = QHBoxLayout()
        lang_row.addWidget(QLabel(_tr("Język programu")))
        self.language = QComboBox()
        ignore_wheel(self.language)
        self.language.addItem(_tr("Jak w systemie"), "")
        for code, name in zip(LANGUAGES, ("Polski", "English")):
            self.language.addItem(name, code)
        self.language.setCurrentIndex(max(0, self.language.findData(settings.language)))
        lang_row.addWidget(self.language)
        lang_row.addStretch(1)
        col.addSpacing(4)
        col.addLayout(lang_row)
        lang_note = QLabel(_tr("Nowy język pojawi się po ponownym uruchomieniu Kvimo."),
                           objectName="cardNote")
        lang_note.setWordWrap(True)
        col.addWidget(lang_note)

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
        settings.language = self.language.currentData()
        settings.theme = self.theme.currentData()
