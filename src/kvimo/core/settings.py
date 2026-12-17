"""Ustawienia programu w pliku TOML (~/.config/kvimo/settings.toml).

CO: małe ustawienia programu, np. czy pokazywać podpowiedź przed otwarciem
ekranu maszyny. Maszyny trzyma libvirt, nie ten plik.

DLACZEGO własny zapis: Python ma w bibliotece standardowej tylko odczyt TOML
(tomllib). Ustawienia są płaskie (klucz = wartość logiczna), więc zapis to
kilka linii, bez dodatkowej zależności.
"""

from __future__ import annotations

import logging
import os
import tomllib
from dataclasses import asdict, dataclass, fields
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass
class Settings:
    show_console_tips: bool = True   # okno z podpowiedzią przed "Otwórz ekran"


def settings_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "kvimo" / "settings.toml"


def load(path: Path | None = None) -> Settings:
    """Wczytuje ustawienia. Brak albo zepsuty plik: wartości domyślne (z wpisem w logu)."""
    path = path or settings_path()
    settings = Settings()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return settings
    except (OSError, tomllib.TOMLDecodeError) as exc:
        log.warning("Nie udało się odczytać ustawień %s: %s", path, exc)
        return settings
    for f in fields(Settings):
        value = data.get(f.name)
        if isinstance(value, bool):
            setattr(settings, f.name, value)
    return settings


def save(settings: Settings, path: Path | None = None) -> None:
    """Zapisuje ustawienia (najpierw do pliku tymczasowego, potem podmiana)."""
    path = path or settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Ustawienia programu Kvimo"]
    for name, value in asdict(settings).items():
        lines.append(f"{name} = {'true' if value else 'false'}")
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(path)
