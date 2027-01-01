"""Otwarcie programu z Windows od początku do końca.

CO: włącza maszynę, jeśli trzeba, czeka na Windows, mówi mu, który program otworzyć,
i łączy się przez FreeRDP. Wspólne dla przycisku "Otwórz" i skrótu w menu.
Wszystko tu czeka na maszynę, więc tylko w tle.
"""

from __future__ import annotations

import logging
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

from kvimo.core import agent, krdc, machines, rdp, wallet, winapps
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineState
from kvimo.core.shortcuts import SavedApp, window_class
from kvimo.core.wallet import Login
from kvimo.core.winapps import WindowsApp, WindowsState

log = logging.getLogger(__name__)

# Zimny start Windows na dysku HDD potrafi trwać kilka minut.
WINDOWS_TIMEOUT_S = 300
RDP_TIMEOUT_S = 60
POLL_S = 2


class Step(Enum):
    STARTING = auto()    # włączanie maszyny
    WAITING = auto()     # czekanie na Windows
    CONNECTING = auto()  # wybór programu i połączenie


class NoLogin(Exception):
    """W portfelu nie ma konta Windows tej maszyny."""


class WindowsSilent(Exception):
    """Windows nie odezwał się w wyznaczonym czasie (agent QEMU milczy)."""


class NoRdp(Exception):
    """RDP nie odpowiada. W args[0] jest wynik szukania (RdpCheck)."""


class Cancelled(Exception):
    """Użytkownik zrezygnował w trakcie czekania."""


@dataclass(frozen=True)
class AppsView:
    """Co pokazać na stronie "Programy" działającej maszyny."""

    agent: bool                     # czy agent QEMU odpowiada
    state: WindowsState | None = None
    login: bool = False             # konto z portfela pasuje do przygotowanego
    apps: tuple[WindowsApp, ...] = ()

    @property
    def prepared(self) -> bool:
        return self.state is not None and bool(self.state.account) and self.login


def view(conn: LibvirtConnection, uuid: str) -> AppsView:
    if not agent.ready(conn, uuid):
        return AppsView(False)
    state = winapps.state(conn, uuid)
    login = wallet.load(uuid) if state.account and wallet.available() else None
    if login is None or login.account.lower() != state.account.lower():
        return AppsView(True, state)
    return AppsView(True, state, True, tuple(winapps.list_apps(conn, uuid, state.account)))


def _wait(ready: Callable[[], bool], timeout: float, cancelled: Callable[[], bool]) -> bool:
    end = time.monotonic() + timeout
    while not ready():
        if cancelled():
            raise Cancelled
        if time.monotonic() > end:
            return False
        time.sleep(POLL_S)
    return True


def saved_login(app: SavedApp) -> Login | None:
    """Konto z portfela. Pulpitu nie otwieramy na koncie Kvimo: jest tam tylko do programów."""
    if not app.command and not wallet.available():
        return None
    login = wallet.load(app.machine)
    if login is not None and not app.command and login.account == winapps.ACCOUNT:
        return None
    return login


def open_app(conn: LibvirtConnection, app: SavedApp, size: tuple[int, int], folder: str = "",
             progress: Callable[[Step], None] = lambda _step: None,
             cancelled: Callable[[], bool] = lambda: False,
             login: Login | None = None, client: str = "") -> subprocess.Popen | None:
    """Otwiera program i zwraca proces FreeRDP albo KRDC (działa, dopóki okno jest otwarte).

    None: okno z innym programem było już otwarte i ten pojawił się w nim. Windows wpuszcza
    jedno połączenie naraz, więc drugiego okna nie da się otworzyć.

    `login`: konto podane przez użytkownika; bez niego bierzemy konto z portfela.
    `client`: "krdc" albo pusty (FreeRDP). Gdy KRDC nie może otworzyć programu, robi to FreeRDP.
    """
    login = login or saved_login(app)
    if login is None:
        raise NoLogin
    state = machines.domain_state(machines.lookup(conn, app.machine))
    if state is MachineState.SHUTOFF:
        progress(Step.STARTING)
        machines.start(conn, app.machine)
    elif state is MachineState.PAUSED:
        machines.resume(conn, app.machine)
    progress(Step.WAITING)
    if not _wait(lambda: agent.ready(conn, app.machine), WINDOWS_TIMEOUT_S, cancelled):
        raise WindowsSilent
    # Najpierw adres, potem wybór programu: prośba o program jest ważna tylko 2 minuty.
    found = [rdp.RdpCheck()]

    def rdp_ready() -> bool:
        found[0] = rdp.check(conn, app.machine)
        return bool(found[0].address)

    if not _wait(rdp_ready, RDP_TIMEOUT_S, cancelled):
        raise NoRdp(found[0])
    progress(Step.CONNECTING)
    address = found[0].address
    if app.command:
        open_now = krdc.connected(address, Path("/proc/net/tcp").read_text())
        fingerprint, added = winapps.choose(conn, app.machine, app.command, open_now)
        if added:
            return None
    else:
        fingerprint = winapps.fingerprint(conn, app.machine)
    session = rdp.Session(address, login, fingerprint, app.name,
                          window_class(app.id), size, folder)
    if client == "krdc" and app.command:
        if rdp.krdc_ready() and krdc.supports(login.account):
            return rdp.open_krdc_session(session)
        log.warning("KRDC nie może otworzyć programu na koncie %s, używam FreeRDP", login.account)
    return rdp.open_session(session)


def prepare_kvimo_account(conn: LibvirtConnection, uuid: str, machine: str) -> None:
    """Osobne konto zakładane przez Kvimo, z losowym hasłem w portfelu."""
    login = Login(winapps.ACCOUNT, winapps.new_password())
    # Najpierw portfel: gdy nie działa, w Windows nic się nie zmieni.
    wallet.save(uuid, machine, login)
    winapps.prepare(conn, uuid, login.account, login.password)


def prepare_own_account(conn: LibvirtConnection, uuid: str, machine: str, login: Login) -> None:
    """Istniejące konto użytkownika. Hasła w Windows nie zmieniamy, tylko zapisujemy w portfelu."""
    winapps.prepare(conn, uuid, login.account, own=True)
    wallet.save(uuid, machine, login)


def undo(conn: LibvirtConnection, uuid: str) -> None:
    winapps.undo(conn, uuid)
    wallet.forget(uuid)
