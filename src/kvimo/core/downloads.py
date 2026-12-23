"""Pobieranie obrazów instalacyjnych systemów wprost do biblioteki.

CO: available() pyta strony dystrybucji o aktualne wydania, a download() pobiera
wybrany obraz do magazynu maszyn i sprawdza sumę kontrolną SHA-256.

DLACZEGO tak:
- Numery wersji i sumy czytamy za każdym razem ze stron dystrybucji (HTTPS), a nie z listy
  w programie, która po kilku miesiącach byłaby nieaktualna.
- Dane idą od razu do magazynu, bez pliku tymczasowego: obraz ma kilka GB i zajmowałby
  miejsce dwa razy. Suma liczy się w trakcie; gdy się nie zgadza, plik jest usuwany.
- Sam plik może przyjść z serwera lustrzanego. Podmieniony albo uszkodzony nie przejdzie,
  bo suma pochodzi z innego, zaufanego adresu (wyjątek: Mint, zob. _mint).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from kvimo import __version__
from kvimo.core import storage
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, MachineProblem, call

log = logging.getLogger(__name__)

TIMEOUT_S = 30
_MAX_TEXT = 8 * 1024 * 1024   # spisy wydań mają najwyżej kilkaset kB

DEBIAN = "https://cdimage.debian.org/debian-cd/current/amd64/iso-cd/"
UBUNTU_LTS = "https://changelogs.ubuntu.com/meta-release-lts"
UBUNTU = "https://releases.ubuntu.com/"
FEDORA = "https://fedoraproject.org/releases.json"
MINT = "https://mirrors.kernel.org/linuxmint/stable/"


class DownloadProblem(Exception):
    """Nie udało się pobrać: brak sieci, serwer odmówił, strona się zmieniła."""


class ChecksumMismatch(Exception):
    """Pobrany plik jest inny, niż podaje dystrybucja. Został usunięty."""


@dataclass(frozen=True)
class SystemImage:
    key: str        # jak w core/systems.py
    label: str      # np. "Fedora 45 Workstation"
    url: str
    sha256: str
    size: int = 0   # bajty; 0, gdy serwer nie podał

    @property
    def filename(self) -> str:
        return self.url.rsplit("/", 1)[-1]


def _open(url: str, method: str = "GET") -> Any:
    if not url.startswith("https://"):
        raise DownloadProblem(f"Adres bez szyfrowania: {url}")
    request = urllib.request.Request(url, method=method,
                                     headers={"User-Agent": f"Kvimo/{__version__}"})
    try:
        return urllib.request.urlopen(request, timeout=TIMEOUT_S)  # noqa: S310 (tylko https)
    except (urllib.error.URLError, OSError) as exc:
        raise DownloadProblem(f"{url}: {exc}") from exc


def _text(url: str) -> str:
    with _open(url) as response:
        try:
            return response.read(_MAX_TEXT).decode("utf-8", "replace")
        except OSError as exc:
            raise DownloadProblem(f"{url}: {exc}") from exc


def parse_sums(text: str) -> dict[str, str]:
    """Plik SHA256SUMS: "suma  nazwa" albo "suma *nazwa" w każdej linii."""
    found = {}
    for line in text.splitlines():
        if match := re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?(\S+)", line.strip()):
            found[match.group(2)] = match.group(1).lower()
    return found


def _pick(sums: dict[str, str], pattern: str, where: str) -> tuple[re.Match[str], str]:
    """Plik pasujący do wzorca. Pierwsza grupa to wersja: w spisie bywa ich kilka, bierzemy
    najnowszą (Ubuntu trzyma 26.04 obok 26.04.1)."""
    found = [(match, digest) for name, digest in sums.items()
             if (match := re.fullmatch(pattern, name))]
    if not found:
        raise DownloadProblem(f"{where}: brak pliku pasującego do {pattern}")
    return max(found, key=lambda f: [int(x) for x in f[0].group(1).split(".")])


def _debian() -> list[SystemImage]:
    match, digest = _pick(parse_sums(_text(DEBIAN + "SHA256SUMS")),
                          r"debian-(\d+\.\d+)\.\d+-amd64-netinst\.iso", DEBIAN)
    return [SystemImage("debian", f"Debian {match.group(1)}", DEBIAN + match.group(0), digest)]


def _ubuntu() -> list[SystemImage]:
    versions = re.findall(r"^Version: (\d+\.\d+(?:\.\d+)*)", _text(UBUNTU_LTS), re.M)
    if not versions:
        raise DownloadProblem(f"{UBUNTU_LTS}: brak wersji")
    base = f"{UBUNTU}{versions[-1]}/"   # spis idzie od najstarszej
    match, digest = _pick(parse_sums(_text(base + "SHA256SUMS")),
                          r"ubuntu-([\d.]+)-desktop-amd64\.iso", base)
    return [SystemImage("ubuntu", f"Ubuntu {match.group(1)} LTS", base + match.group(0), digest)]


def _fedora() -> list[SystemImage]:
    text = _text(FEDORA)
    try:
        entries = [e for e in json.loads(text) if e["arch"] == "x86_64"
                   and e["variant"] in ("Workstation", "KDE") and str(e["version"]).isdigit()
                   and e["link"].endswith(".iso")]
        newest = max(int(e["version"]) for e in entries)
        return [SystemImage("fedora", f"Fedora {newest} {e['variant']}", e["link"],
                            e["sha256"].lower(), int(e.get("size") or 0))
                for e in sorted(entries, key=lambda e: e["variant"], reverse=True)
                if int(e["version"]) == newest]
    except (KeyError, TypeError, ValueError) as exc:
        raise DownloadProblem(f"{FEDORA}: nieznany format ({exc!r})") from exc


def _mint() -> list[SystemImage]:
    """Mint nie ma własnego serwera z plikami; sumę i obraz bierzemy z lustra kernel.org."""
    versions = re.findall(r'href="(\d+(?:\.\d+)?)/"', _text(MINT))
    if not versions:
        raise DownloadProblem(f"{MINT}: brak wersji")
    base = MINT + max(versions, key=lambda v: [int(x) for x in v.split(".")]) + "/"
    match, digest = _pick(parse_sums(_text(base + "sha256sum.txt")),
                          r"linuxmint-([\d.]+)-cinnamon-64bit\.iso", base)
    return [SystemImage("linuxmint", f"Linux Mint {match.group(1)} Cinnamon",
                        base + match.group(0), digest)]


_SOURCES: tuple[Callable[[], list[SystemImage]], ...] = (_debian, _ubuntu, _fedora, _mint)


def _with_size(image: SystemImage) -> SystemImage:
    if image.size:
        return image
    try:
        with _open(image.url, "HEAD") as response:
            size = int(response.headers.get("Content-Length") or 0)
    except (DownloadProblem, ValueError):
        return image   # bez rozmiaru też da się pobrać
    return SystemImage(image.key, image.label, image.url, image.sha256, size)


def available() -> list[SystemImage]:
    """Aktualne obrazy. Strona, która nie odpowiada, wypada z listy; błąd, gdy nie ma żadnej."""
    def ask(source: Callable[[], list[SystemImage]]) -> list[SystemImage] | DownloadProblem:
        try:
            return [_with_size(image) for image in source()]
        except DownloadProblem as exc:
            log.warning("Obrazy systemów: %s", exc)
            return exc

    with ThreadPoolExecutor(max_workers=len(_SOURCES)) as pool:
        results = list(pool.map(ask, _SOURCES))
    images = [image for r in results if isinstance(r, list) for image in r]
    if not images:
        raise next(r for r in results if isinstance(r, DownloadProblem))
    return images


class _HashingReader:
    """Czyta odpowiedź serwera i po drodze liczy jej sumę."""

    def __init__(self, response: Any) -> None:
        self._response = response
        self.digest = hashlib.sha256()

    def read(self, size: int) -> bytes:
        try:
            data = self._response.read(size)
        except OSError as exc:   # zerwane połączenie, przekroczony czas
            raise DownloadProblem(str(exc) or repr(exc)) from exc
        self.digest.update(data)
        return data


def download(conn: LibvirtConnection, image: SystemImage,
             progress: Callable[[int, int], None] | None = None,
             cancelled: Callable[[], bool] | None = None,
             pool_name: str = storage.POOL_NAME) -> str:
    """Pobiera obraz do biblioteki i zwraca jego ścieżkę w magazynie."""
    pool = storage._active_pool(conn, pool_name)
    with _open(image.url) as response:
        size = int(response.headers.get("Content-Length") or image.size)
        if not size:
            raise DownloadProblem(f"{image.url}: serwer nie podał rozmiaru")
        existing = storage.find_same(pool, image.filename, size)
        if existing:
            log.info("%s jest już w bibliotece", image.filename)
            return existing
        free = int(call("Wolne miejsce w magazynie", lambda: pool.info()[3]))
        if size > free:
            raise MachineError(MachineProblem.NO_SPACE, f"Obraz {size} B, wolne {free} B")
        reader = _HashingReader(response)
        stem, ext = image.filename.rsplit(".", 1)
        name = storage._free_volume_name(pool, storage.safe_file_base(stem), f".{ext}")
        vol = storage.upload_from(conn, pool, reader, size, name, progress, cancelled)
    if reader.digest.hexdigest() != image.sha256:
        call("Usuwanie uszkodzonego pliku", lambda: vol.delete(0))
        raise ChecksumMismatch(f"{image.url}: {reader.digest.hexdigest()} zamiast {image.sha256}")
    path = call("Ścieżka obrazu", vol.path)
    log.info("Pobrano %s do %s", image.url, path)
    return path
