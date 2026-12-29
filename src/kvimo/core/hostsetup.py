"""Pierwsze uruchomienie: grupa libvirt i usługa libvirt (etap 5).

CO:
- Czy konto jest w grupie "libvirt": w pliku /etc/group i w bieżącej sesji
  (nowa grupa działa w sesji dopiero po ponownym zalogowaniu).
- Dodanie konta do grupy i uruchomienie usługi libvirt przez pkexec (polkit),
  po pokazaniu dokładnych poleceń. Przed zmianą grupy kopia /etc/group trafia
  do ~/.config/kvimo/kopie/; polecenie cofnięcia jest w podglądzie.
- Ponowne uruchomienie Kvimo z nową grupą bez wylogowania (`sg libvirt`).

DLACZEGO sprawdzamy grupę przed połączeniem: konto spoza grupy przy łączeniu
z qemu:///system dostaje od polkit okno z hasłem administratora (libvirt pyta
o org.libvirt.unix.manage). Przy pierwszym starcie to myli, więc najpierw
wyjaśniamy sytuację i proponujemy stałe rozwiązanie.
"""

from __future__ import annotations

import grp
import logging
import os
import pwd
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

from kvimo.core import settings

log = logging.getLogger(__name__)

GROUP = "libvirt"
SERVICE = "libvirtd"
GROUP_FILE = Path("/etc/group")
# pkexec: 126 = użytkownik zamknął okno hasła. 127 to błąd albo brak zgody polkit
# (np. "Cannot run program"), więc NIE jest anulowaniem: pokazujemy go i logujemy.
PKEXEC_CANCELLED = (126,)
# Foldery programów administracyjnych dopisywane do PATH przy szukaniu.
_ADMIN_DIRS = ("/usr/local/sbin", "/usr/sbin", "/sbin", "/usr/bin", "/bin")


def admin_tool(name: str) -> str:
    """Pełna ścieżka programu uruchamianego przez pkexec.

    DLACZEGO: pkexec szuka programu w PATH użytkownika, a na Debianie zwykłe konto
    nie ma w nim /usr/sbin (tam leży usermod). Wtedy pkexec od razu kończy pracę
    kodem 127, zanim pokaże okno z hasłem. Pełna ścieżka omija ten problem.
    """
    path = os.pathsep.join([os.environ.get("PATH", ""), *_ADMIN_DIRS])
    return shutil.which(name, path=path) or name


class GroupState(Enum):
    MEMBER = auto()          # w grupie i sesja to widzi: wszystko gotowe
    NEEDS_RELOGIN = auto()   # w /etc/group, ale sesja sprzed zmiany: wystarczy restart Kvimo
    NOT_MEMBER = auto()      # trzeba dodać konto do grupy
    NO_GROUP = auto()        # grupy nie ma (libvirt nie jest zainstalowany)


class SetupError(Exception):
    """Zmiana w systemie się nie udała. `cancelled`: użytkownik nie podał hasła."""

    def __init__(self, details: str, cancelled: bool = False) -> None:
        super().__init__(details)
        self.details = details
        self.cancelled = cancelled


@dataclass(frozen=True)
class Change:
    """Zmiana w systemie: polecenie, jego cofnięcie i opis do podglądu."""

    command: tuple[str, ...]
    undo: tuple[str, ...] = ()   # puste: nie ma czego cofać

    def preview(self) -> str:
        return shlex.join(self.command)

    def undo_preview(self) -> str:
        return shlex.join(self.undo)


def current_user() -> str:
    return pwd.getpwuid(os.getuid()).pw_name


def group_state(user: str | None = None, session_gids: list[int] | None = None) -> GroupState:
    """Stan konta względem grupy libvirt (parametry tylko dla testów)."""
    user = user or current_user()
    try:
        group = grp.getgrnam(GROUP)
    except KeyError:
        return GroupState.NO_GROUP
    # DLACZEGO też getegid: `sg libvirt` (ponowne uruchomienie bez wylogowania) ustawia
    # libvirt jako grupę główną procesu, a os.getgroups() zwraca tylko dodatkowe.
    # Jądro przy dostępie do gniazda libvirt bierze pod uwagę obie.
    gids = [*os.getgroups(), os.getegid()] if session_gids is None else session_gids
    if group.gr_gid in gids:
        return GroupState.MEMBER
    try:
        primary = pwd.getpwnam(user).pw_gid == group.gr_gid
    except KeyError:
        primary = False
    if user in group.gr_mem or primary:
        return GroupState.NEEDS_RELOGIN
    return GroupState.NOT_MEMBER


def needs_group_check(uri: str) -> bool:
    """Grupa ma znaczenie tylko dla połączenia systemowego na tym komputerze."""
    return uri.startswith("qemu:///system")


def pkexec_available() -> bool:
    return shutil.which("pkexec") is not None


def add_to_group_change(user: str | None = None) -> Change:
    user = user or current_user()
    return Change(("pkexec", admin_tool("usermod"), "-aG", GROUP, user),
                  ("pkexec", admin_tool("gpasswd"), "-d", user, GROUP))


def start_service_change() -> Change:
    systemctl = admin_tool("systemctl")
    return Change(("pkexec", systemctl, "enable", "--now", f"{SERVICE}.service"),
                  ("pkexec", systemctl, "disable", "--now", f"{SERVICE}.service"))


def repair_kvm_change() -> Change:
    """Prosi system o ponowne nadanie praw do /dev/kvm według jego własnych reguł (udev).

    Nie wpisujemy grupy sami: jej nazwa zależy od dystrybucji. --settle czeka na wynik.
    """
    return Change(("pkexec", admin_tool("udevadm"), "trigger", "--action=add", "--settle", "/dev/kvm"))


def backup_folder() -> Path:
    return settings.settings_path().parent / "kopie"


def backup_group_file(source: Path = GROUP_FILE) -> Path:
    """Kopia /etc/group (plik jest do odczytu dla każdego) przed zmianą grupy."""
    folder = backup_folder()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-group"
    shutil.copy2(source, path)
    return path


def _run(change: Change) -> str:
    log.info("Zmiana w systemie: %s", change.preview())
    try:
        result = subprocess.run(change.command, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SetupError(f"{change.preview()}: {exc}") from exc
    if result.returncode in PKEXEC_CANCELLED:
        raise SetupError(f"{change.preview()}: anulowano ({result.returncode})", cancelled=True)
    if result.returncode != 0:
        raise SetupError(f"{change.preview()}: kod {result.returncode}\n{result.stderr.strip()}")
    if result.stderr.strip():
        log.info("%s: %s", change.preview(), result.stderr.strip())
    return result.stdout


def run_change(change: Change) -> str:
    """Wykonuje zmianę przez pkexec (np. pomocnika etapu 4B) i zwraca jej wyjście."""
    return _run(change)


def apply_group_change(change: Change) -> Path:
    """Kopia /etc/group, potem dodanie do grupy. Zwraca ścieżkę kopii."""
    backup = backup_group_file()
    log.info("Kopia /etc/group: %s", backup)
    _run(change)
    return backup


def apply_service_change(change: Change) -> None:
    _run(change)


def apply_kvm_repair(change: Change) -> None:
    _run(change)


def relaunch_command(argv: list[str] | None = None) -> list[str]:
    """Polecenie uruchamiające Kvimo ponownie z grupą libvirt bez wylogowania.

    DLACZEGO sg: nowa grupa działa w sesji dopiero po ponownym zalogowaniu, ale
    `sg libvirt` uruchamia program już z nią (konto jest w /etc/group, więc bez hasła).
    """
    args = list(argv if argv is not None else sys.argv)
    if not args or not args[0] or args[0].endswith(".py") or args[0] == "-c":
        args = [sys.executable, "-m", "kvimo", *args[1:]]
    elif not os.path.isabs(args[0]) and shutil.which(args[0]) is None:
        args = [sys.executable, "-m", "kvimo", *args[1:]]
    return ["sg", GROUP, "-c", shlex.join(args)]


def relaunch(argv: list[str] | None = None) -> None:
    """Uruchamia nowe Kvimo (z grupą) w osobnej sesji; obecne zamyka okno główne."""
    cmd = relaunch_command(argv)
    log.info("Ponowne uruchomienie: %s", shlex.join(cmd))
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, start_new_session=True)
