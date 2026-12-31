"""Karta graficzna oddana maszynie (etap 4B): zapis w konfiguracji maszyny i sprawdzenie przed startem.

CO:
- assign()/unassign(): dopisuje albo usuwa kartę (wszystkie funkcje jej gniazda PCI)
  w zapisanej konfiguracji wyłączonej maszyny jako <hostdev type='pci' managed='yes'>.
- card_addresses(): które z oddanych urządzeń PCI to karty graficzne. Dysku albo karty
  sieciowej oddanych poza Kvimo (np. w virt-managerze) program nie zabiera ani nie blokuje.
- not_ready(): które oddane karty nie są teraz przy vfio-pci. machines.start() pyta o to
  przed każdym startem.

DLACZEGO blokada startu: libvirt przy managed='yes' sam odpina kartę od jej sterownika.
Przy sterowniku nvidia (z modeset) to odpinanie zawiesiło libvirt (sprawdzone na laptopie
29.12.2026), a cały program czekał bez końca. Dlatego Kvimo startuje maszynę z kartą
tylko wtedy, gdy karta jest już przy vfio-pci (przygotowana przy starcie komputera,
zob. hw/vfio.py). Wtedy libvirt nie ma czego odpinać.

Składnia z dokumentacji libvirt (formatdomain.html, "USB / PCI / SCSI devices"):
<hostdev mode='subsystem' type='pci' managed='yes'><source><address domain bus slot
function/></source></hostdev>; managed='yes': "detached from the host before being
passed on to the guest" i "reattached to the host after the guest exits".
"""

from __future__ import annotations

import logging
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from kvimo.core import connection, hostsetup
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import (
    MachineError, MachineProblem, MachineState, call, domain_state, lookup, register_namespaces,
    require_state,
)
from kvimo.hw.probe import ROOT
from kvimo.hw import probe, report, vfio
from kvimo.hw.vfio import VFIO_DRIVER, CardState, PassthroughCard

log = logging.getLogger(__name__)

_ADDRESS = re.compile(r"^([0-9a-f]{4}):([0-9a-f]{2}):([0-9a-f]{2})\.([0-7])$")


# Znacznik kart oddanych przez Kvimo: <alias name='ua-…'/>. libvirt zachowuje takie własne
# nazwy urządzeń (formatdomain.html: przedrostek "ua-", znaki [a-zA-Z0-9_-], bez powtórzeń).
ALIAS_PREFIX = "ua-kvimo-gpu-"


def _parts(address: str) -> tuple[int, int, int, int]:
    match = _ADDRESS.match(address.lower())
    if not match:
        raise MachineError(MachineProblem.NOT_SUPPORTED, f"Zły adres PCI: {address}")
    return tuple(int(p, 16) for p in match.groups())  # type: ignore[return-value]


def _address_of(hostdev: ET.Element) -> str | None:
    addr = hostdev.find("./source/address")
    if addr is None:
        return None
    try:
        nums = [int(addr.get(k, "0"), 0) for k in ("domain", "bus", "slot", "function")]
    except ValueError:
        return None
    return f"{nums[0]:04x}:{nums[1]:02x}:{nums[2]:02x}.{nums[3]:x}"


def pci_hostdevs(xml: str) -> list[str]:
    """Adresy wszystkich urządzeń PCI komputera oddanych maszynie (z jej XML)."""
    found = []
    for hostdev in ET.fromstring(xml).findall("./devices/hostdev[@type='pci']"):
        address = _address_of(hostdev)
        if address:
            found.append(address)
    return found


def _slot(address: str) -> str:
    return address.rsplit(".", 1)[0]


def _display_slots(root: Path) -> set[str]:
    """Gniazda PCI komputera, w których jest teraz karta graficzna."""
    return {gpu.slot for gpu in probe.list_gpu_devices(root)}


def card_addresses(xml: str, root: Path = ROOT) -> list[str]:
    """Adresy PCI kart graficznych oddanych maszynie (z funkcjami, np. dźwiękiem HDMI).

    CO: urządzenia ze znacznikiem Kvimo oraz te, które w komputerze są kartą graficzną
    (karta oddana ręcznie, np. przez virsh).
    DLACZEGO znacznik: sam adres nie wystarcza. Po wyjęciu karty nie ma jej w /sys, a po
    dołożeniu innej adresy mogą się przesunąć i wskazywać np. dysk komputera. Takie
    urządzenie ma zostać zatrzymane przed startem i dać się zabrać w Kvimo.
    """
    marked, others = [], []
    for hostdev in ET.fromstring(xml).findall("./devices/hostdev[@type='pci']"):
        address = _address_of(hostdev)
        if not address:
            continue
        alias = hostdev.find("alias")
        name = alias.get("name", "") if alias is not None else ""
        (marked if name.startswith(ALIAS_PREFIX) else others).append(address)
    if others:
        slots = _display_slots(root)
        others = [a for a in others if _slot(a) in slots]
    return marked + others


def hostdev_element(address: str) -> ET.Element:
    domain, bus, slot, function = _parts(address)
    hostdev = ET.Element("hostdev", mode="subsystem", type="pci", managed="yes")
    source = ET.SubElement(hostdev, "source")
    ET.SubElement(source, "address", domain=f"0x{domain:04x}", bus=f"0x{bus:02x}",
                  slot=f"0x{slot:02x}", function=f"0x{function:x}")
    ET.SubElement(hostdev, "alias",
                  name=f"{ALIAS_PREFIX}{domain:04x}-{bus:02x}-{slot:02x}-{function:x}")
    return hostdev


def _free_bus(root: ET.Element) -> int | None:
    """Wolne gniazdo PCI Express maszyny (numer szyny); gdy brak wolnego, dopisuje nowe.

    None: maszyna bez PCI Express (np. i440fx) albo jeszcze bez zapisanych gniazd. Wtedy
    miejsce dla karty wybiera libvirt, jak dawniej.
    """
    controllers = root.findall("./devices/controller[@type='pci']")
    if not any(c.get("model") == "pcie-root" for c in controllers):
        return None
    try:
        indexes = {int(c.get("index", "")): c.get("model") for c in controllers}
        used = {int(a.get("bus", "0"), 0)
                for a in root.findall("./devices/*/address[@type='pci']")}
    except ValueError:
        return None
    for index in sorted(indexes):
        if indexes[index] == "pcie-root-port" and index not in used:
            return index
    index = max(indexes) + 1
    devices = root.find("devices")
    if index > 0xFF or devices is None:
        return None
    ET.SubElement(devices, "controller", type="pci", index=str(index), model="pcie-root-port")
    return index


def _put_in_one_slot(root: ET.Element, hostdevs: list[ET.Element]) -> None:
    """Wkłada funkcje jednej karty do jednego gniazda maszyny, z tymi samymi numerami funkcji.

    DLACZEGO: bez adresu libvirt daje karcie i jej dźwiękowi HDMI dwa osobne gniazda. W
    prawdziwym komputerze to zawsze jedno gniazdo i takiego układu spodziewa się sterownik.
    RX 570 w Windows 11 (31.12.2026): w dwóch gniazdach niebieski ekran, w jednym działa;
    zmienił się wtedy też sterownik, więc to nie jest dowód, że winne były gniazda.
    Składnia: formatdomain.html, "Device Addresses" (multifunction='on' przy funkcji 0).
    """
    parts = [_parts(_address_of(h) or "") for h in hostdevs]
    same_card = len({p[:3] for p in parts}) == 1
    if len(parts) < 2 or not same_card or all(p[3] != 0 for p in parts):
        return
    bus = _free_bus(root)
    if bus is None:
        return
    for hostdev, (_domain, _bus, _slot_no, function) in zip(hostdevs, parts):
        address = ET.SubElement(hostdev, "address", type="pci", domain="0x0000",
                                bus=f"0x{bus:02x}", slot="0x00", function=f"0x{function:x}")
        if function == 0:
            address.set("multifunction", "on")


def with_card(xml: str, addresses: tuple[str, ...]) -> str:
    """XML maszyny z dopisanymi urządzeniami PCI (tych, które już są, nie powtarza)."""
    register_namespaces(xml)
    root = ET.fromstring(xml)
    devices = root.find("devices")
    if devices is None:
        devices = ET.SubElement(root, "devices")
    present = set(pci_hostdevs(xml))
    added = [hostdev_element(a) for a in addresses if a.lower() not in present]
    devices.extend(added)
    if len(added) == len(addresses):      # część karty już jest w maszynie: nie przestawiamy
        _put_in_one_slot(root, added)
    return ET.tostring(root, encoding="unicode")


def without_card(xml: str, addresses: tuple[str, ...]) -> str:
    """XML maszyny bez podanych urządzeń PCI."""
    register_namespaces(xml)
    root = ET.fromstring(xml)
    devices = root.find("devices")
    gone = {a.lower() for a in addresses}
    if devices is not None:
        for hostdev in devices.findall("hostdev[@type='pci']"):
            if _address_of(hostdev) in gone:
                devices.remove(hostdev)
    return ET.tostring(root, encoding="unicode")


def _inactive_xml(dom: object) -> str:
    libvirt = connection._load_libvirt()
    flag = getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2)
    return call("Konfiguracja maszyny", lambda: dom.XMLDesc(flag))  # type: ignore[attr-defined]


def assigned(conn: LibvirtConnection, uuid: str) -> list[str]:
    """Adresy PCI kart graficznych oddanych maszynie w jej zapisanej konfiguracji."""
    return card_addresses(_inactive_xml(lookup(conn, uuid)))


def assign(conn: LibvirtConnection, uuid: str, card: PassthroughCard) -> None:
    """Oddaje kartę maszynie. Tylko wyłączona maszyna i karta już przy vfio-pci."""
    if card.state is not CardState.READY:
        raise MachineError(MachineProblem.GPU_NOT_READY,
                           f"Karta {card.gpu.address} nie jest przy vfio-pci ({card.state.name})")
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.SHUTOFF}, "Oddanie karty")
    new_xml = with_card(_inactive_xml(dom), card.addresses)
    call("Zapis konfiguracji maszyny", lambda: conn.raw.defineXML(new_xml))
    log.info("Karta %s oddana maszynie %s", ", ".join(card.addresses), uuid)


def unassign(conn: LibvirtConnection, uuid: str, addresses: tuple[str, ...]) -> None:
    """Zabiera kartę maszynie (z zapisanej konfiguracji). Tylko wyłączona maszyna."""
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.SHUTOFF}, "Zabranie karty")
    new_xml = without_card(_inactive_xml(dom), addresses)
    call("Zapis konfiguracji maszyny", lambda: conn.raw.defineXML(new_xml))
    log.info("Karta %s zabrana maszynie %s", ", ".join(addresses), uuid)


def host_driver(address: str, root: Path = ROOT) -> str:
    """Sterownik, który teraz trzyma urządzenie PCI w komputerze (pusty: żaden)."""
    link = root / "sys/bus/pci/devices" / address / "driver"
    return os.path.basename(os.readlink(link)) if link.is_symlink() else ""


def not_ready(xml: str, root: Path = ROOT) -> list[str]:
    """Oddane maszynie karty graficzne, które nie są przy vfio-pci (start by zawisł).

    Innych urządzeń PCI (dysk, karta sieciowa) nie sprawdzamy: libvirt odpina je sam.
    """
    return [a for a in card_addresses(xml, root) if host_driver(a, root) != VFIO_DRIVER]


# --- przygotowanie karty w systemie (pomocnik administratora przez pkexec) ------------

# Musi się zgadzać z packaging/debian/rules i exec.path w regule polkit.
HELPER = "/usr/libexec/kvimo/kvimo-host-helper"


def helper_available() -> bool:
    """Czy pomocnik jest zainstalowany (z paczki). Z kodu źródłowego go nie ma."""
    return os.access(HELPER, os.X_OK) and hostsetup.pkexec_available()


def prepare_change(card: PassthroughCard) -> hostsetup.Change:
    """Polecenie przygotowania karty i jego cofnięcie (do podglądu i wykonania)."""
    return hostsetup.Change(
        ("pkexec", HELPER, "vfio-apply", "--ids", ",".join(card.ids),
         "--drivers", ",".join(vfio.host_drivers(card))),
        ("pkexec", HELPER, "vfio-undo"))


def undo_change() -> hostsetup.Change:
    return hostsetup.Change(("pkexec", HELPER, "vfio-undo"))


def prepare_preview(card: PassthroughCard) -> str:
    """Co dokładnie zmieni się w systemie: do pokazania przed zgodą użytkownika."""
    return (f"/{vfio.CONFIG_PATH}:\n{vfio.config_text(card)}\n"
            f"/{vfio.INITRAMFS_MODULES} (jeśli jeszcze nie ma):\n{vfio.initramfs_line()}\n"
            "update-initramfs -u\n")


def _backup_folder(output: str) -> str:
    for line in output.splitlines():
        if line.startswith("KOPIA "):
            return line[len("KOPIA "):].strip()
    return ""


def prepare(card: PassthroughCard) -> str:
    """Przygotowuje kartę (pkexec + pomocnik). Zwraca katalog kopii. SetupError przy błędzie."""
    if card.state in (CardState.READY, CardState.CONFLICT):
        raise MachineError(MachineProblem.NOT_SUPPORTED,
                           f"Karta {card.gpu.address}: stan {card.state.name}, nie przygotowuję")
    folder = _backup_folder(hostsetup.run_change(prepare_change(card)))
    log.info("Karta %s przygotowana dla vfio-pci, kopia: %s", card.gpu.address, folder)
    return folder


def undo_prepare() -> str:
    """Cofa przygotowanie (usuwa plik Kvimo i linię w initramfs). Zwraca katalog kopii."""
    folder = _backup_folder(hostsetup.run_change(undo_change()))
    log.info("Cofnięto przygotowanie karty, kopia: %s", folder)
    return folder


def manual_commands(card: PassthroughCard) -> str:
    """Te same zmiany jako polecenia do terminala (gdy pomocnika nie ma, np. Kvimo z kodu)."""
    conf = vfio.config_text(card).replace("'", "'\\''")
    return (f"sudo cp -a /{vfio.INITRAMFS_MODULES} /{vfio.INITRAMFS_MODULES}.kvimo-$(date +%Y%m%d-%H%M%S)\n"
            f"printf '%s' '{conf}' | sudo tee /{vfio.CONFIG_PATH}\n"
            f"grep -q '^{vfio.VFIO_MODULE}' /{vfio.INITRAMFS_MODULES} || "
            f"echo '{vfio.initramfs_line().strip()}' | sudo tee -a /{vfio.INITRAMFS_MODULES}\n"
            "sudo update-initramfs -u\n")


# --- dane dla strony "Karta graficzna" w ustawieniach maszyny -------------------------

@dataclass(frozen=True)
class PassthroughView:
    card: PassthroughCard | None    # karta, którą da się oddać maszynie; None: nie ma takiej
    card_name: str                  # np. "NVIDIA TU117M [GeForce GTX 1650 Mobile / Max-Q]"
    assigned: tuple[str, ...]       # adresy PCI oddane tej maszynie
    running: bool                   # maszyna działa (zmiany tylko przy wyłączonej)
    monitor_card: str = ""          # nazwa karty, której oddanie blokuje tylko podłączony monitor


def candidate_card(root: Path = ROOT) -> PassthroughCard | None:
    """Karta, którą można oddać maszynie: nie wyświetla pulpitu i ma osobną grupę IOMMU."""
    gpus = probe.list_gpu_devices(root)
    for gpu in gpus:
        if report.gpu_role(gpu, gpus) == "free":
            return vfio.card_state(gpu, root)
    return None


def monitor_blocked(root: Path = ROOT) -> str:
    """Adres karty, którą dałoby się oddać po odłączeniu od niej monitora (pusty: brak)."""
    gpus = probe.list_gpu_devices(root)
    return next((g.address for g in gpus if report.gpu_role(g, gpus) == "monitor"), "")


def view(conn: LibvirtConnection, uuid: str) -> PassthroughView:
    """Stan karty i maszyny dla strony ustawień. Wołać w wątku tła."""
    from kvimo.core import hardware   # tu: hardware importuje sporo modułów core

    card = candidate_card()
    blocked = "" if card is not None else monitor_blocked()
    address = card.gpu.address if card is not None else blocked
    name = hardware.gpu_names(conn, [address]).get(address, address) if address else ""
    dom = lookup(conn, uuid)
    return PassthroughView(card, name if card is not None else "",
                           tuple(card_addresses(_inactive_xml(dom))),
                           domain_state(dom) is not MachineState.SHUTOFF,
                           name if blocked else "")
