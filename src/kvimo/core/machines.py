"""Maszyny wirtualne: lista i podstawowe akcje (start, wstrzymanie, wyłączenie, usuwanie).

CO: cienka warstwa nad libvirt, która zwraca proste dane (MachineInfo) i zamienia
błędy libvirt na kategorie (MachineProblem). Teksty dla użytkownika trzyma ui.

DLACZEGO tak:
- Maszyny wskazujemy po UUID, nie po nazwie: nazwę da się zmienić, UUID nie.
- Przed każdą akcją sprawdzamy stan maszyny sami. Różne sterowniki libvirt
  zgłaszają "zły stan" różnymi kodami (QEMU: OPERATION_INVALID, sterownik
  testowy: INTERNAL_ERROR), a użytkownik ma dostać zawsze to samo zdanie.
  Kod błędu libvirt i tak rozpoznajemy, bo stan może się zmienić między
  sprawdzeniem a akcją.
- Wszystkie funkcje blokują (czekają na libvirt), więc ui woła je z wątku tła.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from types import ModuleType
from typing import Any, TypeVar

from kvimo.core import connection
from kvimo.core.connection import LibvirtConnection

log = logging.getLogger(__name__)

T = TypeVar("T")


class MachineState(Enum):
    """Stan maszyny tak, jak pokazuje go program (Działa / Wstrzymana / Wyłączona)."""

    RUNNING = auto()
    PAUSED = auto()
    SHUTOFF = auto()
    OTHER = auto()   # awaria, uśpienie przez system gościa, stan nieznany


class MachineProblem(Enum):
    """Rodzaj problemu z akcją na maszynie, w kategoriach zrozumiałych dla użytkownika."""

    NOT_FOUND = auto()          # maszyny już nie ma (np. usunięta w innym programie)
    WRONG_STATE = auto()        # akcja nie pasuje do stanu, np. start działającej
    PERMISSION_DENIED = auto()
    UNKNOWN = auto()


class MachineError(Exception):
    """Akcja na maszynie się nie udała. `details` to tekst techniczny do logu."""

    def __init__(self, problem: MachineProblem, details: str) -> None:
        super().__init__(details)
        self.problem = problem
        self.details = details


@dataclass(frozen=True)
class MachineInfo:
    """Dane jednej maszyny do listy i panelu szczegółów."""

    uuid: str
    name: str
    state: MachineState
    vcpus: int
    memory_mib: int   # pamięć przydzielona w konfiguracji (maksymalna)


# Stany libvirt -> nasze stany. NAZWY stałych, liczby czytamy z biblioteki
# (ta sama zasada co w connection.py).
# SHUTDOWN to "w trakcie wyłączania": maszyna nadal działa.
# BLOCKED to "czeka na zasoby": dla użytkownika też działa.
_STATE_NAMES: dict[str, MachineState] = {
    "VIR_DOMAIN_RUNNING": MachineState.RUNNING,
    "VIR_DOMAIN_BLOCKED": MachineState.RUNNING,
    "VIR_DOMAIN_SHUTDOWN": MachineState.RUNNING,
    "VIR_DOMAIN_PAUSED": MachineState.PAUSED,
    "VIR_DOMAIN_SHUTOFF": MachineState.SHUTOFF,
}

_NOT_FOUND_CODES = frozenset({"VIR_ERR_NO_DOMAIN"})
_WRONG_STATE_CODES = frozenset({"VIR_ERR_OPERATION_INVALID"})
_PERMISSION_CODES = frozenset({
    "VIR_ERR_OPERATION_DENIED",
    "VIR_ERR_ACCESS_DENIED",
    "VIR_ERR_AUTH_FAILED",
})


def state_from_code(libvirt: ModuleType, code: int) -> MachineState:
    """Zamienia liczbę stanu z libvirt (virDomainState) na MachineState."""
    for name, state in _STATE_NAMES.items():
        if getattr(libvirt, name, None) == code:
            return state
    return MachineState.OTHER


def classify_error(code_names: set[str] | frozenset[str]) -> MachineProblem:
    """Zamienia nazwy kodów VIR_ERR_* na kategorię problemu. Bez libvirt, łatwa do testów."""
    if code_names & _NOT_FOUND_CODES:
        return MachineProblem.NOT_FOUND
    if code_names & _WRONG_STATE_CODES:
        return MachineProblem.WRONG_STATE
    if code_names & _PERMISSION_CODES:
        return MachineProblem.PERMISSION_DENIED
    return MachineProblem.UNKNOWN


# --- wspólne narzędzia -----------------------------------------------------

def _libvirt() -> ModuleType:
    # Przez moduł connection, żeby testy mogły podmienić bibliotekę w jednym miejscu.
    return connection._load_libvirt()


def _call(what: str, action: Callable[[], T]) -> T:
    """Wykonuje wywołanie libvirt i zamienia jego błąd na MachineError z kategorią."""
    libvirt = _libvirt()
    try:
        return action()
    except libvirt.libvirtError as exc:
        names = connection._code_names(libvirt, exc.get_error_code())
        message = exc.get_error_message() or str(exc)
        problem = classify_error(names)
        log.warning("%s: %s (%s)", what, message, problem.name)
        raise MachineError(problem, message) from exc


def _domain(conn: LibvirtConnection, uuid: str) -> Any:
    """Obiekt maszyny z libvirt albo MachineError(NOT_FOUND)."""
    return _call(f"Szukanie maszyny {uuid}", lambda: conn.raw.lookupByUUIDString(uuid))


def _state_of(dom: Any) -> MachineState:
    code, _reason = _call(f"Stan maszyny {dom.UUIDString()}", dom.state)
    return state_from_code(_libvirt(), code)


def _require(dom: Any, allowed: set[MachineState], action: str) -> None:
    """Zgłasza WRONG_STATE, jeśli maszyna jest w stanie, w którym akcja nie ma sensu."""
    state = _state_of(dom)
    if state not in allowed:
        raise MachineError(
            MachineProblem.WRONG_STATE,
            f"{action}: maszyna '{dom.name()}' jest w stanie {state.name}",
        )


def _info(dom: Any) -> MachineInfo:
    # info() zwraca [stan, pamięć maks. KiB, pamięć bieżąca KiB, liczba vCPU, czas CPU].
    # Jedno wywołanie zamiast kilku: mniej rozmów z usługą przy długiej liście.
    state, max_kib, _cur_kib, vcpus, _cpu_time = dom.info()
    return MachineInfo(
        uuid=dom.UUIDString(),
        name=dom.name(),
        state=state_from_code(_libvirt(), state),
        vcpus=vcpus,
        memory_mib=max_kib // 1024,
    )


# --- lista -----------------------------------------------------------------

def list_machines(conn: LibvirtConnection) -> list[MachineInfo]:
    """Wszystkie maszyny (włączone i wyłączone), posortowane po nazwie."""
    domains = _call("Lista maszyn", lambda: conn.raw.listAllDomains(0))
    machines: list[MachineInfo] = []
    for dom in domains:
        try:
            machines.append(_call(f"Dane maszyny {dom.UUIDString()}", lambda d=dom: _info(d)))
        except MachineError as exc:
            # DLACZEGO pomijamy: maszyna mogła zniknąć między listą a odczytem
            # (usunięta w innym programie). Reszta listy jest nadal ważna.
            if exc.problem is not MachineProblem.NOT_FOUND:
                raise
    return sorted(machines, key=lambda m: m.name.casefold())


def get_machine(conn: LibvirtConnection, uuid: str) -> MachineInfo:
    """Aktualne dane jednej maszyny."""
    dom = _domain(conn, uuid)
    return _call(f"Dane maszyny {uuid}", lambda: _info(dom))


# --- akcje -----------------------------------------------------------------

def start(conn: LibvirtConnection, uuid: str) -> None:
    """Włącza wyłączoną maszynę."""
    dom = _domain(conn, uuid)
    _require(dom, {MachineState.SHUTOFF}, "Start")
    _call(f"Start maszyny {uuid}", dom.create)


def pause(conn: LibvirtConnection, uuid: str) -> None:
    """Wstrzymuje działającą maszynę. Pamięć zostaje zajęta, procesor stoi."""
    dom = _domain(conn, uuid)
    _require(dom, {MachineState.RUNNING}, "Wstrzymanie")
    _call(f"Wstrzymanie maszyny {uuid}", dom.suspend)


def resume(conn: LibvirtConnection, uuid: str) -> None:
    """Wznawia wstrzymaną maszynę."""
    dom = _domain(conn, uuid)
    _require(dom, {MachineState.PAUSED}, "Wznowienie")
    _call(f"Wznowienie maszyny {uuid}", dom.resume)


def shutdown(conn: LibvirtConnection, uuid: str) -> None:
    """Prosi system w maszynie o wyłączenie, jak krótkie wciśnięcie przycisku zasilania.

    Funkcja wraca od razu, maszyna wyłącza się chwilę później. System gościa
    może prośbę zignorować; wtedy zostaje force_off().
    """
    dom = _domain(conn, uuid)
    _require(dom, {MachineState.RUNNING}, "Wyłączenie")
    _call(f"Wyłączenie maszyny {uuid}", dom.shutdown)


def force_off(conn: LibvirtConnection, uuid: str) -> None:
    """Wyłącza maszynę natychmiast, jak wyciągnięcie wtyczki. Niezapisane dane w maszynie giną."""
    dom = _domain(conn, uuid)
    _require(dom, {MachineState.RUNNING, MachineState.PAUSED, MachineState.OTHER},
             "Wymuszone wyłączenie")
    _call(f"Wymuszone wyłączenie maszyny {uuid}", dom.destroy)


# Co usuwamy razem z maszyną. Wszystko to są dane, które bez maszyny są
# bezużyteczne: zapisany stan, opisy snapshotów i checkpointów, plik UEFI
# (NVRAM) i stan wirtualnego TPM. Bez flag NVRAM i snapshotów libvirt
# odmawia usunięcia maszyny z UEFI albo ze snapshotami (opis virDomainUndefineFlags).
_UNDEFINE_BASIC = ("VIR_DOMAIN_UNDEFINE_MANAGED_SAVE", "VIR_DOMAIN_UNDEFINE_SNAPSHOTS_METADATA")
# Te flagi rozumie sterownik QEMU, a sterownik testowy je odrzuca ("unsupported flags").
_UNDEFINE_QEMU = ("VIR_DOMAIN_UNDEFINE_CHECKPOINTS_METADATA", "VIR_DOMAIN_UNDEFINE_NVRAM",
                  "VIR_DOMAIN_UNDEFINE_TPM")


def undefine_flags(libvirt: ModuleType, hypervisor: str) -> int:
    """Flagi usuwania maszyny dla danego sterownika (hypervisor jak w ConnectionInfo)."""
    names = _UNDEFINE_BASIC + (_UNDEFINE_QEMU if hypervisor.upper() == "QEMU" else ())
    flags = 0
    for name in names:
        flags |= getattr(libvirt, name, 0)
    return flags


def delete(conn: LibvirtConnection, uuid: str) -> None:
    """Usuwa wyłączoną maszynę z libvirt. PLIKÓW DYSKÓW NIE RUSZA.

    DLACZEGO tylko wyłączoną: libvirt pozwala usunąć działającą (zamienia ją
    w tymczasową, która znika po wyłączeniu), ale dla użytkownika to pułapka.
    Kasowanie dysków będzie osobną funkcją, wołaną dopiero po pytaniu w oknie.
    """
    dom = _domain(conn, uuid)
    _require(dom, {MachineState.SHUTOFF}, "Usunięcie")
    flags = undefine_flags(_libvirt(), conn.info.hypervisor)
    _call(f"Usunięcie maszyny {uuid}", lambda: dom.undefineFlags(flags))
    log.info("Usunięto maszynę %s (%s), dyski zostały na miejscu", dom.name(), uuid)
