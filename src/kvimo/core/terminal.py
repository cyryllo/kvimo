"""Terminal maszyny: konsola szeregowa (przez libvirt) i SSH (program ssh w pseudoterminalu).

Obie sesje mają ten sam interfejs: start(on_data, on_closed), write(bajty),
resize(kolumny, wiersze), close(). Funkcje zwrotne są wołane w wątkach tła;
warstwa ui przenosi je do wątku okna sygnałem Qt.

DLACZEGO tak:
- Konsola szeregowa działa bez sieci w maszynie. libvirt wymaga strumienia
  nieblokującego obsługiwanego przez pętlę zdarzeń (opis virDomainOpenConsole),
  więc czytanie i pisanie dzieje się w wątku pętli zdarzeń (core/events.py).
  Okno tylko odkłada dane do wysłania i nie czeka na libvirt.
- SSH daje kolory, kopiowanie i polskie znaki. Uruchamiamy zwykły program ssh
  w pseudoterminalu: pyta o hasło i klucz hosta jak w każdym terminalu.
  `setsid -c` daje mu własny terminal sterujący (bez niego ssh nie zapyta
  o hasło), bez wywoływania fork z wątków programu.
"""

from __future__ import annotations

import fcntl
import logging
import os
import shutil
import struct
import subprocess
import termios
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


class SshMissing(Exception):
    """Brak programu ssh albo setsid."""


def ssh_command(user: str, host: str) -> list[str]:
    target = f"{user}@{host}" if user else host
    return ["setsid", "-c", "ssh", "-o", "ServerAliveInterval=15", target]


class SshSession:
    """Program ssh w pseudoterminalu."""

    def __init__(self, user: str, host: str) -> None:
        self.user, self.host = user, host
        self._fd: int | None = None
        self._proc: subprocess.Popen | None = None
        self._closed = False

    def start(self, on_data: DataFn, on_closed: ClosedFn, cols: int = 80, rows: int = 24) -> None:
        for program in ("ssh", "setsid"):
            if shutil.which(program) is None:
                raise SshMissing(program)
        master, slave = os.openpty()
        self._fd = master
        self.resize(cols, rows)
        env = dict(os.environ, TERM="xterm-256color")
        try:
            self._proc = subprocess.Popen(ssh_command(self.user, self.host), stdin=slave,
                                          stdout=slave, stderr=slave, env=env, close_fds=True)
        finally:
            os.close(slave)
        threading.Thread(target=self._read, args=(on_data, on_closed),
                         name="kvimo-ssh", daemon=True).start()

    def _read(self, on_data: DataFn, on_closed: ClosedFn) -> None:
        while True:
            try:
                data = os.read(self._fd, _CHUNK)
            except OSError:
                data = b""
            if not data:
                break
            on_data(data)
        code = self._proc.wait() if self._proc is not None else 0
        self._closed = True
        on_closed(f"exit {code}")

    def write(self, data: bytes) -> None:
        if self._fd is not None and not self._closed:
            try:
                os.write(self._fd, data)
            except OSError:
                log.debug("SSH: zapis po zamknięciu", exc_info=True)

    def resize(self, cols: int, rows: int) -> None:
        if self._fd is not None:
            fcntl.ioctl(self._fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def close(self) -> None:
        self._closed = True
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None


def require_running_serial(conn: LibvirtConnection, uuid: str) -> None:
    """Zgłasza czytelny błąd, gdy maszyna nie ma portu szeregowego."""
    dom = lookup(conn, uuid)
    if not has_serial(call("XML maszyny", lambda: dom.XMLDesc(0))):
        raise MachineError(MachineProblem.NOT_SUPPORTED, "Maszyna nie ma portu szeregowego")
