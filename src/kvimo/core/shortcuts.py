"""Skróty do programów z Windows w menu Linuksa.

CO: opis programu (JSON) i ikona leżą w ~/.local/share/kvimo/apps/, a skrót to plik
.desktop w ~/.local/share/applications/, który woła `kvimo --open-app <id>`.

DLACZEGO opis osobno: ścieżki Windows mają odwrotne ukośniki, spacje i cudzysłowy,
których w linii Exec pliku .desktop nie da się czytelnie zapisać. Samo id jest bezpieczne.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from kvimo.core.winapps import WindowsApp

log = logging.getLogger(__name__)

_ID = re.compile(r"[0-9a-f]{16}")


@dataclass(frozen=True)
class SavedApp:
    """Program zapamiętany do otwierania z menu albo przyciskiem."""

    id: str
    machine: str        # UUID maszyny
    name: str
    command: str        # polecenie w Windows; puste: zwykły pulpit


DESKTOP = "desktop"


def desktop_session(machine: str) -> SavedApp:
    """Cały pulpit Windows zamiast programu (przycisk "Otwórz przez RDP" z FreeRDP)."""
    return SavedApp(DESKTOP, machine, "Windows", "")


def _data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"))


def _apps_dir() -> Path:
    return _data_home() / "kvimo" / "apps"


def desktop_path(app_id: str) -> Path:
    return _data_home() / "applications" / f"kvimo-app-{app_id}.desktop"


def icon_path(app_id: str) -> Path:
    return _apps_dir() / f"{app_id}.png"


def window_class(app_id: str) -> str:
    """Klasa okna: po niej pulpit łączy okno programu z ikoną skrótu."""
    return f"kvimo-app-{app_id}"


def app_id(machine: str, app: WindowsApp) -> str:
    return hashlib.sha256(f"{machine}\n{app.command}".encode()).hexdigest()[:16]


def remember(machine: str, app: WindowsApp) -> SavedApp:
    """Zapisuje opis i ikonę programu. Skrótu w menu jeszcze nie tworzy."""
    saved = SavedApp(app_id(machine, app), machine, app.name, app.command)
    folder = _apps_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{saved.id}.json").write_text(json.dumps(
        {"machine": saved.machine, "name": saved.name, "command": saved.command},
        ensure_ascii=False, indent=1), encoding="utf-8")
    if app.icon:
        icon_path(saved.id).write_bytes(app.icon)
    return saved


def load(saved_id: str) -> SavedApp | None:
    if not _ID.fullmatch(saved_id):   # id przychodzi z wiersza polecenia
        return None
    try:
        data = json.loads((_apps_dir() / f"{saved_id}.json").read_text(encoding="utf-8"))
        return SavedApp(saved_id, data["machine"], data["name"], data["command"])
    except (OSError, ValueError, KeyError):
        log.warning("Brak opisu programu %s", saved_id)
        return None


def launcher() -> list[str]:
    """Polecenie Kvimo: program z paczki, a przy pracy z kodu ten sam Python."""
    path = shutil.which("kvimo")
    return [path] if path else [sys.executable, "-m", "kvimo.main"]


def _escape(text: str) -> str:
    """Wartość w pliku .desktop: ukośnik i znaki sterujące według specyfikacji."""
    return re.sub(r"[\x00-\x1f]", " ", text).replace("\\", "\\\\")


def desktop_entry(saved: SavedApp, machine_name: str) -> str:
    icon = icon_path(saved.id)
    command = " ".join(f'"{part}"' if " " in part else part for part in launcher())
    return "\n".join([
        "[Desktop Entry]", "Type=Application",
        f"Name={_escape(saved.name)}",
        f"Comment={_escape(f'Windows: {machine_name}')}",
        f"Exec={command} --open-app {saved.id}",
        f"Icon={icon if icon.exists() else 'io.github.cyryllo.Kvimo'}",
        f"StartupWMClass={window_class(saved.id)}",
        "Terminal=false", "Categories=Utility;", ""])


def in_menu(saved_id: str) -> bool:
    return desktop_path(saved_id).exists()


def add_to_menu(saved: SavedApp, machine_name: str) -> None:
    path = desktop_path(saved.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(desktop_entry(saved, machine_name), encoding="utf-8")
    log.info("Dodano skrót %s", path)


def remove_from_menu(saved_id: str) -> None:
    desktop_path(saved_id).unlink(missing_ok=True)


def remove_machine(machine: str) -> int:
    """Usuwa wszystkie skróty i opisy programów maszyny. Zwraca ich liczbę."""
    count = 0
    for path in _apps_dir().glob("*.json"):
        saved = load(path.stem)
        if saved is not None and saved.machine == machine:
            remove_from_menu(saved.id)
            icon_path(saved.id).unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            count += 1
    return count
