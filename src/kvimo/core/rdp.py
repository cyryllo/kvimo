"""Pulpit Windows przez RDP (Pulpit zdalny wbudowany w Windows).

CO: znajduje adres maszyny, sprawdza, czy odpowiada tam RDP, i uruchamia klienta
RDP z tego komputera (KRDC, Remmina albo FreeRDP). Otwiera też pojedyncze programy
z Windows (open_session) przez FreeRDP albo KRDC, zależnie od ustawień.

DLACZEGO w ogóle RDP: w oknie ekranu (virt-viewer) obraz idzie przez wirtualną
kartę, więc animacje 3D są powolne, a programy OpenGL nie widzą karty oddanej
maszynie. RDP omija wirtualną kartę (pomiary: docs/do-przetestowania.md).

DLACZEGO pulpit w KRDC i Remminie bez konta i hasła: same o nie pytają. FreeRDP dostaje je
od Kvimo przez wejście programu, a nie w poleceniu (listę poleceń widzą inni użytkownicy).
"""

from __future__ import annotations

import logging
import shutil
import socket
import subprocess
import sys
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

from kvimo.core import console, krdc, networks
from kvimo.core.connection import LibvirtConnection
from kvimo.core.wallet import Login

log = logging.getLogger(__name__)

PORT = 3389
PROBE_TIMEOUT_S = 2.0

# Obsługiwane programy, w kolejności wyboru, z argumentami przed adresem.
CLIENTS: tuple[tuple[str, tuple[str, ...]], ...] = (("krdc", ()), ("remmina", ("-c",)))
FREERDP = "xfreerdp3"        # pakiet freerdp3-x11


class ClientMissing(Exception):
    """Na komputerze nie ma żadnego z programów z CLIENTS."""


@dataclass(frozen=True)
class RdpCheck:
    """Wynik szukania RDP w maszynie."""

    address: str = ""               # adres, pod którym RDP odpowiada; pusty: nie odpowiada
    known: tuple[str, ...] = ()     # wszystkie znane adresy maszyny
    direct_only: bool = False       # maszyna ma tylko karty "jak zwykła karta" (macvtap)


def answers(address: str, port: int = PORT, timeout: float = PROBE_TIMEOUT_S) -> bool:
    """Czy pod tym adresem ktoś przyjmuje połączenia RDP."""
    try:
        with socket.create_connection((address, port), timeout):
            return True
    except OSError:
        return False


def check(conn: LibvirtConnection, uuid: str) -> RdpCheck:
    """Szuka adresu z działającym RDP. Czeka na sieć, więc tylko w tle."""
    nics = networks.list_nics(conn, uuid)
    known = tuple(dict.fromkeys(a for n in nics for a in n.addresses))
    # Przez macvtap komputer i jego maszyna nie widzą się nawzajem, więc RDP
    # nie odpowie nawet wtedy, gdy jest włączone.
    direct_only = bool(nics) and all(n.type == "direct" for n in nics)
    address = next((a for a in known if answers(a)), "")
    log.info("RDP maszyny %s: adresy %s, odpowiada: %s", uuid, known, address or "żaden")
    return RdpCheck(address, known, direct_only)


def installed_clients() -> list[str]:
    """Zainstalowane programy do RDP, także FreeRDP."""
    return [n for n in (*(name for name, _ in CLIENTS), FREERDP) if shutil.which(n)]


def client_command(address: str, preferred: str = "") -> list[str]:
    """Polecenie klienta RDP: wybranego, a gdy go nie ma, pierwszego zainstalowanego."""
    for name, args in sorted(CLIENTS, key=lambda c: c[0] != preferred):
        path = shutil.which(name)
        if path is not None:
            return [path, *args, f"rdp://{address}"]
    raise ClientMissing


def open_client(address: str, preferred: str = "") -> subprocess.Popen:
    """Otwiera klienta RDP. Nie czeka na jego zamknięcie."""
    cmd = client_command(address, preferred)
    log.info("Otwieram RDP: %s", " ".join(cmd))
    return console.start_detached(cmd)


# --- FreeRDP ------------------------------------------------------------------------

@dataclass(frozen=True)
class Session:
    """Połączenie przez FreeRDP: dokąd, jako kto i jak ma wyglądać okno."""

    address: str
    login: Login
    fingerprint: str = ""       # SHA-256 certyfikatu odczytany w maszynie
    title: str = ""
    window_class: str = ""
    size: tuple[int, int] = (1600, 900)
    folder: str = ""            # folder z Linuksa widoczny w Windows


def freerdp_arguments(session: Session) -> list[str]:
    """Argumenty FreeRDP, po jednym w linii wejścia (/args-from:stdin)."""
    width, height = session.size
    args = [f"/v:{session.address}", f"/u:{session.login.account}",
            f"/p:{session.login.password}",
            # Certyfikat znamy z maszyny (agent QEMU): inny oznacza, że odpowiada ktoś inny.
            f"/cert:deny,fingerprint:sha256:{session.fingerprint}" if session.fingerprint
            else "/cert:tofu",
            # Bez /network:lan: ta opcja włącza animacje okien Windows, a wtedy każde otwierane
            # okno jest przez chwilę puste i szare. KRDC też jej nie używa.
            "/gfx:AVC444", "/dynamic-resolution", "+clipboard", "/sound",
            f"/size:{width}x{height}"]
    if session.title:
        args.append(f"/t:{session.title}")
    if session.window_class:
        args.append(f"/wm-class:{session.window_class}")
    if session.folder:
        args.append(f"/drive:Linux,{session.folder}")
    # Znak nowej linii w wartości stałby się osobnym argumentem.
    return [" ".join(a.splitlines()) for a in args]


class SessionProblem(Enum):
    """Dlaczego FreeRDP zakończył się błędem."""

    LOGIN = auto()          # złe konto albo hasło
    CERTIFICATE = auto()    # odpowiada inny komputer niż maszyna
    CONNECTION = auto()     # brak połączenia
    OTHER = auto()


# Kody zakończenia xfreerdp3 (sprawdzone na 3.15 z Debiana 13).
_EXIT_CODES = {134: SessionProblem.LOGIN, 143: SessionProblem.CERTIFICATE,
               147: SessionProblem.CONNECTION}


def end_problem(code: int) -> SessionProblem | None:
    """Powód zakończenia. None: zwykły koniec (zamknięty program, okno albo wylogowanie)."""
    # Kody poniżej 128 podaje Windows (np. 12: wylogowanie) albo oznaczają zamknięte okno;
    # wartości ujemne to zakończenie sygnałem, np. przy wyłączaniu komputera.
    if code < 128:
        return None
    return _EXIT_CODES.get(code, SessionProblem.OTHER)


def open_session(session: Session) -> subprocess.Popen:
    """Uruchamia FreeRDP. Nie czeka na zamknięcie okna; wynik daje end_problem()."""
    path = shutil.which(FREERDP)
    if path is None:
        raise ClientMissing
    log.info("Otwieram FreeRDP: %s, konto %s, tytuł %r", session.address,
             session.login.account, session.title)
    proc = subprocess.Popen([path, "/args-from:stdin"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            start_new_session=True)
    assert proc.stdin is not None
    try:
        proc.stdin.write("\n".join(freerdp_arguments(session)) + "\n")
        proc.stdin.close()
    except BrokenPipeError:
        pass   # program zakończył się od razu; powód poda jego wynik
    _keep_repainted(proc.pid)
    return proc


def krdc_ready() -> bool:
    """Czy jest wszystko, czego potrzebuje program z Windows w oknie KRDC."""
    return all(shutil.which(n) for n in ("krdc", "bwrap"))


def open_krdc_session(session: Session) -> subprocess.Popen:
    """To samo co open_session(), ale w oknie KRDC (patrz krdc.py)."""
    log.info("Otwieram KRDC: %s, konto %s", session.address, session.login.account)
    proc = subprocess.Popen([sys.executable, "-I", krdc.__file__, session.address,
                             session.login.account, session.folder], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            start_new_session=True)
    assert proc.stdin is not None
    try:
        proc.stdin.write(session.login.password)
        proc.stdin.close()
    except BrokenPipeError:
        pass   # powód poda wynik programu
    return proc


def _keep_repainted(pid: int) -> None:
    """Uruchamia obok pomocnika, który usuwa czarne prostokąty w oknie (patrz repaint.py)."""
    # -I: folder core/ nie trafia na ścieżkę importu, więc nie zasłoni modułów Pythona.
    try:
        subprocess.Popen([sys.executable, "-I", str(Path(__file__).with_name("repaint.py")), str(pid)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as exc:
        log.warning("Okno FreeRDP bez odświeżania po powrocie: %s", exc)
