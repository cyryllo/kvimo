"""Ustawienia programu w pliku TOML (~/.config/kvimo/settings.toml).

CO: małe ustawienia programu, np. czy pokazywać podpowiedź przed otwarciem
ekranu maszyny. Maszyny trzyma libvirt, nie ten plik.

DLACZEGO własny zapis: Python ma w bibliotece standardowej tylko odczyt TOML
(tomllib). Ustawienia są proste (wartości logiczne i lista reguł USB), więc
zapis to kilka linii, bez dodatkowej zależności.
"""

from __future__ import annotations

import json
import logging
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from kvimo.core.usb import UsbRule

log = logging.getLogger(__name__)

# Języki interfejsu. Pusty napis: jak w systemie (zmienne LANG/LANGUAGE).
LANGUAGES = ("pl", "en")
# Motyw okna. Pusty napis: jasny albo ciemny, tak jak pulpit.
THEMES = ("light", "dark")
# Program do pulpitu Windows (RDP). Pusty napis: pierwszy zainstalowany.
RDP_CLIENTS = ("krdc", "remmina", "xfreerdp3")


@dataclass
class Settings:
    show_console_tips: bool = True   # okno z podpowiedzią przed "Otwórz ekran"
    close_to_tray: bool = True       # zamknięcie okna chowa program do zasobnika
    language: str = ""               # "", "pl" albo "en"; pusty: jak w systemie
    theme: str = ""                  # "", "light" albo "dark"; pusty: jak w systemie
    rdp_client: str = ""             # "" albo jeden z RDP_CLIENTS
    apps_client: str = ""            # programy z Windows: "krdc" albo "" (FreeRDP)
    # Folder wymiany plików z programami z Windows; None: domyślny, "": wyłączony.
    apps_folder: str | None = None
    usb_rules: list[UsbRule] = field(default_factory=list)   # "zawsze do tej maszyny"

    def rule_for(self, vendor_id: int, product_id: int) -> UsbRule | None:
        return next((r for r in self.usb_rules
                     if (r.vendor_id, r.product_id) == (vendor_id, product_id)), None)

    def set_rule(self, vendor_id: int, product_id: int, machine: str | None) -> None:
        """Ustawia regułę dla urządzenia (machine=None: usuwa). Jedno urządzenie, jedna maszyna."""
        self.usb_rules = [r for r in self.usb_rules
                          if (r.vendor_id, r.product_id) != (vendor_id, product_id)]
        if machine:
            self.usb_rules.append(UsbRule(vendor_id, product_id, machine))


def settings_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "kvimo" / "settings.toml"


def default_apps_folder() -> str:
    """Folder wymiany plików z Windows, gdy użytkownik nie wybrał innego.

    DLACZEGO osobny: programy z Windows mogą w nim zmieniać i usuwać pliki, więc bez pytania
    nie dostają Dokumentów ani Pulpitu. Nazwa jest taka sama w każdym języku programu,
    żeby zmiana języka nie zmieniała folderu.
    """
    return str(Path.home() / "Kvimo")


def shared_folder(settings: Settings) -> str:
    """Folder, który zobaczą programy z Windows; pusty: żaden."""
    return default_apps_folder() if settings.apps_folder is None else settings.apps_folder


def usable_folder(path: str) -> bool:
    """Czy FreeRDP może udostępnić folder (przecinek rozdziela u niego części argumentu)."""
    return Path(path).is_dir() and "," not in path and path.isprintable()


def ensure_shared_folder(settings: Settings) -> str:
    """To samo co shared_folder(), ale zakłada folder domyślny, jeśli go jeszcze nie ma.

    Wybranego folderu nie zakłada: mógł zniknąć, bo np. dysk nie jest podłączony.
    """
    folder = shared_folder(settings)
    if folder == default_apps_folder():
        Path(folder).mkdir(parents=True, exist_ok=True)
    return folder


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
    for name in ("show_console_tips", "close_to_tray"):
        if isinstance(data.get(name), bool):
            setattr(settings, name, data[name])
    if data.get("language") in LANGUAGES:
        settings.language = data["language"]
    if data.get("theme") in THEMES:
        settings.theme = data["theme"]
    if data.get("rdp_client") in RDP_CLIENTS:
        settings.rdp_client = data["rdp_client"]
    if data.get("apps_client") == "krdc":
        settings.apps_client = "krdc"
    if isinstance(data.get("apps_folder"), str):
        settings.apps_folder = data["apps_folder"]
    for rule in data.get("usb_rule", []):
        try:
            settings.usb_rules.append(UsbRule(int(rule["vendor"]), int(rule["product"]),
                                              str(rule["machine"])))
        except (KeyError, TypeError, ValueError):
            log.warning("Pominięto nieczytelną regułę USB: %r", rule)
    return settings


def save(settings: Settings, path: Path | None = None) -> None:
    """Zapisuje ustawienia (najpierw do pliku tymczasowego, potem podmiana)."""
    path = path or settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    def flag(value: bool) -> str:
        return "true" if value else "false"

    lines = ["# Ustawienia programu Kvimo",
             f"show_console_tips = {flag(settings.show_console_tips)}",
             f"close_to_tray = {flag(settings.close_to_tray)}"]
    if settings.language in LANGUAGES:
        lines.append(f'language = "{settings.language}"')
    if settings.theme in THEMES:
        lines.append(f'theme = "{settings.theme}"')
    if settings.rdp_client in RDP_CLIENTS:
        lines.append(f'rdp_client = "{settings.rdp_client}"')
    if settings.apps_client == "krdc":
        lines.append('apps_client = "krdc"')
    if settings.apps_folder is not None:
        # Napis JSON jest też poprawnym napisem TOML (cudzysłowy i ukośniki w ścieżce).
        lines.append(f"apps_folder = {json.dumps(settings.apps_folder, ensure_ascii=False)}")
    for rule in settings.usb_rules:
        # UUID ma tylko cyfry szesnastkowe i myślniki, więc cudzysłów wystarczy.
        lines += ["", "[[usb_rule]]  # urządzenie USB zawsze do tej maszyny",
                  f"vendor = 0x{rule.vendor_id:04x}", f"product = 0x{rule.product_id:04x}",
                  f'machine = "{rule.machine}"']
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(path)
