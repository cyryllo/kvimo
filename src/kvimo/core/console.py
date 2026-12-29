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
import os
import shutil
import subprocess
import threading

log = logging.getLogger(__name__)

VIEWER = "virt-viewer"

# Skróty klawiszowe okna ekranu, ustawione jawnie, żeby podpowiedź w programie
# zawsze mówiła prawdę. Z --hotkeys działają też wtedy, gdy klawiatura jest
# w maszynie. Uwaga (man virt-viewer): skróty niewymienione są wyłączone.
RELEASE_KEYS = "ctrl+alt"            # zwolnienie myszy i klawiatury (lewe Ctrl i Alt)
FULLSCREEN_KEYS = "shift+f11"        # pełny ekran i powrót
CTRL_ALT_DEL_KEYS = "ctrl+alt+end"   # wysyła Ctrl+Alt+Del do maszyny
HOTKEYS = (f"release-cursor={RELEASE_KEYS},toggle-fullscreen={FULLSCREEN_KEYS},"
           f"secure-attention={CTRL_ALT_DEL_KEYS}")


class ViewerMissing(Exception):
    """Brak programu virt-viewer (pakiet virt-viewer)."""


def viewer_command(uri: str, uuid: str) -> list[str]:
    """Polecenie otwierające ekran maszyny. Osobno, żeby dało się je przetestować."""
    return [VIEWER, "--connect", uri, "--attach", "--wait", "--reconnect",
            f"--hotkeys={HOTKEYS}", "--uuid", uuid]


def viewer_env(spice_gl: bool, environ: dict[str, str] | None = None) -> dict[str, str]:
    """Zmienne środowiska dla okna ekranu.

    DLACZEGO X11 na Waylandzie: virt-viewer to program GTK3, a GTK3 na Waylandzie
    nie zna skalowania ułamkowego (np. 115%) i dostaje skalę 2. Po przełączeniu
    na pełny ekran virt-viewer mnoży rozmiar monitora przez tę dwójkę i maszyna
    dostaje np. 5982x2504 zamiast 3440x1440 (sprawdzone na KDE Plasma 6).
    Przez warstwę X11 (Xwayland) skala wynosi 1 i pełny ekran ma dokładnie
    rozdzielczość monitora. GDK_SCALE=1 nie pomaga: GTK3 na Waylandzie go pomija.

    Wyjątek: maszyny ze starszym ustawieniem 3D (OpenGL wprost w SPICE, Kvimo
    0.4.1). Taki obraz przez Xwayland rysował się jako poszarpane śmieci, więc
    one zostają na Waylandzie. Obecne 3D (egl-headless) wysyła zwykły obraz
    i działa przez Xwayland jak każda maszyna.
    """
    env = dict(os.environ if environ is None else environ)
    wayland = bool(env.get("WAYLAND_DISPLAY")) or env.get("XDG_SESSION_TYPE") == "wayland"
    if wayland and env.get("DISPLAY") and not spice_gl and "GDK_BACKEND" not in env:
        env["GDK_BACKEND"] = "x11"
    return env


def start_detached(cmd: list[str], env: dict[str, str] | None = None) -> subprocess.Popen:
    """Uruchamia program z oknem i nie czeka na jego zamknięcie."""
    # start_new_session: okno żyje dalej, gdy zamkniemy Kvimo.
    # Wyjście programu idzie do /dev/null, żeby nie zaśmiecać terminala.
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True, env=env)
    # DLACZEGO wątek: zakończony proces potomny zostaje w systemie jako "zombie"
    # (<defunct>), dopóki rodzic nie odbierze jego kodu wyjścia. Wątek czeka na
    # zamknięcie okna i odbiera kod; daemon, żeby nie blokował zamknięcia Kvimo.
    threading.Thread(target=proc.wait, name=f"window-{proc.pid}", daemon=True).start()
    return proc


def open_viewer(uri: str, uuid: str, spice_gl: bool = False) -> subprocess.Popen:
    """Otwiera okno ekranu maszyny. Nie czeka na jego zamknięcie.

    `spice_gl`: starsze ustawienie 3D (inne środowisko okna, patrz viewer_env).
    """
    path = shutil.which(VIEWER)
    if path is None:
        raise ViewerMissing(VIEWER)
    cmd = viewer_command(uri, uuid)
    cmd[0] = path
    log.info("Otwieram ekran maszyny: %s", " ".join(cmd))
    env = viewer_env(spice_gl)
    if env.get("GDK_BACKEND") == "x11" and "GDK_BACKEND" not in os.environ:
        log.info("Okno ekranu przez Xwayland (skalowanie ułamkowe na Waylandzie)")
    return start_detached(cmd, env)
