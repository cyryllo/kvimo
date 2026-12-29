"""Grafika: akceleracja 3D maszyny (OpenGL przez VirGL, etap 3) i okno
"Co potrafi mój komputer" (etap 4).

Część okna głównego (MainWindow dziedziczy tę klasę). Teksty przez _tr()
z kontekstem "MainWindow", jak w pozostałych częściach okna.
"""

from __future__ import annotations

import logging

from PyQt6.QtCore import QCoreApplication

from kvimo.core import gpu, hardware, passthrough
from kvimo.core.machines import MachineDetails, MachineError, MachineProblem
from kvimo.ui.dialogs import ConfirmDialog, InfoDialog, show_error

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
        self.details.set_graphics(details, self._gpu_support)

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
        # Ten sam wybór nic nie zmienia; wyjątek: starsze ustawienie 3D zapisujemy
        # na nowo (naprawa czarnego ekranu i awarii przy restarcie).
        if want == details.accel3d and not (want and details.spice_gl):
            return
        support = self._gpu_support
        node = support.gpu.render_node if want and support is not None and support.gpu else ""
        uuid = info.uuid
        self.run_task(lambda: gpu.set_opengl(conn, uuid, want, node),
                      lambda _r: self._load_details(uuid),
                      lambda exc: show_error(self, exc, _tr("Nie udało się zmienić grafiki")))

    def _raise_video_memory(self) -> None:
        """Strona Ekran: zwiększenie pamięci obrazu karty QXL (wyższe rozdzielczości)."""
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        self.run_task(lambda: gpu.raise_video_memory(conn, uuid),
                      lambda _r: self._load_details(uuid),
                      lambda exc: show_error(self, exc, _tr("Nie udało się zmienić pamięci obrazu")))

    def _change_windows_video(self, virtio: bool) -> None:
        """Strona Ekran: karta virtio albo QXL dla Windows, po pytaniu z instrukcją."""
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        if virtio:
            dialog = InfoDialog(self, _tr("Karta ekranu virtio"), _tr(
                "Najpierw przygotuj Windows, potem zmień kartę:\n\n"
                "1. Uruchom maszynę z płytą virtio-win w napędzie.\n"
                "2. Otwórz w Windows PowerShell jako administrator i wklej polecenia z przycisku "
                "„Pokaż polecenia”. Instalują sterownik i usługę, która zmienia rozdzielczość.\n"
                "3. Wyłącz maszynę i wróć tutaj, żeby zmienić kartę.\n\n"
                "Przy pierwszym starcie z nową kartą Windows może nie pokazać obrazu. Poczekaj "
                "minutę, wyłącz maszynę i uruchom ją jeszcze raz. Do karty QXL można wrócić "
                "w tym samym miejscu."), gpu.WINDOWS_VIRTIO_VIDEO_STEPS, _tr("Pokaż polecenia"),
                confirm=_tr("Windows gotowy, zmień kartę"))
        else:
            dialog = ConfirmDialog(self, _tr("Powrót do karty QXL"), _tr(
                "Maszyna dostanie z powrotem zwykłą kartę ekranu QXL. Jeśli ma też własną kartę "
                "graficzną, Windows nie będzie dopasowywać rozdzielczości do okna."),
                _tr("Wróć do QXL"))
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        uuid = info.uuid
        self.run_task(lambda: gpu.set_windows_video(conn, uuid, virtio),
                      lambda _r: self._load_details(uuid),
                      lambda exc: show_error(self, exc, _tr("Nie udało się zmienić karty ekranu")))

    def open_hardware(self) -> None:
        """Okno "Co potrafi mój komputer". Sprawdzenie w tle; samo czyta, niczego nie zmienia."""
        from kvimo.ui.hardware_dialog import HardwareDialog

        conn = self._connection
        if conn is None:
            return
        dialog = HardwareDialog(self)
        closed = False

        def done(state: hardware.HardwareState) -> None:
            if not closed:
                dialog.set_state(state)

        def failed(exc: Exception) -> None:
            log.warning("Sprawdzenie komputera: %r", exc)
            if not closed:
                dialog.show_error(_tr("Nie udało się sprawdzić komputera. Szczegóły są w logu."))

        def load() -> None:
            dialog.show_busy()
            self.run_task(lambda: hardware.check(conn), done, failed)

        dialog.refresh_requested.connect(load)
        dialog.repair_requested.connect(lambda: self._repair_kvm(dialog, load))
        dialog.prepare_requested.connect(lambda card: self._prepare_card(dialog, card, load))
        dialog.undo_requested.connect(lambda: self._undo_card(dialog, load))
        load()
        dialog.exec()
        # Wynik może przyjść po zamknięciu okna; wtedy go pomijamy.
        closed = True
        dialog.deleteLater()

    # --- etap 4B: strona "Karta graficzna" w ustawieniach maszyny --------------------

    def _load_passthrough(self) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid
        page = self.details.passthrough_page

        def done(view: object) -> None:
            if self.details.info is not None and self.details.info.uuid == uuid:
                page.set_view(view)

        self.run_task(lambda: passthrough.view(conn, uuid), done,
                      lambda exc: show_error(self, exc, _tr("Nie udało się sprawdzić karty graficznej")))

    def _gpu_assign(self) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid

        def work() -> None:
            card = passthrough.candidate_card()
            if card is None:
                raise MachineError(MachineProblem.GPU_NOT_READY, "Brak karty do oddania")
            passthrough.assign(conn, uuid, card)

        self.run_task(work, lambda _r: self._load_passthrough(),
                      lambda exc: show_error(self, exc, _tr("Nie udało się oddać karty maszynie")))

    def _gpu_unassign(self) -> None:
        conn, info = self._connection, self.details.info
        if conn is None or info is None:
            return
        uuid = info.uuid

        def work() -> None:
            passthrough.unassign(conn, uuid, tuple(passthrough.assigned(conn, uuid)))

        self.run_task(work, lambda _r: self._load_passthrough(),
                      lambda exc: show_error(self, exc, _tr("Nie udało się zabrać karty maszynie")))

    def _uses_spice_gl(self, uuid: str) -> bool:
        """Czy maszyna ma starsze ustawienie 3D (OpenGL wprost w SPICE, Kvimo 0.4.1)."""
        details = self._details_cache.get(uuid)
        return details is not None and details.spice_gl

    def _has_accel3d(self, uuid: str) -> bool:
        """Czy maszyna ma akcelerację 3D (według ostatnio wczytanych szczegółów)."""
        details = self._details_cache.get(uuid)
        return details is not None and details.accel3d
