"""Snapshoty maszyn: lista, utworzenie, przywrócenie, usunięcie.

CO: snapshoty wewnętrzne (zapisane w pliku dysku qcow2). Snapshot działającej
maszyny zapisuje też jej pamięć, więc po przywróceniu maszyna działa dalej
dokładnie od tego miejsca.

DLACZEGO wewnętrzne: libvirt sam nimi zarządza (bez dodatkowych plików
nakładek), a przywracanie i usuwanie działa dla nich od dawna.

DLACZEGO dwie nazwy: QEMU robi z nazwy snapshotu identyfikator zadania, który
może mieć tylko litery ASCII, cyfry, "-", "." i "_" i musi zaczynać się od
litery (sprawdzone: "na żywo" daje błąd "Invalid job ID"). Nazwa w libvirt
(`id`) to więc bezpieczny skrót, np. "na-zywo", a pełną nazwę z polskimi
znakami trzymamy w pierwszej linii opisu snapshotu (XML snapshotu nie ma
miejsca na własne metadane). Snapshoty z innych programów pokazujemy bez zmian.
Sprawdzone na libvirt 11.3 i QEMU 10.0: maszyny z UEFI wymagają pliku NVRAM
w formacie qcow2 (bez tego snapshot działającej maszyny jest odrzucany).
Kreator Kvimo zakłada maszyny UEFI właśnie tak (core/builder.py).
"""

from __future__ import annotations

import logging
import re
import unicodedata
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
    id: str             # nazwa w libvirt (bezpieczna dla QEMU); jej używają revert i delete
    name: str           # nazwa dla użytkownika, może mieć polskie znaki
    description: str
    created: datetime
    with_memory: bool   # zrobiony na działającej maszynie: przywraca też jej pamięć
    current: bool       # ostatnio utworzony albo przywrócony


def snapshot_id(title: str) -> str:
    """Bezpieczny identyfikator z nazwy: "Przed aktualizacją" -> "Przed-aktualizacja"."""
    text = title.replace("ł", "l").replace("Ł", "L")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-._")
    text = re.sub(r"-{2,}", "-", text)[:40].rstrip("-._")
    if not text or not text[0].isalpha():
        text = "s" + ("-" + text if text else "")
    return text


def _is_ours(snap_id: str, title: str) -> bool:
    base = snapshot_id(title)
    return snap_id == base or re.fullmatch(re.escape(base) + r"-\d+", snap_id) is not None


def _parse(xml: str, current: bool) -> SnapshotInfo:
    root = ET.fromstring(xml)
    created = int(root.findtext("creationTime") or 0)
    state = root.findtext("state") or ""
    snap_id = root.findtext("name") or ""
    raw_desc = root.findtext("description") or ""
    title, _, rest = raw_desc.partition("\n")
    if title and _is_ours(snap_id, title):
        name, description = title, rest.strip()
    else:
        name, description = snap_id, raw_desc
    return SnapshotInfo(
        id=snap_id,
        name=name,
        description=description,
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
    """Nazwa proponowana w oknie, np. "Snapshot 17.12.2026 20:15"."""
    now = now or datetime.now()
    return now.strftime("Snapshot %d.%m.%Y %H:%M")


def clean_name(name: str) -> str:
    """Nazwa dla użytkownika w jednej linii, bez znaków sterujących."""
    name = re.sub(r"[\x00-\x1f]", " ", name).strip()
    return name[:MAX_NAME].strip()


def create_snapshot(conn: LibvirtConnection, uuid: str, name: str, description: str = "") -> str:
    """Tworzy snapshot. Działająca maszyna na chwilę się zatrzymuje (zapis pamięci).

    Zwraca identyfikator snapshotu w libvirt.
    """
    title = clean_name(name) or default_name()
    current = list_snapshots(conn, uuid)
    if title.casefold() in {s.name.casefold() for s in current}:
        raise MachineError(MachineProblem.ALREADY_EXISTS, f"Snapshot '{title}' już jest")
    ids = {s.id for s in current}
    base = snapshot_id(title)
    snap_id, n = base, 2
    while snap_id in ids:
        snap_id, n = f"{base}-{n}", n + 1
    stored = title + ("\n" + description.strip() if description.strip() else "")
    xml = (f"<domainsnapshot><name>{escape(snap_id)}</name>"
           f"<description>{escape(stored)}</description></domainsnapshot>")
    dom = lookup(conn, uuid)
    call(f"Tworzenie snapshotu {title}", lambda: dom.snapshotCreateXML(xml, 0))
    log.info("Utworzono snapshot %s (%s) maszyny %s", title, snap_id, uuid)
    return snap_id


def _snapshot(dom: Any, name: str) -> Any:
    return call(f"Szukanie snapshotu {name}", lambda: dom.snapshotLookupByName(name, 0))


def revert(conn: LibvirtConnection, uuid: str, name: str) -> None:
    """Przywraca maszynę do snapshotu o identyfikatorze `name` (SnapshotInfo.id).

    Bieżący stan maszyny przepada, więc ui pyta wcześniej.
    """
    dom = lookup(conn, uuid)
    snap = _snapshot(dom, name)
    call(f"Przywracanie snapshotu {name}", lambda: dom.revertToSnapshot(snap, 0))
    log.info("Przywrócono snapshot %s maszyny %s", name, uuid)


def delete_snapshot(conn: LibvirtConnection, uuid: str, name: str) -> None:
    """Usuwa snapshot o identyfikatorze `name` (SnapshotInfo.id). Nowsze zostają i działają."""
    dom = lookup(conn, uuid)
    snap = _snapshot(dom, name)
    call(f"Usuwanie snapshotu {name}", lambda: snap.delete(0))
    log.info("Usunięto snapshot %s maszyny %s", name, uuid)
