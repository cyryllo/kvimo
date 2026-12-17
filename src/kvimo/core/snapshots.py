"""Snapshoty maszyn: lista, utworzenie, przywrócenie, usunięcie.

CO: snapshoty wewnętrzne (zapisane w pliku dysku qcow2). Snapshot działającej
maszyny zapisuje też jej pamięć, więc po przywróceniu maszyna działa dalej
dokładnie od tego miejsca.

DLACZEGO wewnętrzne: libvirt sam nimi zarządza (bez dodatkowych plików
nakładek), a przywracanie i usuwanie działa dla nich od dawna.
Sprawdzone na libvirt 11.3 i QEMU 10.0: maszyny z UEFI wymagają pliku NVRAM
w formacie qcow2 (bez tego snapshot działającej maszyny jest odrzucany).
Kreator Kvimo zakłada maszyny UEFI właśnie tak (core/builder.py).
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from xml.sax.saxutils import escape

from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, MachineProblem, call, lookup

log = logging.getLogger(__name__)

MAX_NAME = 64


@dataclass(frozen=True)
class SnapshotInfo:
    name: str
    description: str
    created: datetime
    with_memory: bool   # zrobiony na działającej maszynie: przywraca też jej pamięć
    current: bool       # ostatnio utworzony albo przywrócony


def _parse(xml: str, current: bool) -> SnapshotInfo:
    root = ET.fromstring(xml)
    created = int(root.findtext("creationTime") or 0)
    state = root.findtext("state") or ""
    return SnapshotInfo(
        name=root.findtext("name") or "",
        description=root.findtext("description") or "",
        created=datetime.fromtimestamp(created),
        # Stan maszyny w chwili snapshotu; "running"/"paused" oznacza zapis pamięci.
        with_memory=state in ("running", "paused", "blocked"),
        current=current,
    )


def list_snapshots(conn: LibvirtConnection, uuid: str) -> list[SnapshotInfo]:
    """Snapshoty maszyny, od najnowszego."""
    dom = lookup(conn, uuid)
    snaps = call(f"Lista snapshotów {uuid}", lambda: dom.listAllSnapshots(0))
    result = []
    for snap in snaps:
        xml = call("Opis snapshotu", lambda s=snap: s.getXMLDesc(0))
        is_current = bool(call("Bieżący snapshot", lambda s=snap: s.isCurrent(0)))
        result.append(_parse(xml, is_current))
    return sorted(result, key=lambda s: s.created, reverse=True)


def default_name(now: datetime | None = None) -> str:
    """Nazwa proponowana w oknie, np. "Snapshot 2026-12-17 20.15"."""
    now = now or datetime.now()
    return now.strftime("Snapshot %Y-%m-%d %H.%M")


def clean_name(name: str) -> str:
    """Nazwa snapshotu bez ukośnika i znaków sterujących (libvirt odrzuca "/")."""
    name = re.sub(r"[\x00-\x1f/]", " ", name).strip()
    return name[:MAX_NAME].strip()


def create_snapshot(conn: LibvirtConnection, uuid: str, name: str, description: str = "") -> str:
    """Tworzy snapshot. Działająca maszyna na chwilę się zatrzymuje (zapis pamięci).

    Zwraca nazwę, pod jaką snapshot powstał.
    """
    name = clean_name(name) or default_name()
    dom = lookup(conn, uuid)
    existing = {s.getName() for s in call("Lista snapshotów", lambda: dom.listAllSnapshots(0))}
    if name in existing:
        raise MachineError(MachineProblem.ALREADY_EXISTS, f"Snapshot '{name}' już jest")
    xml = (f"<domainsnapshot><name>{escape(name)}</name>"
           f"<description>{escape(description)}</description></domainsnapshot>")
    call(f"Tworzenie snapshotu {name}", lambda: dom.snapshotCreateXML(xml, 0))
    log.info("Utworzono snapshot %s maszyny %s", name, uuid)
    return name


def _snapshot(dom: Any, name: str) -> Any:
    return call(f"Szukanie snapshotu {name}", lambda: dom.snapshotLookupByName(name, 0))


def revert(conn: LibvirtConnection, uuid: str, name: str) -> None:
    """Przywraca maszynę do snapshotu. Bieżący stan maszyny przepada (ui pyta wcześniej)."""
    dom = lookup(conn, uuid)
    snap = _snapshot(dom, name)
    call(f"Przywracanie snapshotu {name}", lambda: dom.revertToSnapshot(snap, 0))
    log.info("Przywrócono snapshot %s maszyny %s", name, uuid)


def delete_snapshot(conn: LibvirtConnection, uuid: str, name: str) -> None:
    """Usuwa snapshot. Nowsze snapshoty zostają i dalej działają."""
    dom = lookup(conn, uuid)
    snap = _snapshot(dom, name)
    call(f"Usuwanie snapshotu {name}", lambda: snap.delete(0))
    log.info("Usunięto snapshot %s maszyny %s", name, uuid)
