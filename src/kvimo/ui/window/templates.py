"""Zmiana maszyny w szablon i z powrotem.

Część okna głównego (MainWindow dziedziczy tę klasę), jak pozostałe moduły w ui/window.
Tworzenie maszyny z szablonu to klonowanie: ui/window/clone.py.
"""

from __future__ import annotations

from PyQt6.QtCore import QCoreApplication

from kvimo.core import machines, templates
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineInfo
from kvimo.ui.dialogs import InfoDialog, show_error


def _tr(text: str) -> str:
    return QCoreApplication.translate("MainWindow", text)


class TemplatesMixin:
    """Oznaczanie szablonów."""

    def _change_template(self, conn: LibvirtConnection, info: MachineInfo, enabled: bool) -> None:
        if enabled and not self._confirm_template(info):
            return

        def work() -> MachineInfo:
            templates.set_template(conn, info.uuid, enabled)
            return machines.get_machine(conn, info.uuid)

        def done(changed: MachineInfo) -> None:
            # libvirt nie wysyła zdarzenia o zmianie metadanych, więc listę odświeżamy sami.
            self.machine_list.upsert(changed)
            self._update_right()
            self.machine_list.select(changed.uuid)

        self.run_task(work, done, lambda exc: show_error(
            self, exc, _tr("Nie udało się zmienić oznaczenia szablonu")))

    def _confirm_template(self, info: MachineInfo) -> bool:
        from kvimo.ui.clone_dialog import template_steps

        details = self._details_cache.get(info.uuid)
        dialog = InfoDialog(
            self, _tr("Zmienić „{name}” w szablon?").format(name=info.name),
            _tr("Z szablonu tworzysz nowe maszyny jednym przyciskiem, a samego szablonu nie "
                "uruchamiasz, więc się nie zmienia. W każdej chwili możesz to cofnąć.\n\n"
                "Najlepiej najpierw przygotować system, żeby nowe maszyny się nie myliły "
                "w sieci."),
            steps=template_steps(details is not None and details.is_windows),
            steps_button=_tr("Jak przygotować system"), confirm=_tr("Zmień w szablon"))
        return dialog.exec() == dialog.DialogCode.Accepted
