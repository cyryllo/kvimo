"""Pomocnik pierwszego uruchomienia instalatora Windows.

CO: płyta Windows w trybie UEFI pokazuje na czarnym ekranie "Press any key to
boot from CD or DVD" przez ok. 4 sekundy. Bez klawisza instalator nie startuje,
a maszyna kończy w menu firmware (to zgłosił użytkownik). Okno ekranu zwykle
otwiera się za późno, żeby zdążyć.

JAK: co pół sekundy pobieramy zrzut ekranu (core.screen) i rozpoznajemy ten
komunikat: jasny tekst tylko w górnym pasku ekranu, reszta zupełnie czarna.
Wtedy naciskamy spację (core.machines.send_key) i kończymy, gdy ekran się
zmieni. DLACZEGO nie na ślepo przez stały czas: sprawdzone, że spacje wysyłane
dalej trafiają już do instalatora i klikają "Dalej" na jego pierwszych ekranach.
Ekran błędu firmware ("BdsDxe: No bootable option...") ma tekst także niżej,
więc nie zostanie pomylony z komunikatem (naciśnięcie otworzyłoby menu).
"""

from __future__ import annotations

import logging
import time
from typing import Any

from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtGui import QImage

from kvimo.core import machines, screen

log = logging.getLogger(__name__)

POLL_MS = 500
TIMEOUT_S = 90          # wolne komputery: firmware potrafi startować kilkanaście sekund
TOP_BAND = 0.07         # komunikat stoi w pierwszych ~5% wysokości ekranu
_BRIGHT = bytes(1 if v > 100 else 0 for v in range(256))


def screen_bands(image: QImage) -> tuple[int, int]:
    """(jasne piksele w górnym pasku, jasne piksele w reszcie ekranu)."""
    gray = image.convertToFormat(QImage.Format.Format_Grayscale8)
    w, h, bpl = gray.width(), gray.height(), gray.bytesPerLine()
    data = bytes(gray.constBits().asarray(bpl * h))
    top_end = int(h * TOP_BAND)

    def count(y0: int, y1: int) -> int:
        # translate + count działa w C: cały ekran 1280x800 liczy się w milisekundy.
        return sum(data[y * bpl:y * bpl + w].translate(_BRIGHT).count(1) for y in range(y0, y1))

    return count(0, top_end), count(top_end, h)


def is_cd_prompt(image: QImage) -> bool:
    """Czy na ekranie jest sam komunikat "Press any key to boot from CD or DVD"."""
    if image.isNull() or image.width() < 800:   # 640x480: firmware jeszcze się uruchamia
        return False
    top, rest = screen_bands(image)
    return top > 200 and rest < 50


class InstallerKeyHelper(QObject):
    """Naciska klawisz za użytkownika, gdy instalator Windows o to prosi.

    `finished(sukces)`: True, gdy klawisz zadziałał (ekran się zmienił).
    """

    finished = pyqtSignal(bool)

    def __init__(self, window: Any, uuid: str) -> None:
        super().__init__(window)
        self._window = window
        self._uuid = uuid
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._tick)
        self._busy = False
        self._pressed_at = 0.0
        self._deadline = 0.0

    def start(self) -> None:
        self._deadline = time.monotonic() + TIMEOUT_S
        self._timer.start()
        log.info("Pomocnik instalatora: czekam na 'Press any key' w %s", self._uuid)

    def stop(self, ok: bool) -> None:
        if self._timer.isActive():
            self._timer.stop()
            log.info("Pomocnik instalatora: %s", "klawisz zadziałał" if ok else "koniec bez klawisza")
            self.finished.emit(ok)

    def _tick(self) -> None:
        if time.monotonic() > self._deadline:
            self.stop(False)
            return
        conn = self._window.connection
        if conn is None:
            self.stop(False)
            return
        if self._busy:
            return
        self._busy = True
        uuid = self._uuid

        def done(shot: screen.Screenshot) -> None:
            self._busy = False
            prompt = is_cd_prompt(QImage.fromData(shot.data))
            now = time.monotonic()
            if prompt and now - self._pressed_at > 1.5:
                self._pressed_at = now
                self._window.run_task(lambda: machines.send_key(conn, uuid), None,
                                      lambda exc: log.warning("Klawisz: %r", exc))
            elif not prompt and self._pressed_at:
                self.stop(True)      # komunikat zniknął po naciśnięciu: instalator startuje

        def error(exc: Exception) -> None:
            self._busy = False
            log.debug("Pomocnik instalatora, zrzut: %r", exc)

        self._window.run_task(lambda: screen.take_screenshot(conn, uuid), done, error)
