"""Okno ekranu maszyny: zewnętrzny program virt-viewer.

CO: uruchamia virt-viewer dla wybranej maszyny, w osobnym procesie.

DLACZEGO virt-viewer, a nie sam remote-viewer (oba są w pakiecie virt-viewer):
virt-viewer sam pyta libvirt o ekran maszyny (SPICE albo VNC), czeka, aż
maszyna wystartuje (--wait), i łączy się ponownie po restarcie (--reconnect).
Z --attach dostaje ekran bezpośrednio od libvirt (virDomainOpenGraphicsFD),
bez otwierania portu sieciowego. remote-viewer wymagałby podania adresu
i portu, które trzeba by najpierw odczytać z XML maszyny.
"""

from __future__ import annotations

import logging
import shutil
import subprocess

log = logging.getLogger(__name__)

VIEWER = "virt-viewer"


class ViewerMissing(Exception):
    """Brak programu virt-viewer (pakiet virt-viewer)."""


def viewer_command(uri: str, uuid: str) -> list[str]:
    """Polecenie otwierające ekran maszyny. Osobno, żeby dało się je przetestować."""
    return [VIEWER, "--connect", uri, "--attach", "--wait", "--reconnect", "--uuid", uuid]


def open_viewer(uri: str, uuid: str) -> None:
    """Otwiera okno ekranu maszyny. Nie czeka na jego zamknięcie."""
    path = shutil.which(VIEWER)
    if path is None:
        raise ViewerMissing(VIEWER)
    cmd = viewer_command(uri, uuid)
    cmd[0] = path
    log.info("Otwieram ekran maszyny: %s", " ".join(cmd))
    # start_new_session: okno ekranu żyje dalej, gdy zamkniemy Kvimo.
    # Wyjście virt-viewer idzie do /dev/null, żeby nie zaśmiecać terminala.
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
