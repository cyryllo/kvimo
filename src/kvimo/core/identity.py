"""Własna nazwa komputera, identyfikator i klucze SSH w kopii Linuksa.

CO: request() zapisuje przy nowej maszynie, jaką nazwę ma dostać jej system. Gdy maszyna
pierwszy raz wstanie i odezwie się w niej agent, apply() uruchamia przez niego krótki
skrypt i usuwa zapis.

DLACZEGO przez agenta (qemu-guest-agent): dysku wyłączonej maszyny nie da się zmienić bez
roota, a agent działa w systemie z potrzebnymi prawami. Debian i Ubuntu pozwalają mu
uruchamiać polecenia; Fedora i RHEL domyślnie nie, wtedy zostaje instrukcja dla użytkownika.

DLACZEGO zapis w metadanych maszyny: przetrwa zamknięcie Kvimo przed pierwszym startem.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import time
import unicodedata
from enum import Enum, auto
from typing import Any
from xml.sax.saxutils import quoteattr

from kvimo.core import connection
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import KVIMO_NS, call, lookup, pending_hostname

log = logging.getLogger(__name__)

_WAIT_S = 90   # nowe klucze na wolnym komputerze powstają kilka sekund

# Nazwa przychodzi jako $1, nigdy nie jest wklejana do treści skryptu.
SCRIPT = r"""
set -e
old=$(cat /etc/hostname 2>/dev/null || true)
if command -v hostnamectl >/dev/null 2>&1; then hostnamectl set-hostname "$1"
else echo "$1" > /etc/hostname; hostname "$1"; fi
if [ -n "$old" ] && [ "$old" != localhost ] && [ -f /etc/hosts ]; then
  safe=$(printf '%s' "$old" | sed 's/[.]/\\./g')
  sed -i -E "s/([[:space:]])$safe([[:space:].]|\$)/\1$1\2/g" /etc/hosts
fi
grep -qE "[[:space:]]$1([[:space:]]|\$)" /etc/hosts || printf '127.0.1.1\t%s\n' "$1" >> /etc/hosts
if command -v ssh-keygen >/dev/null 2>&1 && ls /etc/ssh/ssh_host_*_key >/dev/null 2>&1; then
  rm -f /etc/ssh/ssh_host_*_key /etc/ssh/ssh_host_*_key.pub
  ssh-keygen -A >/dev/null
  systemctl try-restart ssh.service sshd.service >/dev/null 2>&1 || true
fi
before=$(cat /etc/machine-id 2>/dev/null || true)
if command -v systemd-machine-id-setup >/dev/null 2>&1; then
  rm -f /etc/machine-id
  [ -L /var/lib/dbus/machine-id ] || rm -f /var/lib/dbus/machine-id
  systemd-machine-id-setup >/dev/null 2>&1
  [ -e /var/lib/dbus/machine-id ] || [ ! -d /var/lib/dbus ] || ln -s /etc/machine-id /var/lib/dbus/machine-id
fi
[ "$before" = "$(cat /etc/machine-id 2>/dev/null)" ] || echo kvimo-restart
"""


class Outcome(Enum):
    DONE = auto()
    DONE_RESTART = auto()   # system pozna nowy identyfikator dopiero po restarcie


class IdentityProblem(Enum):
    NOT_ALLOWED = auto()   # agent nie może uruchamiać poleceń (Fedora, RHEL)
    FAILED = auto()        # skrypt w maszynie zgłosił błąd


class IdentityError(Exception):
    def __init__(self, problem: IdentityProblem, details: str) -> None:
        super().__init__(details)
        self.problem = problem
        self.details = details


def hostname_for(name: str) -> str:
    """Nazwa maszyny jako nazwa komputera: "Mój Serwer (2)" -> "moj-serwer-2"."""
    plain = unicodedata.normalize("NFKD", name.replace("ł", "l").replace("Ł", "L"))
    plain = plain.encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:63].strip("-") or "maszyna"


def request(conn: LibvirtConnection, uuid: str, hostname: str) -> None:
    """Zapisuje, że system tej maszyny ma dostać własną nazwę i klucze."""
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    call("Zapis nazwy komputera", lambda: dom.setMetadata(
        libvirt.VIR_DOMAIN_METADATA_ELEMENT, f"<machine hostname={quoteattr(hostname)}/>",
        "kvimo", KVIMO_NS, libvirt.VIR_DOMAIN_AFFECT_CONFIG))


def _clear(dom: Any) -> None:
    libvirt = connection._load_libvirt()
    call("Usunięcie zapisu nazwy", lambda: dom.setMetadata(
        libvirt.VIR_DOMAIN_METADATA_ELEMENT, None, "kvimo", KVIMO_NS,
        libvirt.VIR_DOMAIN_AFFECT_CONFIG))


def _agent(dom: Any, command: str, **arguments: Any) -> Any:
    import libvirt_qemu

    text = json.dumps({"execute": command, "arguments": arguments})
    return json.loads(libvirt_qemu.qemuAgentCommand(dom, text, 15, 0))["return"]


def apply(conn: LibvirtConnection, uuid: str) -> Outcome | None:
    """Nadaje systemowi nazwę i klucze. None: nic nie było do zrobienia.

    IdentityError kończy sprawę (zapis znika, resztę robi użytkownik). Błąd połączenia
    z agentem zostawia zapis, więc Kvimo spróbuje przy następnym starcie maszyny.
    """
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    hostname = pending_hostname(dom)
    if not hostname:
        return None
    # Zapis mógł zmienić inny program: do maszyny idzie tylko poprawna nazwa komputera.
    hostname = hostname_for(hostname)
    try:
        pid = _agent(dom, "guest-exec", path="/bin/sh", arg=["-c", SCRIPT, "kvimo", hostname],
                     **{"capture-output": True})["pid"]
    except libvirt.libvirtError as exc:
        text = str(exc).lower()
        if "disabled" in text or "not allowed" in text or "has not been found" in text:
            _clear(dom)
            raise IdentityError(IdentityProblem.NOT_ALLOWED, str(exc)) from exc
        raise
    end = time.monotonic() + _WAIT_S
    while not (status := _agent(dom, "guest-exec-status", pid=pid))["exited"]:
        if time.monotonic() > end:
            _clear(dom)
            raise IdentityError(IdentityProblem.FAILED, "Skrypt nie skończył pracy na czas")
        time.sleep(0.5)

    def output(key: str) -> str:
        return base64.b64decode(status.get(key, "")).decode("utf-8", "replace").strip()

    _clear(dom)
    if status.get("exitcode") != 0:
        raise IdentityError(IdentityProblem.FAILED, output("err-data") or str(status))
    log.info("Maszyna %s: nazwa komputera %s i nowe klucze SSH", uuid, hostname)
    return Outcome.DONE_RESTART if "kvimo-restart" in output("out-data") else Outcome.DONE
