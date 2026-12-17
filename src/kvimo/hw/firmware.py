"""Firmware UEFI (OVMF) zainstalowany na hoście.

CO: odczytuje opisy firmware w standardzie QEMU (pliki JSON w
/usr/share/qemu/firmware i /etc/qemu/firmware) i wybiera UEFI dla maszyny
x86_64 typu q35: z Secure Boot i kluczami Microsoft (Windows) albo bez
Secure Boot (Linux).

DLACZEGO sami, a nie automatyczny wybór libvirt (<os firmware='efi'>):
sprawdzone na libvirt 11.3, że automatyczny wybór zawsze daje plik NVRAM
w formacie raw, a snapshot działającej maszyny z UEFI wymaga NVRAM w qcow2.
Potrzebujemy więc ścieżki do szablonu NVRAM, żeby przygotować plik qcow2.
Opisy JSON to wspólny standard dystrybucji, więc ścieżki nie są wpisane na sztywno.
"""

from __future__ import annotations

import fnmatch
import json
import logging
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

# Kolejność jak w specyfikacji QEMU: /etc nadpisuje /usr/share (ten sam plik),
# a pliki czytamy w kolejności nazw (niższy numer = wyższy priorytet).
SEARCH_DIRS = (Path("/usr/share/qemu/firmware"), Path("/etc/qemu/firmware"))


@dataclass(frozen=True)
class UefiFirmware:
    code: str            # plik kodu (tylko do odczytu), np. OVMF_CODE_4M.ms.fd
    vars_template: str   # wzorzec zmiennych UEFI (NVRAM), np. OVMF_VARS_4M.ms.fd
    secure_boot: bool
    requires_smm: bool   # Secure Boot w OVMF wymaga trybu SMM w maszynie
    description: str


def _descriptors(dirs: tuple[Path, ...]) -> list[tuple[str, dict]]:
    found: dict[str, Path] = {}
    for d in dirs:
        if d.is_dir():
            for f in d.glob("*.json"):
                found[f.name] = f   # późniejszy katalog (/etc) wygrywa
    result = []
    for name in sorted(found):
        try:
            result.append((name, json.loads(found[name].read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            log.warning("Nieczytelny opis firmware %s", found[name])
    return result


def _fits_q35(desc: dict) -> bool:
    for target in desc.get("targets", []):
        if target.get("architecture") == "x86_64" and any(
                fnmatch.fnmatch("pc-q35-10.0", m) for m in target.get("machines", [])):
            return True
    return False


def find_uefi(secure_boot: bool, dirs: tuple[Path, ...] = SEARCH_DIRS) -> UefiFirmware | None:
    """Najlepsze UEFI dla q35. secure_boot=True: z Secure Boot i wgranymi kluczami."""
    for name, desc in _descriptors(dirs):
        if "uefi" not in desc.get("interface-types", []) or not _fits_q35(desc):
            continue
        mapping = desc.get("mapping", {})
        if mapping.get("device") != "flash":
            continue
        code = mapping.get("executable", {})
        template = mapping.get("nvram-template", {})
        # Potrzebujemy osobnego wzorca NVRAM w formacie raw (z niego robimy qcow2).
        if not template.get("filename") or code.get("format", "raw") != "raw" \
                or template.get("format", "raw") != "raw":
            continue
        features = set(desc.get("features", []))
        has_sb = "secure-boot" in features
        if secure_boot and not (has_sb and "enrolled-keys" in features):
            continue
        if not secure_boot and has_sb:
            continue
        if not (Path(code["filename"]).exists() and Path(template["filename"]).exists()):
            continue
        log.debug("Wybrane UEFI: %s", name)
        return UefiFirmware(
            code=code["filename"],
            vars_template=template["filename"],
            secure_boot=has_sb,
            requires_smm="requires-smm" in features,
            description=desc.get("description", name),
        )
    return None
