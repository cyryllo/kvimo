"""Eksport maszyny do zwykłych plików: dyski i ustawienia w jednym katalogu.

CO: export_machine() kopiuje dyski i plik UEFI z magazynu do katalogu użytkownika
i zapisuje opis maszyny (MANIFEST). Taki katalog wczytuje importer.read_bundle().

DLACZEGO tak:
- Tylko wyłączona maszyna: dysk kopiowany w trakcie pracy byłby niespójny.
- Pliki idą strumieniem libvirt, bo katalog magazynu jest niedostępny dla użytkownika.
  Dzięki temu nie trzeba sudo, a kopia od razu należy do użytkownika.
- Opis to XML libvirt ze ścieżkami zamienionymi na same nazwy plików, więc katalog
  można przenieść w dowolne miejsce.
- Stanu TPM nie da się wyeksportować: należy do roota i libvirt go nie udostępnia.
"""

from __future__ import annotations

import logging
import os
import shutil
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from kvimo.core import clone, connection, diskimage, storage
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, MachineProblem, call

log = logging.getLogger(__name__)

MANIFEST = "kvimo-machine.xml"
_RECV = 256 * 1024
_PART = ".niepelne"


@dataclass(frozen=True)
class ExportInfo:
    needed_bytes: int
    has_tpm: bool


def _physical(vol: Any) -> int:
    """Długość pliku na dysku (tyle bajtów przyjdzie strumieniem)."""
    flag = getattr(connection._load_libvirt(), "VIR_STORAGE_VOL_GET_PHYSICAL", 1)
    try:
        return int(vol.infoFlags(flag)[2])
    except connection._load_libvirt().libvirtError:
        return int(call("Rozmiar pliku", vol.info)[2])


def _files(conn: LibvirtConnection, uuid: str) -> tuple[ET.Element, list[tuple[Any, str, Any]]]:
    """XML maszyny i lista (gdzie wpisać nazwę, nazwa pliku, wolumin)."""
    root, volumes = clone._prepare(conn, uuid)
    files = []
    for number, (source, vol) in enumerate(volumes, start=1):
        ext = os.path.splitext(vol.name())[1] or ".img"
        files.append((source, f"disk-{number}{ext}", vol))
    nvram = root.find("./os/nvram")
    if nvram is not None and nvram.text and nvram.text.strip():
        vol = clone._volume(conn, nvram.text.strip())
        if vol is not None:
            files.append((nvram, "uefi-vars" + (os.path.splitext(vol.name())[1] or ".fd"), vol))
        else:
            nvram.text = None   # plik poza magazynem: importer założy nowy
    return root, files


def export_info(conn: LibvirtConnection, uuid: str) -> ExportInfo:
    """Sprawdza (tylko odczyt), czy maszynę da się wyeksportować i ile miejsca to zajmie."""
    root, files = _files(conn, uuid)
    return ExportInfo(sum(_physical(vol) for _el, _name, vol in files),
                      root.find("./devices/tpm") is not None)


def _download(conn: LibvirtConnection, vol: Any, target: str, advance: Callable[[int], None],
              cancelled: Callable[[], bool] | None) -> None:
    libvirt = connection._load_libvirt()
    size = _physical(vol)
    stream = call("Strumień kopiowania", lambda: conn.raw.newStream(0))
    done = 0
    try:
        call("Kopiowanie dysku", lambda: vol.download(stream, 0, 0, 0))
        with open(target, "xb") as fh:
            while data := call("Kopiowanie dysku", lambda: stream.recv(_RECV)):
                if cancelled is not None and cancelled():
                    raise InterruptedError("Przerwane")
                # Same zera zostawiamy jako dziurę w pliku: nie zajmują miejsca na dysku.
                if data.count(0) == len(data):
                    fh.seek(len(data), os.SEEK_CUR)
                else:
                    fh.write(data)
                done += len(data)
                advance(len(data))
            fh.truncate(done)
        call("Koniec kopiowania", stream.finish)
    except BaseException:
        try:
            stream.abort()
        except libvirt.libvirtError:
            pass
        raise
    if done < size:
        raise OSError(f"{vol.name()}: skopiowano {done} z {size} B")


def _portable(root: ET.Element) -> None:
    """Usuwa z opisu to, co ma sens tylko na tym komputerze."""
    for disk in root.findall("./devices/disk"):
        for chain in disk.findall("backingStore"):
            disk.remove(chain)
        if disk.get("device") == "cdrom":
            for source in disk.findall("source"):
                disk.remove(source)
    os_el = root.find("os")
    if os_el is not None:
        for nvram in os_el.findall("nvram"):
            nvram.attrib.pop("template", None)


def export_machine(conn: LibvirtConnection, uuid: str, parent: str,
                   progress: Callable[[int, int], None] | None = None,
                   cancelled: Callable[[], bool] | None = None) -> str:
    """Zapisuje maszynę w nowym podkatalogu `parent` i zwraca jego ścieżkę.

    Istniejących plików nie nadpisuje. Do końca pracy katalog ma dopisek o niepełnej
    kopii; przy błędzie albo przerwaniu znika.
    """
    root, files = _files(conn, uuid)
    total = sum(_physical(vol) for _el, _name, vol in files)
    free = shutil.disk_usage(parent).free
    if total >= free:
        raise MachineError(MachineProblem.NO_SPACE, f"Potrzebne {total} B, wolne {free} B")
    base = storage.safe_file_base(root.findtext("name") or "")
    final, number = os.path.join(parent, base), 2
    while os.path.exists(final) or os.path.exists(final + _PART):
        final = os.path.join(parent, f"{base}-{number}")
        number += 1
    work = final + _PART
    os.mkdir(work, 0o700)   # na dysku maszyny mogą być prywatne dane
    done = 0

    def advance(count: int) -> None:
        nonlocal done
        done += count
        if progress is not None:
            progress(done, total)

    try:
        for element, name, vol in files:
            target = os.path.join(work, name)
            _download(conn, vol, target, advance, cancelled)
            if name.endswith(".qcow2"):
                # Snapshoty bez wpisów w libvirt byłyby po przeniesieniu tylko balastem.
                diskimage.drop_snapshots(target)
            if element.tag == "nvram":
                element.text = name
            else:
                element.set("file", name)
        _portable(root)
        ET.indent(root)
        with open(os.path.join(work, MANIFEST), "x", encoding="utf-8") as fh:
            fh.write(ET.tostring(root, encoding="unicode") + "\n")
        os.rename(work, final)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)   # katalog założony przed chwilą przez nas
        raise
    log.info("Maszyna %s wyeksportowana do %s", uuid, final)
    return final
