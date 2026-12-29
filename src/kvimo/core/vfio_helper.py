"""Pomocnik administratora: przygotowanie karty dla vfio-pci i cofnięcie (etap 4B).

Uruchamia go wyłącznie pkexec jako root przez /usr/libexec/kvimo/kvimo-host-helper
(reguła polkit io.github.cyryllo.kvimo.host-helper, jedno okno z hasłem).

Polecenia:
    vfio-apply --ids 10de:1f99[,...] --drivers nvidia,nouveau[,...]
    vfio-undo

CO robi vfio-apply:
1. kopia /etc/modprobe.d/kvimo-vfio.conf (jeśli jest) i /etc/initramfs-tools/modules
   do /var/lib/kvimo/kopie/<data-godzina>/ (każda zmiana ma własny katalog),
2. zapis /etc/modprobe.d/kvimo-vfio.conf (treść z hw.vfio.config_text_for),
3. linia "vfio_pci  # Kvimo" w /etc/initramfs-tools/modules, jeśli vfio_pci jeszcze nie ma,
4. update-initramfs -u.
vfio-undo: kopia, usunięcie naszego pliku i tylko naszej linii, update-initramfs -u.

DLACZEGO argumenty, a nie gotowa treść pliku: program zwykłego użytkownika nie może
podsunąć rootowi dowolnego tekstu do /etc/modprobe.d (polecenie "install" w takim pliku
system wykonuje jako root). Pomocnik bierze tylko identyfikatory i nazwy modułów,
sprawdza je i sam układa plik.

Kody wyjścia: 0 dobrze, 2 złe argumenty, 3 system bez initramfs-tools, 4 błąd zapisu
albo update-initramfs.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from kvimo.hw import vfio

BACKUP_DIR = Path("var/lib/kvimo/kopie")
UPDATE_INITRAMFS = Path("usr/sbin/update-initramfs")

EXIT_OK, EXIT_USAGE, EXIT_UNSUPPORTED, EXIT_FAILED = 0, 2, 3, 4

Runner = Callable[[list[str]], int]


def _default_runner(cmd: list[str]) -> int:
    # Wyjście update-initramfs idzie dalej na stderr, Kvimo zapisze je w logu.
    return subprocess.run(cmd, stdout=sys.stderr, check=False).returncode


def _write_atomic(path: Path, text: str) -> None:
    """Zapis przez plik tymczasowy i zamianę: przerwany zapis nie zostawia połowy pliku."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.kvimo-tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def _backup(root: Path, files: list[Path]) -> Path:
    """Kopie istniejących plików w nowym katalogu z datą i godziną (nigdy nie nadpisuje)."""
    base = root / BACKUP_DIR / time.strftime("%Y%m%d-%H%M%S")
    folder, n = base, 1
    while folder.exists():
        n += 1
        folder = base.with_name(f"{base.name}-{n}")
    folder.mkdir(parents=True, mode=0o700)
    for rel in files:
        src = root / rel
        if src.exists():
            dest = folder / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
    return folder


def _parse_list(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def _update_initramfs(root: Path, run: Runner) -> int:
    if run([str(Path("/") / UPDATE_INITRAMFS), "-u"]) != 0:
        print("update-initramfs zakończył się błędem", file=sys.stderr)
        return EXIT_FAILED
    return EXIT_OK


def apply(root: Path, ids: list[str], drivers: list[str], run: Runner) -> int:
    try:
        config = vfio.config_text_for(ids, drivers)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return EXIT_USAGE
    if not (root / UPDATE_INITRAMFS).exists():
        print("Brak initramfs-tools (update-initramfs): ten system nie jest obsługiwany",
              file=sys.stderr)
        return EXIT_UNSUPPORTED
    modules = root / vfio.INITRAMFS_MODULES
    try:
        folder = _backup(root, [vfio.CONFIG_PATH, vfio.INITRAMFS_MODULES])
        print(f"KOPIA {Path('/') / folder.relative_to(root)}")
        _write_atomic(root / vfio.CONFIG_PATH, config)
        current = modules.read_text(encoding="utf-8") if modules.exists() else ""
        new = vfio.initramfs_modules_text(current)
        if new != current:
            _write_atomic(modules, new)
    except OSError as exc:
        print(f"Błąd zapisu: {exc}", file=sys.stderr)
        return EXIT_FAILED
    return _update_initramfs(root, run)


def undo(root: Path, run: Runner) -> int:
    modules = root / vfio.INITRAMFS_MODULES
    try:
        folder = _backup(root, [vfio.CONFIG_PATH, vfio.INITRAMFS_MODULES])
        print(f"KOPIA {Path('/') / folder.relative_to(root)}")
        (root / vfio.CONFIG_PATH).unlink(missing_ok=True)
        if modules.exists():
            current = modules.read_text(encoding="utf-8")
            new = vfio.initramfs_modules_without(current)
            if new != current:
                _write_atomic(modules, new)
    except OSError as exc:
        print(f"Błąd zapisu: {exc}", file=sys.stderr)
        return EXIT_FAILED
    if not (root / UPDATE_INITRAMFS).exists():
        return EXIT_OK      # bez initramfs-tools nie było czego przebudować
    return _update_initramfs(root, run)


def main(argv: list[str], root: Path = Path("/"), run: Runner = _default_runner) -> int:
    """Wejście pomocnika. `root` i `run` podmieniają tylko testy."""
    if root == Path("/") and os.geteuid() != 0:
        print("Pomocnik działa tylko jako root (przez pkexec)", file=sys.stderr)
        return EXIT_USAGE
    if argv[:1] == ["vfio-undo"] and len(argv) == 1:
        return undo(root, run)
    if len(argv) == 5 and argv[0] == "vfio-apply" and argv[1] == "--ids" and argv[3] == "--drivers":
        return apply(root, _parse_list(argv[2]), _parse_list(argv[4]), run)
    print(__doc__.split("Polecenia:")[1].split("CO robi")[0].strip(), file=sys.stderr)
    return EXIT_USAGE
