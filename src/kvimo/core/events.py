"""Zdarzenia libvirt: zmiany stanu maszyn i zerwanie połączenia.

CO: uruchamia pętlę zdarzeń libvirt w wątku tła i pozwala zapisać się na
zdarzenia maszyn (start, stop, wstrzymanie, dodanie, usunięcie) oraz na
zerwanie połączenia.

DLACZEGO tak:
- Plan wymaga odświeżania stanu ze zdarzeń, bez odpytywania co sekundę.
- libvirt dostarcza zdarzenia tylko wtedy, gdy program kręci jego pętlę
  zdarzeń (virEventRunDefaultImpl). Rejestracja pętli MUSI nastąpić przed
  otwarciem połączenia (opis virEventRegisterDefaultImpl), dlatego woła ją
  LibvirtConnection.open().
- Ta sama pętla obsługuje keepalive: bez niej libvirt może zamknąć połączenie.
- Moduł nie zna Qt. Funkcje zwrotne wołane są w wątku pętli; ui przekazuje
  je do wątku okna sygnałem Qt i nic w nich nie liczy.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from types import ModuleType
from typing import Any

from kvimo.core import connection
from kvimo.core.connection import LibvirtConnection

log = logging.getLogger(__name__)


class MachineEventKind(Enum):
    """Co się stało z maszyną, na tyle, ile potrzebuje lista w oknie."""

    ADDED = auto()     # nowa maszyna (zdefiniowana)
    REMOVED = auto()   # maszynę usunięto
    CHANGED = auto()   # zmiana stanu: start, stop, wstrzymanie, wznowienie, awaria


@dataclass(frozen=True)
class MachineEvent:
    uuid: str
    name: str
    kind: MachineEventKind
    crashed: bool = False   # maszyna zatrzymała się awaryjnie (np. padł proces QEMU)


@dataclass(frozen=True)
class DeviceEvent:
    """Urządzenie hosta (np. USB) podłączone (added=True) albo odłączone."""

    name: str
    added: bool


# --- pętla zdarzeń ---------------------------------------------------------

_loop_lock = threading.Lock()
_loop_started = False


def ensure_event_loop(libvirt: ModuleType) -> None:
    """Rejestruje domyślną pętlę zdarzeń libvirt i uruchamia ją w wątku tła (raz na proces).

    DLACZEGO wątek demona: virEventRunDefaultImpl() blokuje do następnego
    zdarzenia i nie da się go grzecznie przerwać. Wątek demona kończy się
    razem z programem.
    """
    global _loop_started
    with _loop_lock:
        if _loop_started:
            return
        register = getattr(libvirt, "virEventRegisterDefaultImpl", None)
        if register is None:  # udawana biblioteka w testach
            return
        register()
        thread = threading.Thread(target=_run_loop, args=(libvirt,),
                                  name="libvirt-events", daemon=True)
        thread.start()
        _loop_started = True
        log.debug("Pętla zdarzeń libvirt uruchomiona")


def _run_loop(libvirt: ModuleType) -> None:
    while True:
        try:
            libvirt.virEventRunDefaultImpl()
        except Exception:  # noqa: BLE001
            # Pętla nie może zginąć po jednym błędzie, bo zdarzenia przestałyby
            # przychodzić do końca działania programu.
            log.exception("Błąd w pętli zdarzeń libvirt")


# --- zapisy na zdarzenia ---------------------------------------------------

# Zdarzenia cyklu życia libvirt -> nasz rodzaj. Nazwy stałych, liczby z biblioteki.
_KIND_BY_NAME = {
    "VIR_DOMAIN_EVENT_DEFINED": MachineEventKind.ADDED,
    "VIR_DOMAIN_EVENT_UNDEFINED": MachineEventKind.REMOVED,
}


# Zatrzymanie awaryjne: "crashed" (awaria systemu w maszynie) i "failed" (padł
# sam proces QEMU, np. błąd SPICE przy restarcie maszyny z akceleracją 3D).
_CRASH_DETAILS = ("VIR_DOMAIN_EVENT_STOPPED_CRASHED", "VIR_DOMAIN_EVENT_STOPPED_FAILED")


def is_crash(libvirt: ModuleType, event: int, detail: int) -> bool:
    """Czy zdarzenie to awaryjne zatrzymanie maszyny."""
    if event != getattr(libvirt, "VIR_DOMAIN_EVENT_STOPPED", None):
        return False
    return any(getattr(libvirt, name, None) == detail for name in _CRASH_DETAILS)


def event_kind(libvirt: ModuleType, event: int) -> MachineEventKind:
    """Rodzaj naszego zdarzenia dla liczby virDomainEventType."""
    for name, kind in _KIND_BY_NAME.items():
        if getattr(libvirt, name, None) == event:
            return kind
    return MachineEventKind.CHANGED


class EventSubscription:
    """Zapis na zdarzenia jednego połączenia. Wywołaj close() przed zamknięciem połączenia.

    `on_machine` dostaje MachineEvent, `on_closed` dostaje tekst przyczyny
    zerwania. Obie funkcje są wołane w wątku pętli zdarzeń.
    """

    def __init__(self, conn: LibvirtConnection,
                 on_machine: Callable[[MachineEvent], None],
                 on_closed: Callable[[str], None] | None = None,
                 on_device: Callable[[DeviceEvent], None] | None = None) -> None:
        self._libvirt = connection._load_libvirt()
        self._conn = conn
        self._on_machine = on_machine
        self._on_closed = on_closed
        self._on_device = on_device
        self._lifecycle_id: int | None = conn.raw.domainEventRegisterAny(
            None, self._libvirt.VIR_DOMAIN_EVENT_ID_LIFECYCLE, self._lifecycle, None)
        self._device_id: int | None = None
        if on_device is not None:
            try:
                self._device_id = conn.raw.nodeDeviceEventRegisterAny(
                    None, self._libvirt.VIR_NODE_DEVICE_EVENT_ID_LIFECYCLE, self._device, None)
            except self._libvirt.libvirtError:
                # Np. sterownik testowy: bez zdarzeń urządzeń lista USB odświeży
                # się przy akcjach użytkownika.
                log.debug("Zdarzenia urządzeń hosta niedostępne", exc_info=True)
        self._close_registered = False
        if on_closed is not None:
            conn.raw.registerCloseCallback(self._closed, None)
            self._close_registered = True

    def _lifecycle(self, _conn: Any, dom: Any, event: int, detail: int, _opaque: Any) -> None:
        # name() i UUIDString() nie pytają usługi, dane są w obiekcie zdarzenia.
        ev = MachineEvent(dom.UUIDString(), dom.name(), event_kind(self._libvirt, event),
                          is_crash(self._libvirt, event, detail))
        log.debug("Zdarzenie %s: %s (%s/%s)", ev.name, ev.kind.name, event, detail)
        try:
            self._on_machine(ev)
        except Exception:  # noqa: BLE001
            log.exception("Błąd w obsłudze zdarzenia maszyny")

    def _device(self, _conn: Any, dev: Any, event: int, _detail: int, _opaque: Any) -> None:
        lib = self._libvirt
        if event == lib.VIR_NODE_DEVICE_EVENT_CREATED:
            added = True
        elif event == lib.VIR_NODE_DEVICE_EVENT_DELETED:
            added = False
        else:
            return
        try:
            self._on_device(DeviceEvent(dev.name(), added))
        except Exception:  # noqa: BLE001
            log.exception("Błąd w obsłudze zdarzenia urządzenia")

    def _closed(self, _conn: Any, reason: int, _opaque: Any) -> None:
        names = [n for n in dir(self._libvirt)
                 if n.startswith("VIR_CONNECT_CLOSE_REASON_")
                 and getattr(self._libvirt, n) == reason]
        text = names[0].removeprefix("VIR_CONNECT_CLOSE_REASON_") if names else str(reason)
        log.warning("Połączenie z libvirt zerwane: %s", text)
        if self._on_closed is not None:
            try:
                self._on_closed(text)
            except Exception:  # noqa: BLE001
                log.exception("Błąd w obsłudze zerwania połączenia")

    def close(self) -> None:
        """Wypisuje się ze zdarzeń. Błędy pomija: połączenie mogło już paść."""
        raw = self._conn.raw
        if raw is None:
            return
        if self._lifecycle_id is not None:
            try:
                raw.domainEventDeregisterAny(self._lifecycle_id)
            except Exception:  # noqa: BLE001
                log.debug("Wypisanie ze zdarzeń nie powiodło się", exc_info=True)
            self._lifecycle_id = None
        if self._device_id is not None:
            try:
                raw.nodeDeviceEventDeregisterAny(self._device_id)
            except Exception:  # noqa: BLE001
                log.debug("Wypisanie ze zdarzeń urządzeń nie powiodło się", exc_info=True)
            self._device_id = None
        if self._close_registered:
            try:
                raw.unregisterCloseCallback()
            except Exception:  # noqa: BLE001
                log.debug("Wypisanie z zerwania połączenia nie powiodło się", exc_info=True)
            self._close_registered = False
