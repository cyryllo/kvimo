"""Magazyn dysków (storage pool libvirt): dyski maszyn i pliki ISO.

CO: sprawdza i (za zgodą użytkownika) zakłada magazyn "default", tworzy dyski
qcow2, kopiuje pliki ISO do magazynu i usuwa dyski usuwanej maszyny.

DLACZEGO przez libvirt, a nie zwykłe pliki:
- Usługa libvirt działa jako root i sama zakłada pliki w /var/lib/libvirt/images,
  więc program nie potrzebuje sudo.
- Maszyny QEMU działają jako osobny użytkownik systemu (np. libvirt-qemu)
  i nie widzą katalogu domowego z prawami 700 (domyślnie w Debianie). Plik
  ISO z ~/Pobrane kopiujemy więc do magazynu strumieniem libvirt: czyta go
  nasz proces, zapisuje usługa.
"""

from __future__ import annotations

import logging
import os
import stat
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from kvimo.core import connection
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, MachineProblem, call

log = logging.getLogger(__name__)

POOL_NAME = "default"
POOL_PATH = "/var/lib/libvirt/images"
GIB = 1024 ** 3
_CHUNK = 4 * 1024 * 1024


class PoolStatus(Enum):
    READY = auto()      # jest i działa
    INACTIVE = auto()   # jest, ale wyłączony
    MISSING = auto()    # nie ma go wcale


@dataclass(frozen=True)
class PoolInfo:
    status: PoolStatus
    path: str
    free_bytes: int     # 0, gdy magazyn nie działa


def _libvirt() -> Any:
    return connection._load_libvirt()


def _lookup_pool(conn: LibvirtConnection, name: str) -> Any | None:
    try:
        return conn.raw.storagePoolLookupByName(name)
    except _libvirt().libvirtError as exc:
        if exc.get_error_code() == getattr(_libvirt(), "VIR_ERR_NO_STORAGE_POOL", None):
            return None
        raise


def pool_info(conn: LibvirtConnection, name: str = POOL_NAME) -> PoolInfo:
    """Stan magazynu i wolne miejsce. Tylko czyta, niczego nie zmienia."""
    pool = call("Szukanie magazynu dysków", lambda: _lookup_pool(conn, name))
    if pool is None:
        return PoolInfo(PoolStatus.MISSING, POOL_PATH, 0)
    xml = call("Opis magazynu dysków", lambda: pool.XMLDesc(0))
    path_el = ET.fromstring(xml).find("./target/path")
    path = path_el.text if path_el is not None and path_el.text else ""
    if not call("Stan magazynu dysków", pool.isActive):
        return PoolInfo(PoolStatus.INACTIVE, path, 0)
    # info() zwraca [stan, pojemność, zajęte, wolne] w bajtach.
    free = call("Wolne miejsce w magazynie", lambda: pool.info()[3])
    return PoolInfo(PoolStatus.READY, path, int(free))


def pool_xml(name: str = POOL_NAME, path: str = POOL_PATH) -> str:
    """Opis magazynu typu katalog, taki sam jak tworzy virt-manager."""
    return (f"<pool type='dir'><name>{escape(name)}</name>"
            f"<target><path>{escape(path)}</path></target></pool>")


def prepare_pool(conn: LibvirtConnection, name: str = POOL_NAME, path: str = POOL_PATH) -> None:
    """Zakłada (jeśli trzeba) i włącza magazyn z automatycznym startem.

    Zmienia konfigurację libvirt, więc ui woła to dopiero po zgodzie użytkownika.
    """
    pool = call("Szukanie magazynu dysków", lambda: _lookup_pool(conn, name))
    if pool is None:
        log.info("Zakładam magazyn dysków %s w %s", name, path)
        pool = call("Zakładanie magazynu dysków",
                    lambda: conn.raw.storagePoolDefineXML(pool_xml(name, path), 0))
        # build tworzy katalog, jeśli go nie ma. Istniejącego katalogu (i plików
        # w nim) nie rusza: dla magazynu typu "dir" to zwykłe mkdir.
        call("Przygotowanie katalogu magazynu", lambda: pool.build(0))
    call("Automatyczny start magazynu", lambda: pool.setAutostart(1))
    if not call("Stan magazynu dysków", pool.isActive):
        call("Włączanie magazynu dysków", lambda: pool.create(0))


def _active_pool(conn: LibvirtConnection, name: str) -> Any:
    pool = call("Szukanie magazynu dysków", lambda: _lookup_pool(conn, name))
    if pool is None or not call("Stan magazynu dysków", pool.isActive):
        raise MachineError(MachineProblem.NOT_FOUND, f"Magazyn dysków '{name}' nie działa")
    return pool


def _free_volume_name(pool: Any, base: str, ext: str) -> str:
    """Nazwa pliku, której jeszcze nie ma w magazynie: base.ext, base-2.ext, ..."""
    existing = {v.name() for v in call("Lista plików w magazynie", lambda: pool.listAllVolumes(0))}
    candidate = f"{base}{ext}"
    n = 2
    while candidate in existing:
        candidate = f"{base}-{n}{ext}"
        n += 1
    return candidate


def safe_file_base(name: str) -> str:
    """Nazwa maszyny jako bezpieczna nazwa pliku: bez ukośników i znaków sterujących."""
    cleaned = "".join(c if c.isalnum() or c in "-_." else "-" for c in name).strip(".-")
    return cleaned or "maszyna"


def create_disk(conn: LibvirtConnection, machine_name: str, size_gib: int,
                pool_name: str = POOL_NAME) -> str:
    """Tworzy pusty dysk qcow2 i zwraca jego ścieżkę.

    qcow2 rośnie w miarę zapełniania (plan: "plik dysku rośnie"), a do tego
    obsługuje snapshoty wewnątrz pliku.
    """
    pool = _active_pool(conn, pool_name)
    free = int(call("Wolne miejsce w magazynie", lambda: pool.info()[3]))
    size = size_gib * GIB
    if size > free:
        # Plik startuje mały, ale maszyna może go zapełnić; nie obiecujemy
        # więcej miejsca, niż jest. Kreator i tak nie pozwala wybrać więcej.
        raise MachineError(MachineProblem.NO_SPACE,
                           f"Dysk {size_gib} GiB, wolne {free // GIB} GiB")
    name = _free_volume_name(pool, safe_file_base(machine_name), ".qcow2")
    xml = (f"<volume><name>{escape(name)}</name>"
           f"<capacity unit='bytes'>{size}</capacity>"
           "<target><format type='qcow2'/></target></volume>")
    vol = call("Tworzenie dysku maszyny", lambda: pool.createXML(xml, 0))
    path = call("Ścieżka dysku", vol.path)
    log.info("Utworzono dysk %s (%d GiB)", path, size_gib)
    return path


def service_can_read(path: str) -> bool:
    """Czy usługa maszyn (inny użytkownik systemu) przeczyta ten plik bez kopiowania.

    Sprawdza prawa "dla innych": odczyt pliku i przejście przez każdy katalog
    nad nim. To ostrożne przybliżenie: gdy ACL daje dostęp, i tak zaproponujemy
    kopię, ale nigdy nie powiemy "da się", gdy się nie da.
    """
    p = Path(path).resolve()
    try:
        if not p.stat().st_mode & stat.S_IROTH:
            return False
        for parent in p.parents:
            if not parent.stat().st_mode & stat.S_IXOTH:
                return False
    except OSError:
        return False
    return True


def copy_iso_to_pool(conn: LibvirtConnection, source: str,
                     progress: Callable[[int, int], None] | None = None,
                     cancelled: Callable[[], bool] | None = None,
                     pool_name: str = POOL_NAME) -> str:
    """Kopiuje plik ISO do magazynu strumieniem libvirt i zwraca nową ścieżkę.

    `progress(skopiowane, razem)` jest wołane w wątku zadania; `cancelled()`
    pozwala przerwać kopiowanie (niepełny plik jest wtedy usuwany).
    Jeśli taki sam plik (nazwa i rozmiar) już jest w magazynie, nie kopiuje drugi raz.
    """
    pool = _active_pool(conn, pool_name)
    size = os.path.getsize(source)
    base = os.path.basename(source)

    # Ten sam plik skopiowany wcześniej (np. druga maszyna z tego samego ISO).
    if existing := find_same(pool, base, size):
        log.info("ISO %s jest już w magazynie", base)
        return existing

    free = int(call("Wolne miejsce w magazynie", lambda: pool.info()[3]))
    if size > free:
        raise MachineError(MachineProblem.NO_SPACE, f"ISO {size // GIB} GiB, wolne {free // GIB} GiB")
    stem, ext = os.path.splitext(base)
    name = _free_volume_name(pool, safe_file_base(stem), ext or ".iso")
    vol = _upload(conn, pool, source, name, progress, cancelled)
    path = call("Ścieżka pliku ISO", vol.path)
    log.info("Skopiowano %s do %s", source, path)
    return path


def find_same(pool: Any, name: str, size: int) -> str:
    """Ścieżka pliku o tej nazwie i rozmiarze w magazynie; pusty napis, gdy go nie ma."""
    try:
        vol = pool.storageVolLookupByName(name)
        return vol.path() if vol.info()[1] == size else ""
    except _libvirt().libvirtError:
        return ""


def _upload(conn: LibvirtConnection, pool: Any, source: str, name: str,
            progress: Callable[[int, int], None] | None,
            cancelled: Callable[[], bool] | None) -> Any:
    """Wgrywa plik `source` do magazynu jako plik raw `name`. Zwraca wolumin libvirt."""
    with open(source, "rb") as fh:
        return upload_from(conn, pool, fh, os.path.getsize(source), name, progress, cancelled)


def upload_from(conn: LibvirtConnection, pool: Any, reader: Any, size: int, name: str,
                progress: Callable[[int, int], None] | None,
                cancelled: Callable[[], bool] | None,
                fmt: str = "raw", capacity: int = 0) -> Any:
    """Tworzy w magazynie plik `name` i zapisuje w nim `size` bajtów z `reader` (ma read()).

    `fmt` i `capacity`: format i rozmiar dysku widziany przez maszynę, gdy wgrywamy gotowy
    plik dysku. Przy błędzie albo przerwaniu usuwa niepełny plik. Zwraca wolumin libvirt.
    """
    libvirt = _libvirt()
    xml = (f"<volume><name>{escape(name)}</name>"
           f"<capacity unit='bytes'>{capacity or size}</capacity>"
           f"<target><format type='{fmt}'/></target></volume>")
    vol = call("Tworzenie miejsca na plik", lambda: pool.createXML(xml, 0))
    stream = call("Strumień kopiowania", lambda: conn.raw.newStream(0))
    done = 0
    try:
        call("Kopiowanie pliku", lambda: vol.upload(stream, 0, size, 0))
        while True:
            if cancelled is not None and cancelled():
                raise InterruptedError("Kopiowanie przerwane")
            data = reader.read(_CHUNK)
            if not data:
                break
            view = memoryview(data)
            while view:
                sent = call("Kopiowanie pliku", lambda: stream.send(view.tobytes()))
                view = view[sent:]
            done += len(data)
            if progress is not None:
                progress(done, size)
        call("Koniec kopiowania", stream.finish)
    except BaseException:
        try:
            stream.abort()
        except libvirt.libvirtError:
            pass
        try:
            vol.delete(0)   # niepełna kopia nikomu się nie przyda
        except libvirt.libvirtError:
            log.warning("Nie udało się usunąć niepełnej kopii %s", name)
        raise
    return vol


def create_nvram(conn: LibvirtConnection, machine_name: str, template: str,
                 pool_name: str = POOL_NAME) -> str:
    """Plik zmiennych UEFI (NVRAM) maszyny w formacie qcow2, zrobiony ze wzorca OVMF.

    DLACZEGO qcow2 i dlaczego tak: snapshot działającej maszyny z UEFI wymaga
    NVRAM w qcow2 (libvirt 10.9+), a libvirt 11.3 nie konwertuje wzorca sam
    ("conversion of the nvram template ... is not supported"). Wgrywamy więc
    wzorzec raw do magazynu i każemy libvirt sklonować go do qcow2
    (virStorageVolCreateXMLFrom). Wszystko po stronie usługi, bez sudo.
    """
    pool = _active_pool(conn, pool_name)
    base = safe_file_base(machine_name)
    raw_vol = _upload(conn, pool, template, _free_volume_name(pool, f"{base}_VARS-wzorzec", ".fd"),
                      None, None)
    try:
        name = _free_volume_name(pool, f"{base}_VARS", ".qcow2")
        size = os.path.getsize(template)
        xml = (f"<volume><name>{escape(name)}</name><capacity unit='bytes'>{size}</capacity>"
               "<target><format type='qcow2'/></target></volume>")
        vol = call("Tworzenie pliku UEFI", lambda: pool.createXMLFrom(xml, raw_vol, 0))
    finally:
        try:
            raw_vol.delete(0)
        except _libvirt().libvirtError:
            log.warning("Nie udało się usunąć tymczasowego wzorca NVRAM")
    path = call("Ścieżka pliku UEFI", vol.path)
    log.info("Utworzono NVRAM %s", path)
    return path


def is_managed(conn: LibvirtConnection, path: str) -> bool:
    """Czy plik leży w magazynie libvirt (wtedy maszyny mają do niego dostęp)."""
    try:
        conn.raw.storageVolLookupByPath(path)
        return True
    except _libvirt().libvirtError:
        return False


class DiskNotManaged(Exception):
    """Plik dysku nie należy do żadnego magazynu libvirt, więc program go nie usunie."""


def delete_disk(conn: LibvirtConnection, path: str) -> None:
    """Usuwa plik dysku przez libvirt. Woła to ui tylko po wyraźnym potwierdzeniu."""
    libvirt = _libvirt()
    try:
        vol = conn.raw.storageVolLookupByPath(path)
    except libvirt.libvirtError as exc:
        if exc.get_error_code() == getattr(libvirt, "VIR_ERR_NO_STORAGE_VOL", None):
            raise DiskNotManaged(path) from exc
        raise MachineError(MachineProblem.UNKNOWN, exc.get_error_message() or str(exc)) from exc
    call(f"Usuwanie dysku {path}", lambda: vol.delete(0))
    log.info("Usunięto dysk %s", path)
