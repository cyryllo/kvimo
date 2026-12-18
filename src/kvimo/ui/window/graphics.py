"""Grafika maszyny: akceleracja 3D (OpenGL przez VirGL), etap 3.

Część okna głównego (MainWindow dziedziczy tę klasę). Teksty przez _tr()
z kontekstem "MainWindow", jak w pozostałych częściach okna.
"""

from __future__ import annotations

import logging

from PyQt6.QtCore import QCoreApplication

from kvimo.core import gpu
from kvimo.core.machines import MachineDetails
from kvimo.ui.dialogs import show_error

log = logging.getLogger(__name__)


def _tr(text: str) -> str:
    return QCoreApplication.translate("MainWindow", text)


class GraphicsMixin:
    """Karta "Grafika" i zmiana trybu grafiki."""

    _gpu_support: gpu.HostSupport | None = None

    def _load_gpu_support(self) -> None:
        """Raz po połączeniu: karty hosta i moduł OpenGL w QEMU (zmieniają się rzadko)."""
        conn = self._connection
        if conn is None:
            return
        self._gpu_support = None

        def done(support: gpu.HostSupport) -> None:
            self._gpu_support = support
            info = self.details.info
            cached = self._details_cache.get(info.uuid) if info is not None else None
            if cached is not None:
                self._show_graphics(cached)

        self.run_task(lambda: gpu.host_support(conn), done,
                      lambda exc: log.warning("Sprawdzenie akceleracji 3D: %r", exc))

    def _show_graphics(self, details: MachineDetails) -> None:
        if self.details.info is not None and self.details.info.uuid == details.info.uuid:
            self.details.graphics_card.set_state(details, self._gpu_support)

    def _on_graphics_change(self) -> None:
        from kvimo.ui.graphics_card import GraphicsModeDialog

        conn, info = self._connection, self.details.info
        details = self._details_cache.get(info.uuid) if info is not None else None
        if conn is None or details is None:
            return
        dialog = GraphicsModeDialog(self, info.name, details.accel3d, self._gpu_support)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        want = dialog.opengl()
        if want == details.accel3d:
            return
        support = self._gpu_support
        node = support.gpu.render_node if want and support is not None and support.gpu else ""
        uuid = info.uuid
        self.run_task(lambda: gpu.set_opengl(conn, uuid, want, node),
                      lambda _r: self._load_details(uuid),
                      lambda exc: show_error(self, exc, _tr("Nie udało się zmienić grafiki")))

    def _has_accel3d(self, uuid: str) -> bool:
        """Czy maszyna ma akcelerację 3D (według ostatnio wczytanych szczegółów)."""
        details = self._details_cache.get(uuid)
        return details is not None and details.accel3d
