"""Pulpit Windows przez RDP (Pulpit zdalny wbudowany w Windows).

CO: znajduje adres maszyny, sprawdza, czy odpowiada tam RDP, i uruchamia klienta
RDP z tego komputera (KRDC albo Remmina).

DLACZEGO w ogóle RDP: w oknie ekranu (virt-viewer) obraz idzie przez wirtualną
kartę, więc animacje 3D są powolne, a programy OpenGL nie widzą karty oddanej
maszynie. RDP omija wirtualną kartę (pomiary: docs/do-przetestowania.md).

DLACZEGO bez konta i hasła: pyta o nie klient RDP. Kvimo ich nie widzi, nie
zapisuje i nie podaje w poleceniu (listę poleceń widzą inni użytkownicy).
"""

from __future__ import annotations

import logging
import shutil
import socket
import subprocess
from dataclasses import dataclass

from kvimo.core import console, networks
from kvimo.core.connection import LibvirtConnection

log = logging.getLogger(__name__)

PORT = 3389
PROBE_TIMEOUT_S = 2.0

# Obsługiwane programy, w kolejności wyboru, z argumentami przed adresem.
CLIENTS: tuple[tuple[str, tuple[str, ...]], ...] = (("krdc", ()), ("remmina", ("-c",)))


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


def client_command(address: str) -> list[str]:
    """Polecenie klienta RDP, który jest na tym komputerze."""
    for name, args in CLIENTS:
        path = shutil.which(name)
        if path is not None:
            return [path, *args, f"rdp://{address}"]
    raise ClientMissing


def open_client(address: str) -> subprocess.Popen:
    """Otwiera klienta RDP. Nie czeka na jego zamknięcie."""
    cmd = client_command(address)
    log.info("Otwieram RDP: %s", " ".join(cmd))
    return console.start_detached(cmd)
