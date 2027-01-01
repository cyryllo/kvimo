"""Okno "Ustawienia" programu (przycisk w górnym pasku, jak w makiecie)."""

from __future__ import annotations


from PyQt6.QtCore import QCoreApplication, QSize
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QVBoxLayout, QWidget,
)

from kvimo.core.settings import (
    LANGUAGES, RDP_CLIENTS, Settings, default_apps_folder, shared_folder,
)
from kvimo.ui import icons, theme
from kvimo.ui.widgets import ignore_wheel


def _tr(text: str) -> str:
    return QCoreApplication.translate("settings", text)


class SettingsDialog(QDialog):
    """Zmienia kopię ustawień; po "Zapisz" okno główne zapisuje je do pliku."""

    def __init__(self, parent: QWidget | None, settings: Settings, tray_available: bool,
                 rdp_clients: list[str] | None = None, krdc_ready: bool = False) -> None:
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

        # Programy z Windows i pulpit przez RDP.
        rdp_row = QHBoxLayout()
        rdp_row.addWidget(QLabel(_tr("Pulpit Windows (RDP) otwiera")))
        self.rdp_client = QComboBox()
        ignore_wheel(self.rdp_client)
        self.rdp_client.addItem(_tr("Automatycznie"), "")
        for key, name in zip(RDP_CLIENTS, ("KRDC", "Remmina", "FreeRDP")):
            installed = key in (rdp_clients or [])
            self.rdp_client.addItem(
                name if installed else _tr("{name} (niezainstalowany)").format(name=name), key)
        self.rdp_client.setCurrentIndex(max(0, self.rdp_client.findData(settings.rdp_client)))
        rdp_row.addWidget(self.rdp_client)
        rdp_row.addStretch(1)
        col.addSpacing(4)
        col.addLayout(rdp_row)

        apps_row = QHBoxLayout()
        apps_row.addWidget(QLabel(_tr("Programy z Windows otwiera")))
        self.apps_client = QComboBox()
        ignore_wheel(self.apps_client)
        self.apps_client.addItem("FreeRDP", "")
        self.apps_client.addItem(
            "KRDC" if krdc_ready else _tr("KRDC (wymaga pakietów krdc i bubblewrap)"), "krdc")
        self.apps_client.setCurrentIndex(max(0, self.apps_client.findData(settings.apps_client)))
        apps_row.addWidget(self.apps_client)
        apps_row.addStretch(1)
        col.addLayout(apps_row)

        folder_row = QHBoxLayout()
        self.share_folder = QCheckBox(_tr("Katalog wymiany z Windows:"))
        self.share_folder.setChecked(bool(shared_folder(settings)))
        folder_row.addWidget(self.share_folder)
        self.folder = QLineEdit(shared_folder(settings) or default_apps_folder())
        self.folder.setAccessibleName(_tr("Katalog wymiany z Windows"))
        self.b_folder = QPushButton(icons.icon("folder"), _tr("Wybierz…"))
        self.b_folder.clicked.connect(self._choose_folder)
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(self.b_folder)
        for widget in (self.folder, self.b_folder):
            widget.setEnabled(self.share_folder.isChecked())
            self.share_folder.toggled.connect(widget.setEnabled)
        col.addLayout(folder_row)
        folder_note = QLabel(_tr("Programy otwierane z Windows i pulpit przez FreeRDP zobaczą go jako dysk "
                                 "„Linux” w „Ten komputer”. Mogą w nim czytać, zmieniać i usuwać pliki."),
                             objectName="cardNote")
        folder_note.setWordWrap(True)
        col.addWidget(folder_note)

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

    def _choose_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, _tr("Katalog wymiany z Windows"),
                                                self.folder.text())
        if path:
            self.folder.setText(path)

    def apply_to(self, settings: Settings) -> None:
        settings.close_to_tray = self.close_to_tray.isChecked()
        settings.show_console_tips = self.console_tips.isChecked()
        settings.language = self.language.currentData()
        settings.theme = self.theme.currentData()
        settings.rdp_client = self.rdp_client.currentData()
        settings.apps_client = self.apps_client.currentData()
        folder = self.folder.text().strip() if self.share_folder.isChecked() else ""
        # None: dalej folder domyślny, który Kvimo samo zakłada.
        settings.apps_folder = None if folder == default_apps_folder() else folder
