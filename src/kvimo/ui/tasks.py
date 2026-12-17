"""Uruchamianie funkcji core w wątkach tła, z wynikiem w wątku okna.

CO: TaskRunner.run(fn, on_done, on_error) wykonuje `fn` w puli wątków Qt
(QThreadPool, czyli QThready zarządzane przez Qt), a potem woła on_done albo
on_error już w wątku okna, gdzie wolno dotykać widżetów.

DLACZEGO pula, a nie jeden wątek: długie zadania (np. kopiowanie pliku ISO)
nie mogą blokować krótkich (start maszyny, miniatura ekranu). Połączenie
libvirt jest bezpieczne dla wielu wątków naraz.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

log = logging.getLogger(__name__)


class _Signals(QObject):
    # Obiekt powstaje w wątku okna, więc sygnały wysłane z wątku puli Qt
    # dostarcza w kolejce do wątku okna.
    done = pyqtSignal(object)
    failed = pyqtSignal(object)


class _Task(QRunnable):
    def __init__(self, fn: Callable[[], Any], signals: _Signals) -> None:
        super().__init__()
        self._fn = fn
        self._signals = signals

    def run(self) -> None:  # wątek puli
        try:
            result = self._fn()
        except Exception as exc:  # noqa: BLE001
            # Każdy błąd wraca do okna; wątek puli nie może zginąć po cichu.
            self._signals.failed.emit(exc)
        else:
            self._signals.done.emit(result)


class TaskRunner(QObject):
    """Pula wątków dla wywołań libvirt. Jeden obiekt na okno główne."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(4)  # usługa libvirt i tak obsługuje zapytania po kolei
        self._pending: set[_Signals] = set()

    def run(self, fn: Callable[[], Any],
            on_done: Callable[[Any], None] | None = None,
            on_error: Callable[[Exception], None] | None = None) -> None:
        """Wykonuje `fn()` w tle. Funkcje zwrotne są wołane w wątku okna."""
        # Rodzic Qt (self) trzyma obiekt przy życiu. DLACZEGO nie zwykła
        # referencja w Pythonie: usunięcie jej w trakcie obsługi własnego
        # sygnału niszczy obiekt pod nogami Qt (segfault). deleteLater()
        # usuwa go dopiero po powrocie do pętli zdarzeń.
        signals = _Signals(self)
        self._pending.add(signals)

        def release() -> None:
            self._pending.discard(signals)
            signals.deleteLater()

        @pyqtSlot(object)
        def finished_ok(result: Any) -> None:
            try:
                if on_done is not None:
                    on_done(result)
            finally:
                release()

        @pyqtSlot(object)
        def finished_error(exc: Exception) -> None:
            try:
                if on_error is not None:
                    on_error(exc)
                else:
                    log.error("Zadanie w tle nie powiodło się: %r", exc)
            finally:
                release()

        signals.done.connect(finished_ok)
        signals.failed.connect(finished_error)
        self._pool.start(_Task(fn, signals))

    def busy(self) -> bool:
        return bool(self._pending)

    def wait(self, msecs: int = 10_000) -> bool:
        """Czeka na koniec zadań (przy zamykaniu okna). False, gdy czas minął."""
        return self._pool.waitForDone(msecs)
