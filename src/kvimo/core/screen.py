"""Zrzut ekranu działającej maszyny (miniatura na liście i w karcie "Ekran").

CO: pobiera obraz ekranu maszyny przez libvirt (virDomainScreenshot) i zwraca
surowe bajty z typem obrazu. Zamianę na obrazek Qt robi warstwa ui.

DLACZEGO tak: zrzut przez libvirt nie wymaga otwierania konsoli ani łączenia
się z SPICE/VNC. QEMU i sterownik testowy oddają PNG, inne sterowniki mogą
oddać inny format (np. PPM), więc przekazujemy też typ MIME.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from kvimo.core import connection
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import (
    MachineError, MachineProblem, MachineState, call, domain_state, lookup,
)

log = logging.getLogger(__name__)

_CHUNK = 256 * 1024
# Górna granica na wypadek błędu po stronie usługi: zrzut 4K w PNG to kilka MB.
_MAX_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True)
class Screenshot:
    mime: str     # np. "image/png"
    data: bytes


def take_screenshot(conn: LibvirtConnection, uuid: str) -> Screenshot:
    """Zrzut pierwszego ekranu działającej (albo wstrzymanej) maszyny."""
    dom = lookup(conn, uuid)
    if domain_state(dom) not in (MachineState.RUNNING, MachineState.PAUSED):
        raise MachineError(MachineProblem.WRONG_STATE, "Zrzut ekranu: maszyna nie działa")

    libvirt = connection._load_libvirt()
    # Ciche wywołania: maszyna może się wyłączyć w trakcie pobierania obrazu
    # (miniatury są co 5 s), a to nie jest błąd wart ostrzeżenia w logu.
    stream = call("Strumień zrzutu ekranu", lambda: conn.raw.newStream(0), quiet=True)
    try:
        mime = call(f"Zrzut ekranu {uuid}", lambda: dom.screenshot(stream, 0, 0), quiet=True)
        chunks: list[bytes] = []
        size = 0
        while True:
            # Strumień blokujący: recv zwraca bajty, a pusty ciąg na końcu danych.
            chunk = call(f"Odbiór zrzutu {uuid}", lambda: stream.recv(_CHUNK), quiet=True)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > _MAX_BYTES:
                raise MachineError(MachineProblem.UNKNOWN, "Zrzut ekranu jest podejrzanie duży")
        call(f"Koniec zrzutu {uuid}", stream.finish, quiet=True)
    except BaseException:
        # Przerwany strumień trzeba zamknąć, inaczej zostaje otwarty po stronie usługi.
        try:
            stream.abort()
        except libvirt.libvirtError:
            pass
        raise
    return Screenshot(mime=mime or "", data=b"".join(chunks))
