"""Pliki dysków z innych programów: odczyt, zamiana na qcow2 i rozpoznanie UEFI/BIOS.

CO: nakładka na qemu-img (pakiet qemu-utils). Działa z prawami użytkownika, na jego plikach.
Plik źródłowy jest tylko czytany.

DLACZEGO nie przez libvirt: plik leży w katalogu domowym, którego usługa nie widzi,
a libvirt nie zna formatu VHDX.

Bezpieczeństwo: dysk mógł przyjść z internetu. Pliki qcow2 i VMDK potrafią wskazywać na
INNE pliki (dysk bazowy, osobny plik danych). Spreparowany dysk mógłby tak wciągnąć do
maszyny dowolny plik użytkownika, dlatego takie dyski odrzucamy.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import struct
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto

log = logging.getLogger(__name__)

# Rozszerzenia do okna wyboru pliku. .img i .raw to surowa kopia dysku bez nagłówka.
EXTENSIONS = ("vdi", "vmdk", "vhdx", "vhd", "qcow2", "img", "raw")
_RAW_EXTENSIONS = ("img", "raw")
_FORMATS = ("qcow2", "vdi", "vmdk", "vhdx", "vpc", "raw")
_ESP_GUID = bytes.fromhex("28732ac11ff8d211ba4b00a0c93ec93b")   # partycja startowa UEFI


class ImageProblem(Enum):
    TOOL_MISSING = auto()      # brak qemu-img
    UNREADABLE = auto()        # nie ma pliku, brak praw, uszkodzony
    UNKNOWN_FORMAT = auto()    # to nie jest plik dysku
    NEEDS_OTHER_FILE = auto()  # część danych jest w innym pliku (np. snapshot)
    ENCRYPTED = auto()
    CONVERT_FAILED = auto()


class ImageError(Exception):
    def __init__(self, problem: ImageProblem, details: str) -> None:
        super().__init__(details)
        self.problem = problem
        self.details = details


@dataclass(frozen=True)
class DiskImage:
    path: str
    format: str          # nazwa z qemu-img: qcow2, vdi, vmdk, vhdx, vpc, raw
    virtual_size: int    # rozmiar dysku widziany przez maszynę
    file_size: int       # ile zajmuje plik (razem z częściami VMDK)
    uefi: bool | None    # None: na dysku nie ma tablicy partycji
    snapshots: tuple[str, ...] = ()

    @property
    def ready(self) -> bool:
        """Czy plik można wgrać bez zamiany (czysty qcow2)."""
        return self.format == "qcow2" and not self.snapshots


def _run(args: list[str], timeout: int = 60) -> str:
    try:
        done = subprocess.run(["qemu-img", *args], capture_output=True, text=True,
                              timeout=timeout, check=False)
    except FileNotFoundError as exc:
        raise ImageError(ImageProblem.TOOL_MISSING, str(exc)) from exc
    except subprocess.TimeoutExpired as exc:
        raise ImageError(ImageProblem.UNREADABLE, str(exc)) from exc
    if done.returncode:
        raise ImageError(ImageProblem.UNREADABLE, done.stderr.strip())
    return done.stdout


def _outside_files(info: dict, path: str) -> list[str]:
    """Pliki, na które wskazuje dysk, a których nie wolno użyć."""
    found = [info[key] for key in ("backing-filename", "full-backing-filename") if info.get(key)]
    data = (info.get("format-specific") or {}).get("data") or {}
    if data.get("data-file"):
        found.append(data["data-file"])
    # VMDK bywa podzielony na części. Dozwolone są tylko leżące w tym samym katalogu.
    folder = os.path.dirname(os.path.realpath(path))
    for extent in data.get("extents") or []:
        name = extent.get("filename", "")
        if name and os.path.dirname(os.path.realpath(os.path.join(folder, name))) != folder:
            found.append(name)
    return found


def inspect(path: str) -> DiskImage:
    """Rozpoznaje plik dysku. ImageError, gdy nie da się go bezpiecznie użyć."""
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if not os.path.isfile(path):
        raise ImageError(ImageProblem.UNREADABLE, f"Nie ma pliku {path}")
    # VHD o stałym rozmiarze ma opis na końcu pliku, więc qemu-img bierze go za surowy dysk.
    forced = ["-f", "vpc"] if ext == "vhd" else []
    info = json.loads(_run(["info", "--output=json", *forced, "--", path]))
    fmt = info.get("format", "")
    if fmt not in _FORMATS or (fmt == "raw" and ext not in _RAW_EXTENSIONS):
        raise ImageError(ImageProblem.UNKNOWN_FORMAT, f"{path}: format {fmt!r}")
    if outside := _outside_files(info, path):
        raise ImageError(ImageProblem.NEEDS_OTHER_FILE, f"{path}: {', '.join(outside)}")
    if info.get("encrypted"):
        raise ImageError(ImageProblem.ENCRYPTED, path)
    return DiskImage(path=path, format=fmt, virtual_size=int(info["virtual-size"]),
                     file_size=int(info.get("actual-size") or os.path.getsize(path)),
                     uefi=_boot_type(path, fmt),
                     snapshots=tuple(s["name"] for s in info.get("snapshots") or []))


def _boot_type(path: str, fmt: str) -> bool | None:
    """Czy system na dysku startuje przez UEFI (jest partycja EFI)."""
    with tempfile.TemporaryDirectory(prefix="kvimo-") as folder:
        head = os.path.join(folder, "poczatek")
        try:
            _run(["dd", "-f", fmt, "-O", "raw", "bs=1M", "count=1", f"if={path}", f"of={head}"])
            with open(head, "rb") as fh:
                return uefi_from_head(fh.read())
        except (ImageError, OSError) as exc:
            log.warning("Nie udało się sprawdzić partycji %s: %s", path, exc)
            return None


def uefi_from_head(data: bytes) -> bool | None:
    """Szuka partycji EFI w pierwszym megabajcie dysku (sektory po 512 bajtów)."""
    if len(data) < 1024 or data[510:512] != b"\x55\xaa":
        return None
    kinds = [data[446 + 16 * i + 4] for i in range(4)]
    if data[512:520] != b"EFI PART":
        return 0xEF in kinds   # zwykła tablica MBR; EF to partycja EFI
    start, count, size = struct.unpack_from("<QII", data, 512 + 72)
    offset = start * 512
    if size < 128 or count > 1024:
        return None
    return any(data[offset + i * size:offset + i * size + 16] == _ESP_GUID for i in range(count))


def convert(image: DiskImage, target: str, progress: Callable[[int, int], None] | None = None,
            cancelled: Callable[[], bool] | None = None) -> None:
    """Zapisuje dysk jako nowy plik qcow2 `target`. Przerwany albo nieudany: usuwa go."""
    args = ["qemu-img", "convert", "-p", "-f", image.format, "-O", "qcow2", "--",
            image.path, target]
    try:
        with tempfile.TemporaryFile("w+") as errors:
            try:
                process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=errors)
            except FileNotFoundError as exc:
                raise ImageError(ImageProblem.TOOL_MISSING, str(exc)) from exc
            with process:
                line = b""
                # Postęp to "(12.34/100%)" rozdzielane znakiem \r, bez końców linii.
                while char := process.stdout.read(1):
                    if char != b"\r":
                        line += char
                        continue
                    if cancelled is not None and cancelled():
                        process.kill()
                        raise InterruptedError("Przerwane")
                    if progress is not None and (m := re.search(rb"\(([\d.]+)/100%\)", line)):
                        progress(int(float(m.group(1)) * image.virtual_size / 100),
                                 image.virtual_size)
                    line = b""
            if process.returncode:
                errors.seek(0)
                raise ImageError(ImageProblem.CONVERT_FAILED, errors.read().strip())
    except BaseException:
        if os.path.exists(target):
            os.unlink(target)
        raise


def drop_snapshots(path: str) -> None:
    """Usuwa z pliku qcow2 snapshoty. Tylko dla naszych kopii, nigdy dla oryginału."""
    info = json.loads(_run(["info", "--output=json", "-f", "qcow2", "--", path]))
    for snapshot in info.get("snapshots") or []:
        _run(["snapshot", "-d", snapshot["name"], path], timeout=600)


def work_folder(needed: int) -> str:
    """Katalog na plik pośredni, z zapasem miejsca. ImageError, gdy go brakuje."""
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    folder = os.path.join(base, "kvimo")
    os.makedirs(folder, exist_ok=True)
    free = shutil.disk_usage(folder).free
    if needed > free:
        raise OSError(28, f"Potrzebne {needed} B, wolne {free} B", folder)
    return folder
