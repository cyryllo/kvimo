"""Możliwości programów na hoście, których libvirt nie zgłasza.

CO: lista urządzeń, które zna zainstalowany QEMU (`qemu-system-x86_64 -device help`).

DLACZEGO: libvirt w opisie możliwości (domcapabilities) podaje model karty
"virtio", ale nie mówi, czy QEMU ma moduł OpenGL. W Debianie to osobny pakiet
(qemu-system-modules-opengl). Bez niego urządzenie virtio-vga-gl nie istnieje
i maszyna z akceleracją 3D nie wystartuje, więc sprawdzamy to przed włączeniem.
"""

from __future__ import annotations

import functools
import logging
import re
import subprocess

log = logging.getLogger(__name__)

# Urządzenie z akceleracją OpenGL (VirGL), którego libvirt używa dla
# <model type='virtio'><acceleration accel3d='yes'/> jako głównej karty.
VIRTIO_GL_DEVICE = "virtio-vga-gl"


@functools.lru_cache(maxsize=4)
def qemu_devices(binary: str) -> frozenset[str]:
    """Nazwy urządzeń znanych QEMU. Pusty zbiór, gdy QEMU nie da się uruchomić.

    Wynik w pamięci podręcznej: zestaw urządzeń zmienia się tylko po
    instalacji pakietów, a QEMU uruchamia się ok. 0,1 s.
    """
    try:
        out = subprocess.run([binary, "-device", "help"], capture_output=True, text=True,
                             timeout=15, check=False).stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("Nie udało się zapytać QEMU %s o urządzenia: %s", binary, exc)
        return frozenset()
    return frozenset(re.findall(r'^name "([^"]+)"', out, re.MULTILINE))
