"""Zasobnik systemowy (ikona, chowanie okna, Zakończ) i okno Ustawienia.

Część okna głównego (MainWindow dziedziczy tę klasę). Metody korzystają z pól
okna (connection, details, machine_list, run_task...). Teksty przez _tr() z kontekstem
"MainWindow": tak jak przed wydzieleniem, więc tłumaczenia pasują bez zmian.
"""

from __future__ import annotations

import logging

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QMenu, QSystemTrayIcon

from kvimo.core import settings
from kvimo.ui.dialogs import ErrorDialog
from kvimo.ui.icons import app_icon

log = logging.getLogger(__name__)


def _tr(text: str) -> str:
    return QCoreApplication.translate("MainWindow", text)


class TrayMixin:
    """Ikona w zasobniku systemowym i okno Ustawienia."""

    # --- zasobnik systemowy i ustawienia ----------------------------------------------

    def _build_tray(self) -> QSystemTrayIcon | None:
        """Ikona w zasobniku: kliknięcie pokazuje/chowa okno, menu: Pokaż, Zakończ."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return None
        tray = QSystemTrayIcon(app_icon(), self)
        tray.setToolTip("Kvimo")
        menu = QMenu(self)
        menu.addAction(_tr("Pokaż Kvimo"), self.show_from_tray)
        menu.addSeparator()
        menu.addAction(_tr("Zakończ"), self.quit_app)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        return tray

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self.show_from_tray()

    def show_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def tray_active(self) -> bool:
        return self.tray is not None and self.tray.isVisible()

    def quit_app(self) -> None:
        """Kończy program naprawdę (z menu zasobnika albo Ctrl+Q)."""
        self._quitting = True
        self.close()

    def open_settings(self) -> None:
        from kvimo.ui.settings_dialog import SettingsDialog

        dialog = SettingsDialog(self, self.settings, self.tray_active())
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        dialog.apply_to(self.settings)
        try:
            settings.save(self.settings)
        except OSError as exc:
            ErrorDialog(self, _tr("Nie udało się zapisać ustawień"),
                        _tr("Szczegóły techniczne są pod przyciskiem poniżej."), repr(exc)).exec()
