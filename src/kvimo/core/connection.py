"""Połączenie z libvirt.

CO: otwiera połączenie z libvirt, odczytuje wersje i zamienia błędy na
kategorie (ConnectionProblem), które okno pokazuje jako proste zdania.

DLACZEGO tak:
- Moduł nie importuje libvirt na starcie. Dzięki temu program i testy logiki
  uruchamiają się także tam, gdzie biblioteki nie ma (np. przy pracy na innym
  systemie), a użytkownik dostaje czytelny komunikat zamiast tracebacku.
- Moduł nie zna Qt. Zwraca kategorię problemu, a teksty dla użytkownika
  (i ich tłumaczenia) trzyma warstwa ui.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from enum import Enum, auto
from types import ModuleType
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_URI = "qemu:///system"


class ConnectionProblem(Enum):
    """Rodzaj problemu z połączeniem, w kategoriach zrozumiałych dla użytkownika."""

    LIBRARY_MISSING = auto()      # brak modułu Pythona libvirt
    SERVICE_UNAVAILABLE = auto()  # usługa libvirt nie działa albo brak sterownika QEMU
    PERMISSION_DENIED = auto()    # brak uprawnień (np. konto spoza grupy libvirt)
    UNKNOWN = auto()


class ConnectionFailed(Exception):
    """Nie udało się połączyć. `details` to tekst techniczny do logu i pod przyciskiem."""

    def __init__(self, problem: ConnectionProblem, details: str) -> None:
        super().__init__(details)
        self.problem = problem
        self.details = details


@dataclass(frozen=True)
class ConnectionInfo:
    """Podstawowe informacje o połączeniu, gotowe do wyświetlenia."""

    uri: str
    hypervisor: str          # np. "QEMU"; sterownik testowy zwraca "TEST"
    hypervisor_version: str  # np. "9.2.0"
    libvirt_version: str     # wersja libvirt po stronie usługi


# Kody błędów libvirt, które oznaczają brak uprawnień. Trzymamy NAZWY stałych,
# a nie liczby: liczby odczytujemy z zainstalowanej biblioteki, więc nie
# zgadujemy wartości i nie psujemy się, gdy jakiejś stałej w danej wersji brak.
_PERMISSION_CODES = frozenset({
    "VIR_ERR_AUTH_FAILED",
    "VIR_ERR_AUTH_CANCELLED",
    "VIR_ERR_AUTH_UNAVAILABLE",
    "VIR_ERR_OPERATION_DENIED",
    "VIR_ERR_ACCESS_DENIED",
})
# NO_CONNECT: libvirt nie ma sterownika dla danego URI, w praktyce brakuje
# pakietów usługi albo sterownika QEMU.
_SERVICE_CODES = frozenset({"VIR_ERR_NO_CONNECT"})

# Fragmenty komunikatów błędu systemowego (VIR_ERR_SYSTEM_ERROR). Ten kod
# obejmuje wiele przyczyn, więc rozróżniamy je po treści errno.
_PERMISSION_HINTS = ("permission denied",)
_SERVICE_HINTS = ("no such file or directory", "connection refused", "failed to connect socket")


def classify_error(code_names: set[str] | frozenset[str], message: str) -> ConnectionProblem:
    """Zamienia błąd libvirt na kategorię problemu.

    `code_names` to nazwy stałych VIR_ERR_* odpowiadające kodowi błędu
    (zwykle jedna). Funkcja nie wymaga biblioteki libvirt, więc łatwo ją testować.
    """
    text = message.lower()
    if code_names & _PERMISSION_CODES or any(h in text for h in _PERMISSION_HINTS):
        return ConnectionProblem.PERMISSION_DENIED
    if code_names & _SERVICE_CODES or any(h in text for h in _SERVICE_HINTS):
        return ConnectionProblem.SERVICE_UNAVAILABLE
    return ConnectionProblem.UNKNOWN


def format_version(number: int) -> str:
    """Wersja z libvirt jest liczbą: major * 1 000 000 + minor * 1000 + release."""
    major, rest = divmod(number, 1_000_000)
    minor, release = divmod(rest, 1000)
    return f"{major}.{minor}.{release}"


_handler_lock = threading.Lock()
_handler_installed = False


def _log_libvirt_error(_ctx: Any, err: Any) -> None:
    # Domyślnie libvirt wypisuje każdy błąd na stderr. Kierujemy je do logu,
    # a użytkownik zobaczy nasz komunikat z ConnectionFailed.
    log.debug("libvirt: %s", err[2] if isinstance(err, (tuple, list)) and len(err) > 2 else err)


def _load_libvirt() -> ModuleType:
    """Importuje libvirt albo zgłasza LIBRARY_MISSING. Testy podmieniają tę funkcję."""
    global _handler_installed
    try:
        import libvirt  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ConnectionFailed(ConnectionProblem.LIBRARY_MISSING, str(exc)) from exc
    with _handler_lock:
        if not _handler_installed:
            libvirt.registerErrorHandler(_log_libvirt_error, None)
            _handler_installed = True
    return libvirt


def _code_names(libvirt: ModuleType, code: int | None) -> set[str]:
    """Nazwy stałych VIR_ERR_* o danej wartości, odczytane z zainstalowanej biblioteki."""
    if code is None:
        return set()
    return {
        name for name in dir(libvirt)
        if name.startswith("VIR_ERR_") and getattr(libvirt, name) == code
    }


class LibvirtConnection:
    """Otwarte połączenie z libvirt.

    Pozostałe moduły core dostaną surowe połączenie przez `raw`. Warstwa ui
    korzysta tylko z `info` i `close()`, nigdy z `raw`.
    """

    def __init__(self, raw: Any, info: ConnectionInfo) -> None:
        self.raw = raw
        self.info = info

    @classmethod
    def open(cls, uri: str = DEFAULT_URI) -> LibvirtConnection:
        """Łączy się z libvirt. Blokuje, więc wołaj poza wątkiem okna.

        Zgłasza ConnectionFailed z kategorią problemu przy każdym niepowodzeniu.
        """
        libvirt = _load_libvirt()
        # Pętla zdarzeń musi być zarejestrowana PRZED otwarciem połączenia,
        # inaczej zdarzenia maszyn i keepalive nie działają (opis libvirt).
        from kvimo.core.events import ensure_event_loop
        ensure_event_loop(libvirt)
        raw = None
        try:
            raw = libvirt.open(uri)
            # Keepalive: zerwane połączenie (np. restart usługi) wykryjemy
            # po ok. 20 s zamiast przy następnej akcji użytkownika.
            # Sterownik testowy działa w procesie programu i keepalive nie obsługuje.
            if hasattr(raw, "setKeepAlive"):
                try:
                    raw.setKeepAlive(5, 3)
                except libvirt.libvirtError:
                    log.debug("Keepalive niedostępne dla %s", uri)
            info = ConnectionInfo(
                uri=raw.getURI(),
                hypervisor=raw.getType(),
                hypervisor_version=format_version(raw.getVersion()),
                libvirt_version=format_version(raw.getLibVersion()),
            )
        except libvirt.libvirtError as exc:
            if raw is not None:
                raw.close()
            names = _code_names(libvirt, exc.get_error_code())
            message = exc.get_error_message() or str(exc)
            problem = classify_error(names, message)
            log.warning("Nie udało się połączyć z %s (%s): %s", uri, problem.name, message)
            raise ConnectionFailed(problem, message) from exc
        except Exception as exc:  # noqa: BLE001
            # DLACZEGO szeroko: wątek tła nie może się wywrócić po cichu.
            # Każdy nieprzewidziany błąd ma trafić do okna jako komunikat.
            if raw is not None:
                raw.close()
            log.exception("Nieoczekiwany błąd przy łączeniu z %s", uri)
            raise ConnectionFailed(ConnectionProblem.UNKNOWN, repr(exc)) from exc

        log.info("Połączono z %s: %s %s, libvirt %s",
                 info.uri, info.hypervisor, info.hypervisor_version, info.libvirt_version)
        return cls(raw, info)

    def close(self) -> None:
        if self.raw is not None:
            try:
                self.raw.close()
            except Exception:  # noqa: BLE001
                log.debug("Błąd przy zamykaniu połączenia", exc_info=True)
            self.raw = None

    def __enter__(self) -> LibvirtConnection:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
