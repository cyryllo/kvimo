"""Pełny most na hoście ("jak zwykła karta", wariant pełny) przez NetworkManager.

CO: tworzy most kvimobr0, do którego trafia karta z internetem (np. enp5s0),
i przełącza na niego połączenie komputera. Maszyny podłączone do mostu
dostają adres z domowego routera i widzą się z tym komputerem (w wariancie
szybkim, macvtap, komputer i maszyna się nie widzą).

DLACZEGO tak (plan, etap 2):
- Przez NetworkManager (nmcli), który pyta o zgodę przez polkit: program nie
  potrzebuje roota i nie edytuje plików w /etc.
- Zanim cokolwiek zmieni, program pokazuje dokładne polecenia (plan()),
  zapisuje kopię ustawień obecnego połączenia w ~/.config/kvimo/kopie/
  i pamięta, co przywrócić. undo_commands() cofa wszystko.
- Most dostaje adres MAC karty, więc router da komputerowi ten sam adres IP.
- Jeśli włączenie mostu się nie uda, program od razu przywraca poprzednie
  połączenie, żeby komputer nie został bez sieci.
- Na Wi-Fi most zwykle nie działa (punkt dostępowy odrzuca obce adresy MAC),
  więc plan() odmawia i mówi to wprost.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from kvimo.core import settings
from kvimo.hw.hostnet import IfaceKind, uplink

log = logging.getLogger(__name__)

BRIDGE = "kvimobr0"               # nazwa karty mostu (najwyżej 15 znaków)
CON_BRIDGE = "kvimo-most"         # połączenie NetworkManagera dla mostu
CON_PORT = "kvimo-most-karta"     # połączenie karty fizycznej w moście
TIMEOUT = 60                      # s na włączenie mostu (DHCP)


class BridgeProblem(Exception):
    """`reason`: no_nmcli / no_uplink / wifi / not_managed / failed."""

    def __init__(self, reason: str, details: str = "") -> None:
        super().__init__(f"{reason}: {details}")
        self.reason = reason
        self.details = details


@dataclass(frozen=True)
class BridgePlan:
    uplink: str            # karta z internetem, np. "enp5s0"
    mac: str               # jej adres MAC (most go przejmie)
    old_uuid: str          # połączenie NetworkManagera, które dziś działa na tej karcie
    old_name: str
    commands: tuple[tuple[str, ...], ...]


def _nmcli() -> str:
    path = shutil.which("nmcli")
    if path is None:
        raise BridgeProblem("no_nmcli")
    return path


def _run(args: list[str], timeout: int = 15) -> str:
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        raise BridgeProblem("failed", (result.stderr or result.stdout).strip())
    return result.stdout


def bridge_exists() -> bool:
    """Czy most Kvimo jest skonfigurowany (połączenie kvimo-most w NetworkManagerze)."""
    try:
        out = _run([_nmcli(), "-t", "-f", "NAME", "connection", "show"])
    except (BridgeProblem, OSError, subprocess.SubprocessError):
        return False
    return CON_BRIDGE in out.splitlines()


def bridge_active() -> bool:
    return Path(f"/sys/class/net/{BRIDGE}/bridge").exists()


def _mac(iface: str) -> str:
    try:
        return Path(f"/sys/class/net/{iface}/address").read_text().strip()
    except OSError:
        return ""


def _active_connection(nmcli: str, iface: str) -> tuple[str, str]:
    """(UUID, nazwa) połączenia NetworkManagera aktywnego na karcie."""
    out = _run([nmcli, "-t", "-f", "UUID,NAME,DEVICE", "connection", "show", "--active"])
    for line in out.splitlines():
        # Pola rozdziela ":", a dwukropki w nazwie nmcli zapisuje jako "\:".
        parts = line.replace("\\:", "\0").split(":")
        if len(parts) == 3 and parts[2] == iface:
            return parts[0], parts[1].replace("\0", ":")
    raise BridgeProblem("not_managed", iface)


def build_commands(nmcli: str, iface: str, mac: str, old_uuid: str) -> tuple[tuple[str, ...], ...]:
    """Polecenia tworzące most. Osobno, żeby dało się je pokazać i przetestować."""
    # autoconnect-slaves: most przy starcie włącza też swoją kartę (NetworkManager
    # 1.52 zapisuje to jako autoconnect-ports; stara nazwa działa wszędzie).
    bridge = [nmcli, "connection", "add", "type", "bridge", "ifname", BRIDGE,
              "con-name", CON_BRIDGE, "bridge.stp", "no",
              "ipv4.method", "auto", "ipv6.method", "auto", "connection.autoconnect", "yes",
              "connection.autoconnect-slaves", "yes"]
    if mac:
        bridge += ["bridge.mac-address", mac]
    return (
        tuple(bridge),
        (nmcli, "connection", "add", "type", "bridge-slave", "ifname", iface,
         "master", BRIDGE, "con-name", CON_PORT, "connection.autoconnect", "yes"),
        # Stare połączenie zostaje (do cofnięcia), tylko przestaje startować samo.
        (nmcli, "connection", "modify", old_uuid, "connection.autoconnect", "no"),
        # Włączenie karty w moście zabiera kartę staremu połączeniu (samo
        # włączenie mostu by tego nie zrobiło) i podnosi też most.
        (nmcli, "--wait", str(TIMEOUT), "connection", "up", CON_PORT),
        (nmcli, "--wait", str(TIMEOUT), "connection", "up", CON_BRIDGE),
    )


def undo_commands(nmcli: str, old_uuid: str) -> tuple[tuple[str, ...], ...]:
    return (
        (nmcli, "connection", "modify", old_uuid, "connection.autoconnect", "yes"),
        (nmcli, "--wait", str(TIMEOUT), "connection", "up", old_uuid),
        (nmcli, "connection", "delete", CON_PORT),
        (nmcli, "connection", "delete", CON_BRIDGE),
    )


def plan() -> BridgePlan:
    """Co program zrobi, żeby utworzyć most. Niczego nie zmienia."""
    nmcli = _nmcli()
    up = uplink()
    if up is None:
        raise BridgeProblem("no_uplink")
    if up.kind is IfaceKind.WIFI:
        raise BridgeProblem("wifi", up.name)
    if up.kind is not IfaceKind.ETHERNET:
        raise BridgeProblem("not_managed", up.name)
    old_uuid, old_name = _active_connection(nmcli, up.name)
    mac = _mac(up.name)
    return BridgePlan(up.name, mac, old_uuid, old_name,
                      build_commands(nmcli, up.name, mac, old_uuid))


def _state_file() -> Path:
    return settings.settings_path().parent / "most.json"


def _backup(p: BridgePlan) -> Path:
    """Kopia ustawień obecnego połączenia (tekst z nmcli) i zapis, co przywrócić."""
    folder = settings.settings_path().parent / "kopie"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = folder / f"{stamp}-{p.uplink}.txt"
    dump = _run([_nmcli(), "connection", "show", p.old_uuid])
    path.write_text(dump, encoding="utf-8")
    _state_file().write_text(json.dumps(asdict(p), ensure_ascii=False), encoding="utf-8")
    return path


def apply(p: BridgePlan) -> Path:
    """Tworzy most według planu. Przy błędzie cofa zmiany. Zwraca ścieżkę kopii ustawień."""
    backup = _backup(p)
    done = 0
    try:
        for cmd in p.commands:
            log.info("Most: %s", " ".join(cmd))
            _run(list(cmd), timeout=TIMEOUT + 10)
            done += 1
    except (BridgeProblem, OSError, subprocess.SubprocessError) as exc:
        log.error("Tworzenie mostu nie powiodło się, cofam: %s", exc)
        _rollback(p.old_uuid)
        if isinstance(exc, BridgeProblem):
            raise
        raise BridgeProblem("failed", str(exc)) from exc
    log.info("Most %s działa (karta %s), kopia ustawień: %s", BRIDGE, p.uplink, backup)
    return backup


def _rollback(old_uuid: str) -> None:
    for cmd in undo_commands(_nmcli(), old_uuid):
        try:
            _run(list(cmd), timeout=TIMEOUT + 10)
        except (BridgeProblem, OSError, subprocess.SubprocessError) as exc:
            # Np. "delete" połączenia, które nie zdążyło powstać: idziemy dalej.
            log.warning("Cofanie mostu, krok %s: %s", " ".join(cmd), exc)


def saved_plan() -> BridgePlan | None:
    """Plan zapisany przy tworzeniu mostu (potrzebny do cofnięcia)."""
    try:
        data = json.loads(_state_file().read_text(encoding="utf-8"))
        data["commands"] = tuple(tuple(c) for c in data["commands"])
        return BridgePlan(**data)
    except (OSError, ValueError, TypeError, KeyError):
        return None


def remove() -> None:
    """Usuwa most i przywraca poprzednie połączenie komputera."""
    p = saved_plan()
    if p is None:
        raise BridgeProblem("failed", "brak zapisu poprzedniego połączenia (most.json)")
    _rollback(p.old_uuid)
    _state_file().unlink(missing_ok=True)
    log.info("Most %s usunięty, przywrócono połączenie %s", BRIDGE, p.old_name)


def preview(p: BridgePlan) -> str:
    """Polecenia do pokazania użytkownikowi (bez pełnej ścieżki do nmcli)."""
    return "\n".join(" ".join(["nmcli", *c[1:]]) for c in p.commands)
