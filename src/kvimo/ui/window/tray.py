"""Zasobnik systemowy (ikona, chowanie okna, Zakończ) i okno Ustawienia.

Część okna głównego (MainWindow dziedziczy tę klasę). Metody korzystają z pól
okna (connection, details, machine_list, run_task...). Teksty przez _tr() z kontekstem
"MainWindow": tak jak przed wydzieleniem, więc tłumaczenia pasują bez zmian.
"""

from __future__ import annotations

import logging

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from kvimo.core import rdp, settings
from kvimo.core.machines import MachineInfo, MachineState
from kvimo.ui import theme
from kvimo.ui.dialogs import ErrorDialog
from kvimo.ui.icons import app_icon, icon
from kvimo.ui.machine_list import state_text

log = logging.getLogger(__name__)


def _tr(text: str) -> str:
    return QCoreApplication.translate("MainWindow", text)


class TrayMixin:
    """Ikona w zasobniku systemowym i okno Ustawienia."""

    # --- zasobnik systemowy i ustawienia ----------------------------------------------

    def _build_tray(self) -> QSystemTrayIcon | None:
        """Ikona w zasobniku: kliknięcie pokazuje/chowa okno, menu: maszyny, Pokaż, Zakończ."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return None
        tray = QSystemTrayIcon(app_icon(), self)
        tray.setToolTip("Kvimo")
        tray.setContextMenu(self.tray_menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        return tray

    def refresh_tray_menu(self) -> None:
        """Układa menu od nowa: podmenu z akcjami dla każdej maszyny.

        DLACZEGO przy każdej zmianie listy, a nie w chwili otwarcia menu: w KDE i GNOME
        menu rysuje pulpit (przez D-Bus) i nie czeka, aż program je uzupełni.
        """
        menu = self.tray_menu
        # Podmenu są osobnymi obiektami: clear() ich nie usuwa.
        for submenu in self._tray_submenus:
            submenu.deleteLater()
        self._tray_submenus = []
        menu.clear()
        menu.addAction(_tr("Pokaż Kvimo"), self.show_from_tray)
        menu.addSeparator()
        for info in self._tray_machines():
            # "&" w menu oznacza skrót klawiszowy, więc w nazwie trzeba go podwoić.
            name = info.name.replace("&", "&&")
            submenu = QMenu(f"{name} ({state_text(info.state)})", menu)
            for text, shape, action in self._tray_actions(info.state):
                submenu.addAction(icon(shape), text,
                                  lambda u=info.uuid, a=action: self.run_action(u, a))
            submenu.setEnabled(not submenu.isEmpty())
            self._tray_submenus.append(submenu)
            menu.addMenu(submenu)
        if self._tray_submenus:
            menu.addSeparator()
        menu.addAction(_tr("Zakończ"), self.quit_app)

    def _tray_machines(self) -> list[MachineInfo]:
        if self._connection is None:
            return []
        infos = [self.machine_list.info(u) for u in self.machine_list.uuids()]
        # Wyłączonego szablonu się nie uruchamia, więc nie ma dla niego akcji.
        shown = (i for i in infos if i is not None
                 and not (i.template and i.state is MachineState.SHUTOFF))
        return sorted(shown, key=lambda i: i.name.casefold())

    @staticmethod
    def _tray_actions(state: MachineState) -> list[tuple[str, str, str]]:
        """(tekst, ikona, akcja). Bez wymuszania wyłączenia: za łatwo o pomyłkę w menu."""
        screen = (_tr("Otwórz ekran"), "monitor", "open_screen")
        return {
            MachineState.SHUTOFF: [(_tr("Uruchom"), "play", "start")],
            MachineState.RUNNING: [screen, (_tr("Wyłącz"), "power", "shutdown")],
            MachineState.PAUSED: [(_tr("Wznów"), "play", "resume"), screen],
        }.get(state, [])

    def notify(self, text: str) -> None:
        """Dymek z zasobnika, gdy okno jest schowane."""
        if self.tray_active():
            self.tray.showMessage("Kvimo", text, app_icon(), 6000)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self.show_from_tray()

    def show_from_tray(self) -> None:
        self._quit_after_clone = self._quitting = False   # użytkownik wrócił do programu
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

        dialog = SettingsDialog(self, self.settings, self.tray_active(),
                                rdp.installed_clients(), rdp.krdc_ready())
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        dialog.apply_to(self.settings)
        self.details.apps_page.set_folder(settings.shared_folder(self.settings))
        theme.apply(QApplication.instance(), self.settings.theme)   # od razu, bez restartu
        try:
            settings.save(self.settings)
        except OSError as exc:
            ErrorDialog(self, _tr("Nie udało się zapisać ustawień"),
                        _tr("Szczegóły techniczne są pod przyciskiem poniżej."), repr(exc)).exec()
