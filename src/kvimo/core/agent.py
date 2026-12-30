"""Polecenia w działającym Windows przez agenta QEMU (qemu-guest-agent).

CO: uruchamia skrypt PowerShell w maszynie i oddaje jego wynik.

DLACZEGO dane idą przez wejście programu (input-data), a nie w treści skryptu:
nie trzeba wtedy pilnować cudzysłowów w nazwach i ścieżkach, a hasło nie trafia
do wiersza polecenia, który w Windows widzą inni i który bywa zapisywany w logach.
"""

from __future__ import annotations

import base64
import html
import json
import logging
import re
import time
from typing import Any

from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, call, lookup

log = logging.getLogger(__name__)

REPLY_TIMEOUT_S = 10      # tyle czekamy na odpowiedź agenta na jedno pytanie
POLL_S = 0.2

# Wynik w UTF-8 (domyślnie Windows używa starej strony kodowej), bez paska postępu,
# a każdy błąd przerywa skrypt i daje kod różny od zera.
_PROLOG = ("$ErrorActionPreference='Stop';$ProgressPreference='SilentlyContinue';"
           "[Console]::OutputEncoding=New-Object Text.UTF8Encoding $false;"
           "$in=[Console]::In.ReadToEnd()|ConvertFrom-Json;\n")


class AgentUnavailable(Exception):
    """Agent QEMU nie odpowiada: nie ma go w systemie albo system dopiero wstaje."""


class ScriptFailed(Exception):
    """Skrypt w Windows zakończył się błędem. Tekst błędu jest szczegółem technicznym."""


def _ask(dom: Any, command: str, arguments: dict[str, Any] | None = None) -> Any:
    import libvirt_qemu   # część pakietu python3-libvirt

    request: dict[str, Any] = {"execute": command}
    if arguments:
        request["arguments"] = arguments
    try:
        reply = call(f"Agent QEMU: {command}", lambda: libvirt_qemu.qemuAgentCommand(
            dom, json.dumps(request), REPLY_TIMEOUT_S, 0), quiet=True)
    except MachineError as exc:
        raise AgentUnavailable(str(exc)) from exc
    return json.loads(reply)["return"]


def _error_text(text: str) -> str:
    """Czytelna treść błędu: PowerShell bez okna pisze błędy jako XML (CLIXML)."""
    if not text.lstrip().startswith("#< CLIXML"):
        return text.strip()
    parts = re.findall(r'<S S="Error">(.*?)</S>', text, re.S)
    return html.unescape("".join(parts)).replace("_x000D__x000A_", "\n").strip()


def ready(conn: LibvirtConnection, uuid: str) -> bool:
    """Czy agent w maszynie odpowiada."""
    try:
        _ask(lookup(conn, uuid), "guest-ping")
    except AgentUnavailable:
        return False
    return True


def powershell(conn: LibvirtConnection, uuid: str, script: str,
               data: dict[str, Any] | None = None, timeout: float = 60) -> str:
    """Uruchamia skrypt jako konto systemowe. `data` jest w skrypcie zmienną $in.

    Czeka na koniec, więc tylko w tle. AgentUnavailable albo ScriptFailed, gdy się nie uda.
    """
    dom = lookup(conn, uuid)
    code = base64.b64encode((_PROLOG + script).encode("utf-16-le")).decode()
    # json.dumps zostawia same znaki ASCII, więc strona kodowa wejścia nie ma znaczenia.
    stdin = base64.b64encode(json.dumps(data or {}).encode()).decode()
    pid = _ask(dom, "guest-exec", {
        "path": "powershell.exe",
        "arg": ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-EncodedCommand", code],
        "input-data": stdin, "capture-output": True})["pid"]
    end = time.monotonic() + timeout
    while not (status := _ask(dom, "guest-exec-status", {"pid": pid}))["exited"]:
        if time.monotonic() > end:
            raise ScriptFailed(f"Brak wyniku po {timeout:.0f} s")
        time.sleep(POLL_S)

    def text(key: str) -> str:
        return base64.b64decode(status.get(key, "")).decode("utf-8", "replace")

    if status.get("exitcode", 1) != 0:
        raise ScriptFailed(_error_text(text("err-data")) or f"kod {status.get('exitcode')}")
    return text("out-data").lstrip("\ufeff").strip()
