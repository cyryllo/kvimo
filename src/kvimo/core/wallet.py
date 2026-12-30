"""Konto i hasło do Windows w portfelu systemu (KWallet, GNOME Keyring).

CO: zapis, odczyt i usunięcie przez program secret-tool (pakiet libsecret-tools),
który rozmawia z portfelem przez wspólny interfejs Secret Service.

DLACZEGO portfel, a nie plik: plik mógłby odczytać każdy program i każda kopia
zapasowa. Hasło idzie przez wejście programu, więc nie widać go na liście procesów.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from dataclasses import dataclass

log = logging.getLogger(__name__)

TOOL = "secret-tool"
# Portfel może zapytać użytkownika o hasło do siebie, stąd długi czas.
TIMEOUT_S = 120


class WalletUnavailable(Exception):
    """Brak programu secret-tool albo portfel nie działa lub nie został odblokowany."""


@dataclass(frozen=True)
class Login:
    account: str
    password: str

    def __repr__(self) -> str:   # hasło nie może trafić do logu
        return f"Login({self.account!r}, ***)"


def available() -> bool:
    return shutil.which(TOOL) is not None


def _run(args: list[str], text: str = "") -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run([TOOL, *args], input=text, capture_output=True, text=True,
                              timeout=TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WalletUnavailable(str(exc)) from exc


def _key(uuid: str) -> list[str]:
    return ["program", "kvimo", "machine", uuid]


def save(uuid: str, machine: str, login: Login) -> None:
    result = _run(["store", f"--label=Kvimo: {machine}", *_key(uuid)],
                  json.dumps({"account": login.account, "password": login.password}))
    if result.returncode != 0:
        raise WalletUnavailable(result.stderr.strip())
    log.info("Zapisano w portfelu konto Windows maszyny %s", uuid)


def load(uuid: str) -> Login | None:
    """Zapisane konto albo None, gdy go nie ma."""
    result = _run(["lookup", *_key(uuid)])
    if result.returncode != 0:
        # Brak wpisu daje sam kod błędu; przy kłopocie z portfelem jest też opis.
        if result.stderr.strip():
            raise WalletUnavailable(result.stderr.strip())
        return None
    try:
        data = json.loads(result.stdout)
        return Login(data["account"], data["password"])
    except (ValueError, KeyError, TypeError):
        log.warning("Nieczytelny wpis w portfelu dla maszyny %s", uuid)
        return None


def forget(uuid: str) -> None:
    _run(["clear", *_key(uuid)])
