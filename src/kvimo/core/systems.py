"""Systemy w maszynach: co jest zainstalowane, jak to nazwać i zapisać.

CO: tabela znanych systemów, rozpoznawanie ich z identyfikatora libosinfo, z nazwy
płyty instalacyjnej i od agenta w maszynie, oraz zapis przy maszynie.

DLACZEGO identyfikatory libosinfo: to wspólny standard. Ten sam wpis czytają
virt-manager i GNOME Boxes, więc system ustawiony w Kvimo widzą też one i odwrotnie.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from enum import Enum, auto
from typing import Any
from xml.sax.saxutils import quoteattr

from kvimo.core import connection
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import LIBOSINFO_NS, call, lookup

log = logging.getLogger(__name__)

GENERIC_LINUX = "http://libosinfo.org/linux/2022"


class OsFamily(Enum):
    LINUX = auto()
    WINDOWS = auto()
    UNKNOWN = auto()   # brak informacji albo inny system (np. FreeBSD)


@dataclass(frozen=True)
class System:
    key: str       # tak samo nazywa system agent w maszynie (ID z /etc/os-release)
    label: str
    uri: str       # początek identyfikatora libosinfo; dalej "/wersja"


SYSTEMS: tuple[System, ...] = (
    System("debian", "Debian", "http://debian.org/debian"),
    System("ubuntu", "Ubuntu", "http://ubuntu.com/ubuntu"),
    System("fedora", "Fedora", "http://fedoraproject.org/fedora"),
    System("linuxmint", "Linux Mint", "http://linuxmint.com/linuxmint"),
    System("arch", "Arch Linux", "http://archlinux.org/archlinux"),
    System("manjaro", "Manjaro", "http://manjaro.org/manjaro"),
    System("endeavouros", "EndeavourOS", "http://endeavouros.com/endeavouros"),
    System("opensuse", "openSUSE", "http://opensuse.org/opensuse"),
    System("rocky", "Rocky Linux", "http://rockylinux.org/rocky"),
    System("almalinux", "AlmaLinux", "http://almalinux.org/almalinux"),
    System("centos", "CentOS Stream", "http://centos.org/centos-stream"),
    System("rhel", "Red Hat Enterprise Linux", "http://redhat.com/rhel"),
    System("kali", "Kali Linux", "http://kali.org/kali"),
    System("nixos", "NixOS", "http://nixos.org/nixos"),
    System("alpine", "Alpine Linux", "http://alpinelinux.org/alpinelinux"),
    System("gentoo", "Gentoo", "http://gentoo.org/gentoo"),
    System("pop", "Pop!_OS", "http://system76.com/popos"),
    System("zorin", "Zorin OS", "http://zorin.com/zorinos"),
    System("elementary", "elementary OS", "http://elementary.io/elementary"),
)
# Dystrybucje bez własnego wpisu powyżej, ale na pewno Linux. DLACZEGO lista, a nie
# "wszystko poza Windows": w bazie libosinfo są też systemy BSD, macOS i Solaris.
_OTHER_LINUX = ("libosinfo.org/linux", "suse.com/", "oracle.com/ol", "voidlinux.org/",
                "endlessos.com/", "mageia.org/", "altlinux.org/", "debian.org/", "ubuntu.com/",
                "fedoraproject.org/", "redhat.com/", "centos.org/", "opensuse.org/")

# Do wyboru w ustawieniach maszyny: (identyfikator, nazwa).
CHOICES: tuple[tuple[str, str], ...] = (
    (GENERIC_LINUX, "Linux"),
    *((s.uri, s.label) for s in SYSTEMS if s.key in (
        "debian", "ubuntu", "fedora", "linuxmint", "arch", "opensuse")),
    ("http://microsoft.com/win/11", "Windows 11"),
    ("http://microsoft.com/win/10", "Windows 10"),
)


def _address(os_id: str) -> str:
    return os_id.split("://", 1)[-1].removeprefix("www.")


def find(os_id: str | None) -> System | None:
    """Znana dystrybucja z identyfikatora, np. "http://debian.org/debian/13"."""
    if not os_id:
        return None
    address = _address(os_id)
    for system in SYSTEMS:
        uri = _address(system.uri)
        if address == uri or address.startswith(uri + "/"):
            return system
    return None


def family(os_id: str | None) -> OsFamily:
    if not os_id:
        return OsFamily.UNKNOWN
    address = _address(os_id)
    if address.startswith("microsoft.com/"):
        return OsFamily.WINDOWS
    if find(os_id) is not None or address.startswith(_OTHER_LINUX):
        return OsFamily.LINUX
    return OsFamily.UNKNOWN


def label(os_id: str | None) -> str:
    """Nazwa do pokazania, np. "Debian 13". Pusty napis, gdy systemu nie znamy."""
    if not os_id:
        return ""
    address = _address(os_id)
    if match := re.match(r"microsoft\.com/win/([^/]+)", address):
        return f"Windows {match.group(1)}"
    if address.startswith("libosinfo.org/linux"):
        return "Linux"
    if (system := find(os_id)) is not None:
        version = address[len(_address(system.uri)):].strip("/")
        return f"{system.label} {version}".strip()
    parts = [p for p in address.split("/")[1:] if p]
    return " ".join([parts[0].capitalize(), *parts[1:]]) if parts else os_id


def from_name(name: str) -> str:
    """Identyfikator z nazwy proponowanej po płycie ("Debian 13"). Pusty: nie wiadomo."""
    for system in SYSTEMS:
        if name == system.label or name.startswith(system.label + " "):
            version = name[len(system.label):].strip()
            return f"{system.uri}/{version}" if version else system.uri
    return ""


def from_agent(info: dict[str, Any]) -> str:
    """Identyfikator z odpowiedzi agenta w maszynie (guest-get-osinfo). Pusty: nie wiadomo."""
    key = str(info.get("os.id", "")).lower()
    # Z obcego systemu bierzemy tylko znaki, które mogą być w numerze wersji.
    version = re.sub(r"[^0-9A-Za-z._-]", "", str(info.get("os.version-id", "")))[:20]
    if key == "mswindows":
        return f"http://microsoft.com/win/{version}" if version else ""
    if key.startswith("opensuse"):
        key = "opensuse"
    for system in SYSTEMS:
        if system.key == key:
            return f"{system.uri}/{version}" if version else system.uri
    return ""


def is_vague(os_id: str | None) -> bool:
    """Czy warto zapytać maszynę o system: nic nie zapisano albo samo "Linux"."""
    return not os_id or os_id == GENERIC_LINUX


def set_os(conn: LibvirtConnection, uuid: str, os_id: str) -> None:
    """Zapisuje przy maszynie, jaki ma system. Pusty: usuwa wpis. W każdym stanie maszyny."""
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    flags = libvirt.VIR_DOMAIN_AFFECT_CONFIG
    if call("Stan maszyny", dom.isActive):
        flags |= libvirt.VIR_DOMAIN_AFFECT_LIVE   # szczegóły działającej czytamy z jej stanu
    xml = f"<libosinfo><os id={quoteattr(os_id)}/></libosinfo>" if os_id else None
    call("Zapis systemu maszyny", lambda: dom.setMetadata(
        libvirt.VIR_DOMAIN_METADATA_ELEMENT, xml, "libosinfo", LIBOSINFO_NS, flags))


def learn_os(conn: LibvirtConnection, uuid: str) -> str:
    """Pyta agenta w działającej maszynie o system i zapisuje odpowiedź.

    Zwraca zapisany identyfikator albo pusty napis (agent milczy albo system nieznany).
    """
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    try:
        info = dom.guestInfo(libvirt.VIR_DOMAIN_GUEST_INFO_OS, 0)
    except (libvirt.libvirtError, AttributeError) as exc:
        log.debug("Agent maszyny %s nie podał systemu: %s", uuid, exc)
        return ""
    os_id = from_agent(info)
    if os_id:
        set_os(conn, uuid, os_id)
        log.info("Maszyna %s: system %s", uuid, os_id)
    return os_id
