"""Terminal maszyny: konsola szeregowa przez libvirt.

Sesja ma interfejs start(on_data, on_closed), write(bajty), resize(kolumny,
wiersze), close(). Funkcje zwrotne są wołane w wątkach tła; warstwa ui
przenosi je do wątku okna sygnałem Qt.

DLACZEGO tak:
- Konsola szeregowa działa bez sieci w maszynie. libvirt wymaga strumienia
  nieblokującego obsługiwanego przez pętlę zdarzeń (opis virDomainOpenConsole),
  więc czytanie i pisanie dzieje się w wątku pętli zdarzeń (core/events.py).
  Okno tylko odkłada dane do wysłania i nie czeka na libvirt.
- SSH w zakładce usunięty na prośbę użytkownika (wersja 0.5.0): do maszyny łączy
  się zwykłym terminalem, a konsola szeregowa działa także bez sieci.
"""

from __future__ import annotations

import logging
import threading
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any

from kvimo.core import connection
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, MachineProblem, call, lookup

log = logging.getLogger(__name__)

SERIAL_XML = "<serial type='pty'><target port='0'/></serial>"
_CHUNK = 64 * 1024

DataFn = Callable[[bytes], None]
ClosedFn = Callable[[str], None]


def has_serial(domain_xml: str) -> bool:
    devices = ET.fromstring(domain_xml).find("devices")
    return devices is not None and (devices.find("serial") is not None
                                    or devices.find("console") is not None)


def add_serial(conn: LibvirtConnection, uuid: str) -> None:
    """Dodaje port szeregowy do konfiguracji (zadziała po ponownym uruchomieniu maszyny)."""
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    call("Dodanie konsoli szeregowej",
         lambda: dom.attachDeviceFlags(SERIAL_XML, libvirt.VIR_DOMAIN_AFFECT_CONFIG))


class SerialConsole:
    """Konsola szeregowa maszyny przez strumień libvirt."""

    def __init__(self, conn: LibvirtConnection, uuid: str) -> None:
        self._conn = conn
        self._uuid = uuid
        self._stream: Any = None
        self._pending = bytearray()
        self._lock = threading.Lock()
        self._on_data: DataFn | None = None
        self._on_closed: ClosedFn | None = None
        self._closed = False

    def start(self, on_data: DataFn, on_closed: ClosedFn) -> None:
        """Otwiera konsolę. Blokuje krótko (wołać w wątku tła)."""
        libvirt = connection._load_libvirt()
        self._on_data, self._on_closed = on_data, on_closed
        dom = lookup(self._conn, self._uuid)
        stream = call("Strumień konsoli",
                      lambda: self._conn.raw.newStream(libvirt.VIR_STREAM_NONBLOCK))
        # FORCE: konsolę mógł trzymać inny program (np. virsh console); użytkownik
        # świadomie otwiera ją tutaj.
        call("Otwieranie konsoli",
             lambda: dom.openConsole(None, stream, libvirt.VIR_DOMAIN_CONSOLE_FORCE))
        self._stream = stream
        events = (libvirt.VIR_STREAM_EVENT_READABLE | libvirt.VIR_STREAM_EVENT_ERROR
                  | libvirt.VIR_STREAM_EVENT_HANGUP)
        call("Obsługa konsoli", lambda: stream.eventAddCallback(events, self._event, None))

    def _event(self, stream: Any, events: int, _opaque: Any) -> None:  # wątek pętli zdarzeń
        libvirt = connection._load_libvirt()
        try:
            if events & libvirt.VIR_STREAM_EVENT_READABLE:
                while True:
                    data = stream.recv(_CHUNK)
                    if data == -2:      # na razie nic więcej (strumień nieblokujący)
                        break
                    if not data:        # koniec: maszyna wyłączona albo konsola zabrana
                        self._finish("eof")
                        return
                    if self._on_data is not None:
                        self._on_data(bytes(data))
            if events & libvirt.VIR_STREAM_EVENT_WRITABLE:
                self._flush()
            if events & (libvirt.VIR_STREAM_EVENT_ERROR | libvirt.VIR_STREAM_EVENT_HANGUP):
                self._finish("hangup")
        except libvirt.libvirtError as exc:
            log.debug("Konsola: %s", exc)
            self._finish(exc.get_error_message() or "error")

    def _flush(self) -> None:
        libvirt = connection._load_libvirt()
        with self._lock:
            while self._pending:
                sent = self._stream.send(bytes(self._pending))
                if sent == -2:
                    return          # spróbujemy, gdy strumień znów przyjmie dane
                del self._pending[:sent]
            # Nic do wysłania: przestajemy pytać o gotowość do zapisu.
            self._stream.eventUpdateCallback(
                libvirt.VIR_STREAM_EVENT_READABLE | libvirt.VIR_STREAM_EVENT_ERROR
                | libvirt.VIR_STREAM_EVENT_HANGUP)

    def write(self, data: bytes) -> None:
        """Odkłada dane do wysłania; wyśle je wątek pętli zdarzeń."""
        if self._stream is None or self._closed:
            return
        libvirt = connection._load_libvirt()
        with self._lock:
            self._pending += data
            try:
                self._stream.eventUpdateCallback(
                    libvirt.VIR_STREAM_EVENT_READABLE | libvirt.VIR_STREAM_EVENT_WRITABLE
                    | libvirt.VIR_STREAM_EVENT_ERROR | libvirt.VIR_STREAM_EVENT_HANGUP)
            except libvirt.libvirtError:
                log.debug("Konsola zamknięta przy zapisie", exc_info=True)

    def resize(self, cols: int, rows: int) -> None:
        # Port szeregowy nie przenosi rozmiaru okna; w maszynie: stty cols/rows.
        return

    def _finish(self, reason: str) -> None:
        if self._closed:
            return
        self._closed = True
        self._release()
        if self._on_closed is not None:
            self._on_closed(reason)

    def _release(self) -> None:
        libvirt = connection._load_libvirt()
        stream, self._stream = self._stream, None
        if stream is None:
            return
        for step in (stream.eventRemoveCallback, stream.abort):
            try:
                step()
            except libvirt.libvirtError:
                pass

    def close(self) -> None:
        self._closed = True
        self._release()


def require_running_serial(conn: LibvirtConnection, uuid: str) -> None:
    """Zgłasza czytelny błąd, gdy maszyna nie ma portu szeregowego."""
    dom = lookup(conn, uuid)
    if not has_serial(call("XML maszyny", lambda: dom.XMLDesc(0))):
        raise MachineError(MachineProblem.NOT_SUPPORTED, "Maszyna nie ma portu szeregowego")
