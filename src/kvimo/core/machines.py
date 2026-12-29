"""Maszyny wirtualne: lista i podstawowe akcje (start, wstrzymanie, wyłączenie, usuwanie).

CO: cienka warstwa nad libvirt, która zwraca proste dane (MachineInfo) i zamienia
błędy libvirt na kategorie (MachineProblem). Teksty dla użytkownika trzyma ui.

DLACZEGO tak:
- Maszyny wskazujemy po UUID, nie po nazwie: nazwę da się zmienić, UUID nie.
- Przed każdą akcją sprawdzamy stan maszyny sami. Różne sterowniki libvirt
  zgłaszają "zły stan" różnymi kodami (QEMU: OPERATION_INVALID, sterownik
  testowy: INTERNAL_ERROR), a użytkownik ma dostać zawsze to samo zdanie.
  Kod błędu libvirt i tak rozpoznajemy, bo stan może się zmienić między
  sprawdzeniem a akcją.
- Wszystkie funkcje blokują (czekają na libvirt), więc ui woła je z wątku tła.
"""

from __future__ import annotations

import logging
import os
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum, auto
from types import ModuleType
from typing import Any, TypeVar

from kvimo.core import connection
from kvimo.core.connection import LibvirtConnection

log = logging.getLogger(__name__)

T = TypeVar("T")


class MachineState(Enum):
    """Stan maszyny tak, jak pokazuje go program (Działa / Wstrzymana / Wyłączona)."""

    RUNNING = auto()
    PAUSED = auto()
    SHUTOFF = auto()
    OTHER = auto()   # awaria, uśpienie przez system gościa, stan nieznany


class MachineProblem(Enum):
    """Rodzaj problemu z akcją na maszynie, w kategoriach zrozumiałych dla użytkownika."""

    NOT_FOUND = auto()          # maszyny już nie ma (np. usunięta w innym programie)
    WRONG_STATE = auto()        # akcja nie pasuje do stanu, np. start działającej
    PERMISSION_DENIED = auto()
    NO_SPACE = auto()           # za mało miejsca na dysk maszyny
    NOT_SUPPORTED = auto()      # ta maszyna albo sterownik tego nie obsługuje
    ALREADY_EXISTS = auto()     # np. snapshot albo maszyna o tej nazwie już jest
    KVM_UNAVAILABLE = auto()    # QEMU nie może użyć /dev/kvm
    GPU_NOT_READY = auto()      # oddana karta nie jest przy vfio-pci (start by zawisł)
    UNKNOWN = auto()


class MachineError(Exception):
    """Akcja na maszynie się nie udała. `details` to tekst techniczny do logu."""

    def __init__(self, problem: MachineProblem, details: str) -> None:
        super().__init__(details)
        self.problem = problem
        self.details = details


def _is_windows(os_id: str | None) -> bool:
    return bool(os_id and "microsoft.com/win" in os_id)


@dataclass(frozen=True)
class MachineInfo:
    """Dane jednej maszyny do listy i panelu szczegółów."""

    uuid: str
    name: str
    state: MachineState
    vcpus: int
    memory_mib: int   # pamięć przydzielona w konfiguracji (maksymalna)
    template: bool = False   # wzorzec do tworzenia maszyn; Kvimo go nie uruchamia
    os_id: str | None = None # identyfikator libosinfo (ikona systemu na liście)

    @property
    def is_windows(self) -> bool:
        return _is_windows(self.os_id)


# Stany libvirt -> nasze stany. NAZWY stałych, liczby czytamy z biblioteki
# (ta sama zasada co w connection.py).
# SHUTDOWN to "w trakcie wyłączania": maszyna nadal działa.
# BLOCKED to "czeka na zasoby": dla użytkownika też działa.
_STATE_NAMES: dict[str, MachineState] = {
    "VIR_DOMAIN_RUNNING": MachineState.RUNNING,
    "VIR_DOMAIN_BLOCKED": MachineState.RUNNING,
    "VIR_DOMAIN_SHUTDOWN": MachineState.RUNNING,
    "VIR_DOMAIN_PAUSED": MachineState.PAUSED,
    "VIR_DOMAIN_SHUTOFF": MachineState.SHUTOFF,
}

_NOT_FOUND_CODES = frozenset({"VIR_ERR_NO_DOMAIN", "VIR_ERR_NO_DOMAIN_SNAPSHOT"})
_WRONG_STATE_CODES = frozenset({"VIR_ERR_OPERATION_INVALID"})
_NOT_SUPPORTED_CODES = frozenset({
    "VIR_ERR_OPERATION_UNSUPPORTED",
    "VIR_ERR_NO_SUPPORT",
    "VIR_ERR_ARGUMENT_UNSUPPORTED",
    "VIR_ERR_CONFIG_UNSUPPORTED",
})
_EXISTS_CODES = frozenset({"VIR_ERR_DOM_EXIST", "VIR_ERR_STORAGE_VOL_EXIST"})
_PERMISSION_CODES = frozenset({
    "VIR_ERR_OPERATION_DENIED",
    "VIR_ERR_ACCESS_DENIED",
    "VIR_ERR_AUTH_FAILED",
})


# libvirt nie ma na to osobnego kodu, przekazuje tylko tekst z QEMU (nie jest tłumaczony).
_KVM_MESSAGES = ("Could not access KVM kernel module", "failed to initialize kvm")


def state_from_code(libvirt: ModuleType, code: int) -> MachineState:
    """Zamienia liczbę stanu z libvirt (virDomainState) na MachineState."""
    for name, state in _STATE_NAMES.items():
        if getattr(libvirt, name, None) == code:
            return state
    return MachineState.OTHER


def classify_error(code_names: set[str] | frozenset[str]) -> MachineProblem:
    """Zamienia nazwy kodów VIR_ERR_* na kategorię problemu. Bez libvirt, łatwa do testów."""
    if code_names & _NOT_FOUND_CODES:
        return MachineProblem.NOT_FOUND
    if code_names & _WRONG_STATE_CODES:
        return MachineProblem.WRONG_STATE
    if code_names & _PERMISSION_CODES:
        return MachineProblem.PERMISSION_DENIED
    if code_names & _NOT_SUPPORTED_CODES:
        return MachineProblem.NOT_SUPPORTED
    if code_names & _EXISTS_CODES:
        return MachineProblem.ALREADY_EXISTS
    return MachineProblem.UNKNOWN


# --- wspólne narzędzia -----------------------------------------------------

def _libvirt() -> ModuleType:
    # Przez moduł connection, żeby testy mogły podmienić bibliotekę w jednym miejscu.
    return connection._load_libvirt()


def call(what: str, action: Callable[[], T], *, quiet: bool = False) -> T:
    """Wykonuje wywołanie libvirt i zamienia jego błąd na MachineError z kategorią.

    `quiet=True`: błąd idzie do logu tylko na poziomie debug. Dla wywołań, które
    mogą się nie udać w normalnej pracy (np. miniatura ekranu w chwili, gdy
    maszyna się wyłącza), żeby nie zaśmiecać logu ostrzeżeniami.
    """
    libvirt = _libvirt()
    try:
        return action()
    except libvirt.libvirtError as exc:
        names = connection._code_names(libvirt, exc.get_error_code())
        message = exc.get_error_message() or str(exc)
        problem = classify_error(names)
        if problem is MachineProblem.UNKNOWN and any(t in message for t in _KVM_MESSAGES):
            problem = MachineProblem.KVM_UNAVAILABLE
        log.log(logging.DEBUG if quiet else logging.WARNING,
                "%s: %s (%s)", what, message, problem.name)
        raise MachineError(problem, message) from exc


def lookup(conn: LibvirtConnection, uuid: str) -> Any:
    """Obiekt maszyny z libvirt albo MachineError(NOT_FOUND)."""
    return call(f"Szukanie maszyny {uuid}", lambda: conn.raw.lookupByUUIDString(uuid))


def domain_state(dom: Any) -> MachineState:
    code, _reason = call(f"Stan maszyny {dom.UUIDString()}", dom.state)
    return state_from_code(_libvirt(), code)


def require_state(dom: Any, allowed: set[MachineState], action: str) -> None:
    """Zgłasza WRONG_STATE, jeśli maszyna jest w stanie, w którym akcja nie ma sensu."""
    state = domain_state(dom)
    if state not in allowed:
        raise MachineError(
            MachineProblem.WRONG_STATE,
            f"{action}: maszyna '{dom.name()}' jest w stanie {state.name}",
        )


# Własny wpis Kvimo w metadanych maszyny. Leży w jej konfiguracji w libvirt, więc
# przetrwa reinstalację programu; inne programy go ignorują.
KVIMO_NS = "https://cyryllo.github.io/kvimo/xmlns/1"


def _kvimo_mark(dom: Any, key: str) -> str:
    libvirt = _libvirt()
    try:
        xml = dom.metadata(libvirt.VIR_DOMAIN_METADATA_ELEMENT, KVIMO_NS,
                           libvirt.VIR_DOMAIN_AFFECT_CONFIG)
    except libvirt.libvirtError:
        return ""   # zwykła maszyna: nie ma naszego wpisu
    return ET.fromstring(xml).get(key, "")


def is_template(dom: Any) -> bool:
    """Czy maszyna jest oznaczona jako szablon (core/templates.py)."""
    return _kvimo_mark(dom, "template") == "yes"


def pending_hostname(dom: Any) -> str:
    """Nazwa komputera, którą system ma dostać przy pierwszym starcie (core/identity.py)."""
    return _kvimo_mark(dom, "hostname")


def refuse_template(dom: Any, action: str) -> None:
    if is_template(dom):
        raise MachineError(MachineProblem.NOT_SUPPORTED, f"{action}: '{dom.name()}' to szablon")


# Przestrzeń nazw libosinfo w metadanych maszyny. Używają jej też virt-manager
# i GNOME Boxes, więc system wpisany przez nas widzą inne programy i odwrotnie.
LIBOSINFO_NS = "http://libosinfo.org/xmlns/libvirt/domain/1.0"


def _os_id(dom: Any) -> str | None:
    """System zapisany przy maszynie albo None, gdy nikt go nie podał."""
    libvirt = _libvirt()
    try:
        xml = dom.metadata(libvirt.VIR_DOMAIN_METADATA_ELEMENT, LIBOSINFO_NS,
                           libvirt.VIR_DOMAIN_AFFECT_CONFIG)
        # metadata() oddaje element bez przestrzeni nazw (sprawdzone na libvirt 11.3),
        # inaczej niż XML całej maszyny; {*} pasuje w obu przypadkach.
        os_el = ET.fromstring(xml).find("{*}os")
    except (libvirt.libvirtError, ET.ParseError):
        return None
    return os_el.get("id") if os_el is not None else None


def _info(dom: Any) -> MachineInfo:
    # info() zwraca [stan, pamięć maks. KiB, pamięć bieżąca KiB, liczba vCPU, czas CPU].
    # Jedno wywołanie zamiast kilku: mniej rozmów z usługą przy długiej liście.
    state, max_kib, _cur_kib, vcpus, _cpu_time = dom.info()
    return MachineInfo(
        uuid=dom.UUIDString(),
        name=dom.name(),
        state=state_from_code(_libvirt(), state),
        vcpus=vcpus,
        memory_mib=max_kib // 1024,
        template=is_template(dom),
        os_id=_os_id(dom),
    )


# --- lista -----------------------------------------------------------------

def list_machines(conn: LibvirtConnection) -> list[MachineInfo]:
    """Wszystkie maszyny (włączone i wyłączone), posortowane po nazwie."""
    domains = call("Lista maszyn", lambda: conn.raw.listAllDomains(0))
    machines: list[MachineInfo] = []
    for dom in domains:
        try:
            machines.append(call(f"Dane maszyny {dom.UUIDString()}", lambda d=dom: _info(d)))
        except MachineError as exc:
            # DLACZEGO pomijamy: maszyna mogła zniknąć między listą a odczytem
            # (usunięta w innym programie). Reszta listy jest nadal ważna.
            if exc.problem is not MachineProblem.NOT_FOUND:
                raise
    return sorted(machines, key=lambda m: m.name.casefold())


def get_machine(conn: LibvirtConnection, uuid: str) -> MachineInfo:
    """Aktualne dane jednej maszyny."""
    dom = lookup(conn, uuid)
    return call(f"Dane maszyny {uuid}", lambda: _info(dom))


# --- szczegóły -------------------------------------------------------------

class NetworkKind(Enum):
    """Rodzaj połączenia karty sieciowej, jak w planie (trzy rodzaje + inne)."""

    NAT = auto()        # jak przez router
    BRIDGE = auto()     # jak zwykła karta
    INTERNAL = auto()   # sieć wewnętrzna
    OTHER = auto()


@dataclass(frozen=True)
class DiskInfo:
    target: str                 # nazwa w maszynie, np. "vda", "sda"
    device: str                 # "disk" albo "cdrom"
    path: str                   # plik na hoście; pusty, gdy napęd bez płyty
    capacity_bytes: int | None  # rozmiar widziany przez maszynę; None, gdy nieznany
    allocation_bytes: int | None = None   # ile miejsca plik naprawdę zajmuje


@dataclass(frozen=True)
class NicInfo:
    kind: NetworkKind
    source: str   # nazwa sieci libvirt albo karty hosta
    mac: str


@dataclass(frozen=True)
class MachineDetails:
    info: MachineInfo
    disks: tuple[DiskInfo, ...]
    nics: tuple[NicInfo, ...]
    uefi: bool
    memory_locked: bool
    os_id: str | None   # identyfikator libosinfo, np. "http://microsoft.com/win/11"
    # Kanały virtio (nazwa -> stan "connected"/"disconnected"; None, gdy maszyna nie działa)
    channels: dict[str, str | None] = field(default_factory=dict)
    graphics: tuple[str, ...] = ()   # rodzaje ekranu, np. ("spice",)
    serial: bool = False             # port szeregowy (konsola w zakładce Terminal)
    accel3d: bool = False            # karta virtio z akceleracją 3D (OpenGL, VirGL)
    spice_gl: bool = False           # starsze ustawienie 3D: OpenGL wprost w SPICE (0.4.1)
    video_model: str = ""            # karta graficzna maszyny, np. "virtio", "qxl"
    vgamem_kib: int | None = None    # pamięć obrazu karty QXL (decyduje o maks. rozdzielczości)
    autostart: bool = False          # maszyna startuje sama po włączeniu komputera
    note: str = ""                   # notatka użytkownika (<description> w libvirt)
    tpm: bool = False                # wirtualny moduł TPM
    secure_boot: bool = False        # UEFI z Secure Boot
    new_hostname: str = ""           # nazwa komputera do nadania przy pierwszym starcie
    host_cards: tuple[str, ...] = () # nazwy kart z komputera oddanych maszynie (etap 4B)

    @property
    def is_windows(self) -> bool:
        return _is_windows(self.os_id)


@dataclass(frozen=True)
class _ParsedXml:
    """Wynik czytania XML maszyny, zanim dopytamy usługę o rozmiary i sieci."""

    disks: tuple[tuple[str, str, str], ...]        # (target, device, path)
    nics: tuple[tuple[str, str, str], ...]         # (typ, źródło, mac)
    uefi: bool
    memory_locked: bool
    os_id: str | None
    channels: dict[str, str | None] = field(default_factory=dict)
    graphics: tuple[str, ...] = ()
    serial: bool = False
    accel3d: bool = False
    spice_gl: bool = False
    video_model: str = ""
    vgamem_kib: int | None = None
    note: str = ""
    tpm: bool = False
    secure_boot: bool = False


def register_namespaces(xml: str) -> None:
    """Przed zmianą XML maszyny przez ElementTree.

    ElementTree zapisuje obce przestrzenie nazw jako ns0, ns1... Rejestrujemy
    przedrostki z oryginału (np. libosinfo w metadanych), żeby XML wyglądał tak samo.
    """
    for prefix, uri in re.findall(r'xmlns:([A-Za-z0-9_.-]+)="([^"]+)"', xml):
        ET.register_namespace(prefix, uri)


def has_accel3d(root: ET.Element) -> bool:
    """Czy główna karta graficzna ma włączoną akcelerację 3D (VirGL).

    DLACZEGO tylko <acceleration accel3d='yes'>: to jedyne ustawienie libvirt,
    które zmienia kartę na wersję z OpenGL (virtio-vga-gl). Ekran z <gl> bez
    niego to zwykła grafika.
    """
    for model in root.findall("./devices/video/model"):
        acc = model.find("acceleration")
        if model.get("type") == "virtio" and acc is not None and acc.get("accel3d") == "yes":
            return True
    return False


def _video_info(root: ET.Element) -> dict[str, Any]:
    """Model głównej karty graficznej i (dla QXL) jej pamięć obrazu w KiB."""
    models = root.findall("./devices/video/model")
    model = next((m for m in models if m.get("primary") == "yes"), models[0] if models else None)
    if model is None:
        return {"video_model": "", "vgamem_kib": None}
    vgamem = model.get("vgamem")
    if model.get("type") == "qxl" and vgamem is None:
        vgamem = "16384"   # domyślna wartość libvirt dla QXL
    return {"video_model": model.get("type", ""),
            "vgamem_kib": int(vgamem) if vgamem and vgamem.isdigit() else None}


def parse_domain_xml(xml: str) -> _ParsedXml:
    """Wyciąga z XML maszyny to, co pokazuje okno. Bez libvirt, łatwe do testów."""
    root = ET.fromstring(xml)
    disks = []
    for disk in root.findall("./devices/disk"):
        target = disk.find("target")
        source = disk.find("source")
        path = ""
        if source is not None:
            # Plik ("file"), urządzenie ("dev") albo wolumin w magazynie ("volume").
            path = source.get("file") or source.get("dev") or source.get("volume") or ""
        disks.append((target.get("dev", "") if target is not None else "",
                      disk.get("device", "disk"), path))
    nics = []
    for nic in root.findall("./devices/interface"):
        source = nic.find("source")
        mac = nic.find("mac")
        src = ""
        if source is not None:
            src = source.get("network") or source.get("bridge") or source.get("dev") or ""
        nics.append((nic.get("type", ""), src, mac.get("address", "") if mac is not None else ""))
    os_el = root.find("os")
    uefi = secure_boot = False
    if os_el is not None:
        loader = os_el.find("loader")
        uefi = os_el.get("firmware") == "efi" or (
            loader is not None and loader.get("type") == "pflash")
        # secure="yes" to samo firmware z obsługą Secure Boot; wzorzec NVRAM z kluczami
        # dobiera builder. Maszyny z innych programów mogą mieć to tylko w <firmware>.
        feature = os_el.find("./firmware/feature[@name='secure-boot']")
        secure_boot = (loader is not None and loader.get("secure") == "yes") or (
            feature is not None and feature.get("enabled") == "yes")
    os_id = None
    osinfo = root.find(f"./metadata/{{{LIBOSINFO_NS}}}libosinfo/{{{LIBOSINFO_NS}}}os")
    if osinfo is not None:
        os_id = osinfo.get("id")
    channels: dict[str, str | None] = {}
    for channel in root.findall("./devices/channel"):
        target = channel.find("target")
        if target is not None and target.get("type") == "virtio" and target.get("name"):
            channels[target.get("name", "")] = target.get("state")
    graphics = tuple(g.get("type", "") for g in root.findall("./devices/graphics"))
    return _ParsedXml(
        disks=tuple(disks),
        nics=tuple(nics),
        uefi=uefi,
        memory_locked=root.find("./memoryBacking/locked") is not None,
        os_id=os_id,
        channels=channels,
        graphics=graphics,
        serial=root.find("./devices/serial") is not None or root.find("./devices/console") is not None,
        accel3d=has_accel3d(root),
        spice_gl=any(g.get("enable") == "yes"
                     for g in root.findall("./devices/graphics[@type='spice']/gl")),
        note=(root.findtext("description") or "").strip(),
        tpm=root.find("./devices/tpm") is not None,
        secure_boot=secure_boot,
        **_video_info(root),
    )


def _network_kind(conn: LibvirtConnection, nic_type: str, source: str) -> NetworkKind:
    """Rodzaj sieci. Dla sieci libvirt decyduje jej tryb (forward), więc pytamy usługę."""
    if nic_type in ("bridge", "direct"):
        return NetworkKind.BRIDGE
    if nic_type == "user":
        return NetworkKind.NAT
    if nic_type != "network" or not source:
        return NetworkKind.OTHER
    try:
        net_xml = conn.raw.networkLookupByName(source).XMLDesc(0)
    except _libvirt().libvirtError:
        return NetworkKind.OTHER
    forward = ET.fromstring(net_xml).find("forward")
    mode = forward.get("mode", "nat") if forward is not None else None
    if mode is None:
        return NetworkKind.INTERNAL     # bez <forward>: sieć izolowana
    if mode == "nat":
        return NetworkKind.NAT
    if mode == "bridge":
        return NetworkKind.BRIDGE
    return NetworkKind.OTHER


def _block_info(dom: Any, target: str) -> tuple[int | None, int | None]:
    # blockInfo zwraca [pojemność, zajęte, fizycznie]; dla napędu bez płyty
    # albo brakującego pliku zgłasza błąd, wtedy rozmiar jest nieznany.
    try:
        info = dom.blockInfo(target, 0)
        return int(info[0]), int(info[1])
    except _libvirt().libvirtError:
        return None, None


def _autostart(dom: Any) -> bool:
    try:
        return bool(dom.autostart())
    except _libvirt().libvirtError:
        return False   # maszyna tymczasowa (bez zapisanej konfiguracji) go nie ma


def _host_cards(conn: LibvirtConnection, xml: str) -> tuple[str, ...]:
    """Nazwy kart PCI oddanych maszynie, po jednej na kartę (bez funkcji dźwięku itp.)."""
    # Tu, a nie na górze: passthrough i hardware importują machines.
    from kvimo.core import hardware, passthrough
    # DLACZEGO tylko funkcja .0: karta z dźwiękiem HDMI to dwa adresy (01:00.0 i 01:00.1),
    # a użytkownik oddaje jedną kartę. Nazwę ma funkcja główna.
    main = [a for a in passthrough.card_addresses(xml) if a.endswith(".0")]
    names = hardware.gpu_names(conn, main) if main else {}
    return tuple(names.get(a, a) for a in main)


def get_details(conn: LibvirtConnection, uuid: str) -> MachineDetails:
    """Pełne dane do panelu szczegółów: zasoby, dyski, sieć, firmware, system."""
    dom = lookup(conn, uuid)
    info = call(f"Dane maszyny {uuid}", lambda: _info(dom))
    xml = call(f"XML maszyny {uuid}", lambda: dom.XMLDesc(0))
    parsed = parse_domain_xml(xml)
    disks = tuple(
        DiskInfo(target, device, path,
                 *(_block_info(dom, target) if path and device == "disk" else (None, None)))
        for target, device, path in parsed.disks
    )
    nics = tuple(NicInfo(_network_kind(conn, t, src), src, mac) for t, src, mac in parsed.nics)
    return MachineDetails(info=info, disks=disks, nics=nics, uefi=parsed.uefi,
                          memory_locked=parsed.memory_locked, os_id=parsed.os_id,
                          channels=parsed.channels, graphics=parsed.graphics,
                          serial=parsed.serial, accel3d=parsed.accel3d,
                          spice_gl=parsed.spice_gl, video_model=parsed.video_model,
                          vgamem_kib=parsed.vgamem_kib, autostart=_autostart(dom),
                          note=parsed.note, tpm=parsed.tpm,
                          secure_boot=parsed.secure_boot,
                          new_hostname=pending_hostname(dom),
                          host_cards=_host_cards(conn, xml))


# --- pierwsze uruchomienie instalatora Windows ---------------------------------

# Dysk, na którym jeszcze nic nie zainstalowano, zajmuje kilka MB (sam nagłówek
# qcow2). Po instalacji Windows to kilkanaście GB, więc próg 1 GiB jest bezpieczny.
EMPTY_DISK_BYTES = 1024 ** 3
KEY_SPACE = 57          # kod klawisza spacji w zestawie Linuksa (linux/input-event-codes.h)


def installer_pending(details: MachineDetails) -> bool:
    """Czy to Windows przed instalacją: pusty dysk i płyta w napędzie.

    DLACZEGO: płyta Windows w trybie UEFI pokazuje "Press any key to boot from CD
    or DVD" tylko przez kilka sekund i bez naciśnięcia klawisza nie startuje
    (sprawdzone na Windows 11 i OVMF z Debiana 13). Dla takiej maszyny okno
    pomaga nacisnąć klawisz w odpowiedniej chwili (ui/boot_helper.py).
    """
    if not details.is_windows:
        return False
    disks = [d for d in details.disks if d.device == "disk" and d.path]
    has_cd = any(d.device == "cdrom" and d.path for d in details.disks)
    empty = bool(disks) and all(d.allocation_bytes is not None
                                and d.allocation_bytes < EMPTY_DISK_BYTES for d in disks)
    return has_cd and empty


def send_key(conn: LibvirtConnection, uuid: str, keycode: int = KEY_SPACE,
             hold_ms: int = 800) -> None:
    """Naciska klawisz w maszynie. Przytrzymanie ok. 0,8 s, bo program startowy
    płyty Windows sprawdza stan klawisza co chwilę i krótkie naciśnięcie przegapia
    (sprawdzone: 50 ms nie działało, 800 ms działa)."""
    libvirt = _libvirt()
    dom = lookup(conn, uuid)
    call("Naciśnięcie klawisza",
         lambda: dom.sendKey(libvirt.VIR_KEYCODE_SET_LINUX, hold_ms, [keycode], 1, 0))


# --- akcje -----------------------------------------------------------------

def start(conn: LibvirtConnection, uuid: str) -> None:
    """Włącza wyłączoną maszynę."""
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.SHUTOFF}, "Start")
    refuse_template(dom, "Start")
    _refuse_unready_card(dom)
    from kvimo.core import gpu   # tu, bo gpu importuje ten moduł
    gpu.refresh_render_node(conn, uuid)
    _use_all_cores(conn, dom)
    call(f"Start maszyny {uuid}", dom.create)


# --- układ rdzeni -------------------------------------------------------------------

WINDOWS_MAX_SOCKETS = 2   # tyle osobnych procesorów obsługuje Windows 10 i 11


def with_cores(xml: str, vcpus: int) -> str:
    """XML maszyny z `vcpus` rdzeniami w jednym procesorze."""
    register_namespaces(xml)
    root = ET.fromstring(xml)
    vcpu = root.find("vcpu")
    if vcpu is None:
        vcpu = ET.SubElement(root, "vcpu")
    vcpu.text = str(vcpus)
    vcpu.attrib.pop("current", None)
    for old in root.findall("vcpus"):      # lista pojedynczych procesorów: już nieaktualna
        root.remove(old)
    cpu = root.find("cpu")
    if cpu is None:
        cpu = ET.SubElement(root, "cpu")
    topology = cpu.find("topology")
    if topology is None:
        topology = ET.SubElement(cpu, "topology")
    # Iloczyn musi się zgadzać z liczbą rdzeni, inaczej libvirt odmówi zapisu.
    topology.attrib.clear()
    topology.attrib.update(sockets="1", cores=str(vcpus), threads="1")
    return ET.tostring(root, encoding="unicode")


def hides_cores_from_windows(xml: str) -> bool:
    """Czy Windows zobaczy tylko część rdzeni, bo maszyna nie ma zapisanego ich układu."""
    root = ET.fromstring(xml)
    os_id = parse_domain_xml(xml).os_id or ""
    vcpus = int(root.findtext("vcpu") or 1)
    # Układ ustawiony świadomie (np. w innym programie) zostaje bez zmian.
    return ("microsoft.com/win" in os_id and vcpus > WINDOWS_MAX_SOCKETS
            and root.find("./cpu/topology") is None)


def _full_config(dom: Any) -> str:
    """Zapisana konfiguracja razem z hasłami (SECURE), do ponownego zapisu bez strat."""
    libvirt = _libvirt()
    return call("Konfiguracja maszyny", lambda: dom.XMLDesc(
        libvirt.VIR_DOMAIN_XML_INACTIVE | libvirt.VIR_DOMAIN_XML_SECURE))


def _use_all_cores(conn: LibvirtConnection, dom: Any) -> None:
    """Przed startem: maszyna z Windows dostaje układ, w którym widać wszystkie rdzenie.

    DLACZEGO: bez układu 4 rdzenie to dla maszyny 4 osobne procesory i Windows używał
    tylko 2 (29.12.2026). Maszyny utworzone przed poprawką naprawiają się przy starcie.
    """
    xml = _full_config(dom)
    if not hides_cores_from_windows(xml):
        return
    vcpus = int(ET.fromstring(xml).findtext("vcpu") or 1)
    call("Zapis układu rdzeni", lambda: conn.raw.defineXML(with_cores(xml, vcpus)))
    log.info("Maszyna %s: %d rdzeni w jednym procesorze (Windows używał tylko %d)",
             dom.UUIDString(), vcpus, WINDOWS_MAX_SOCKETS)


def _refuse_unready_card(dom: Any) -> None:
    """Nie startuje maszyny z kartą, której komputer jeszcze nie oddał (zob. core/passthrough.py).

    DLACZEGO: libvirt odpinałby kartę od jej sterownika w trakcie startu, a przy nvidia
    to odpinanie potrafi zawiesić libvirt na zawsze. Maszyny bez kart nic to nie kosztuje.
    """
    from kvimo.core import passthrough   # tu, bo passthrough importuje ten moduł

    xml = call(f"Konfiguracja maszyny {dom.UUIDString()}",
               lambda: dom.XMLDesc(getattr(_libvirt(), "VIR_DOMAIN_XML_INACTIVE", 2)))
    missing = passthrough.not_ready(xml)
    if missing:
        raise MachineError(MachineProblem.GPU_NOT_READY,
                           f"Start: karta {', '.join(missing)} nie jest przy vfio-pci")


def pause(conn: LibvirtConnection, uuid: str) -> None:
    """Wstrzymuje działającą maszynę. Pamięć zostaje zajęta, procesor stoi."""
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.RUNNING}, "Wstrzymanie")
    call(f"Wstrzymanie maszyny {uuid}", dom.suspend)


def resume(conn: LibvirtConnection, uuid: str) -> None:
    """Wznawia wstrzymaną maszynę."""
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.PAUSED}, "Wznowienie")
    call(f"Wznowienie maszyny {uuid}", dom.resume)


def shutdown(conn: LibvirtConnection, uuid: str) -> None:
    """Prosi system w maszynie o wyłączenie, jak krótkie wciśnięcie przycisku zasilania.

    Funkcja wraca od razu, maszyna wyłącza się chwilę później. System gościa
    może prośbę zignorować; wtedy zostaje force_off().
    """
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.RUNNING}, "Wyłączenie")
    call(f"Wyłączenie maszyny {uuid}", dom.shutdown)


def reboot(conn: LibvirtConnection, uuid: str) -> None:
    """Prosi system w maszynie o ponowne uruchomienie (jak "Uruchom ponownie" w menu systemu).

    Wraca od razu. Działa przez ACPI albo agenta QEMU; system może prośbę
    zignorować, wtedy zostaje reset().
    """
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.RUNNING}, "Ponowne uruchomienie")
    call(f"Ponowne uruchomienie maszyny {uuid}", lambda: dom.reboot(0))


def reset(conn: LibvirtConnection, uuid: str) -> None:
    """Uruchamia maszynę ponownie natychmiast, jak przycisk RESET. Niezapisane dane giną."""
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.RUNNING, MachineState.PAUSED}, "Wymuszony restart")
    call(f"Wymuszony restart maszyny {uuid}", lambda: dom.reset(0))


def force_off(conn: LibvirtConnection, uuid: str) -> None:
    """Wyłącza maszynę natychmiast, jak wyciągnięcie wtyczki. Niezapisane dane w maszynie giną."""
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.RUNNING, MachineState.PAUSED, MachineState.OTHER},
             "Wymuszone wyłączenie")
    call(f"Wymuszone wyłączenie maszyny {uuid}", dom.destroy)


# Co usuwamy razem z maszyną. Wszystko to są dane, które bez maszyny są
# bezużyteczne: zapisany stan, opisy snapshotów i checkpointów, plik UEFI
# (NVRAM) i stan wirtualnego TPM. Bez flag NVRAM i snapshotów libvirt
# odmawia usunięcia maszyny z UEFI albo ze snapshotami (opis virDomainUndefineFlags).
_UNDEFINE_BASIC = ("VIR_DOMAIN_UNDEFINE_MANAGED_SAVE", "VIR_DOMAIN_UNDEFINE_SNAPSHOTS_METADATA")
# Te flagi rozumie sterownik QEMU, a sterownik testowy je odrzuca ("unsupported flags").
_UNDEFINE_QEMU = ("VIR_DOMAIN_UNDEFINE_CHECKPOINTS_METADATA", "VIR_DOMAIN_UNDEFINE_NVRAM",
                  "VIR_DOMAIN_UNDEFINE_TPM")


def undefine_flags(libvirt: ModuleType, hypervisor: str) -> int:
    """Flagi usuwania maszyny dla danego sterownika (hypervisor jak w ConnectionInfo)."""
    names = _UNDEFINE_BASIC + (_UNDEFINE_QEMU if hypervisor.upper() == "QEMU" else ())
    flags = 0
    for name in names:
        flags |= getattr(libvirt, name, 0)
    return flags


# Tu libvirt trzyma stan TPM, w podkatalogu o nazwie z UUID maszyny. Zawartości nie
# odczytamy (należy do roota), ale samo istnienie podkatalogu sprawdzić można.
TPM_STATE_DIR = "/var/lib/libvirt/swtpm"


def _claim_tpm_state(conn: LibvirtConnection, dom: Any, uuid: str) -> None:
    """Przed usunięciem maszyny: żeby klucze z odłączonego modułu TPM nie zostały na dysku.

    DLACZEGO tak: libvirt kasuje stan TPM razem z maszyną tylko wtedy, gdy ma ona TPM
    w konfiguracji (sprawdzone na 11.3). Dodajemy go więc na chwilę z powrotem.
    """
    if not os.path.isdir(os.path.join(TPM_STATE_DIR, uuid)):
        return
    try:
        set_tpm(conn, uuid, True)
    except MachineError:
        log.warning("Stan TPM maszyny %s może zostać na dysku", uuid, exc_info=True)


def delete(conn: LibvirtConnection, uuid: str) -> None:
    """Usuwa wyłączoną maszynę z libvirt. PLIKÓW DYSKÓW NIE RUSZA.

    DLACZEGO tylko wyłączoną: libvirt pozwala usunąć działającą (zamienia ją
    w tymczasową, która znika po wyłączeniu), ale dla użytkownika to pułapka.
    Kasowanie dysków będzie osobną funkcją, wołaną dopiero po pytaniu w oknie.
    """
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.SHUTOFF}, "Usunięcie")
    flags = undefine_flags(_libvirt(), conn.info.hypervisor)
    _claim_tpm_state(conn, dom, uuid)
    call(f"Usunięcie maszyny {uuid}", lambda: dom.undefineFlags(flags))
    log.info("Usunięto maszynę %s (%s), dyski zostały na miejscu", dom.name(), uuid)


# --- procesor i pamięć (okno "Ustawienia" maszyny) -------------------------------

def set_resources(conn: LibvirtConnection, uuid: str, vcpus: int, memory_mib: int) -> None:
    """Zmienia liczbę rdzeni i pamięć w konfiguracji. Tylko przy wyłączonej maszynie.

    DLACZEGO rdzenie przez zapis całej konfiguracji: ich liczba i układ (topology) muszą
    się zgadzać, więc trzeba zmienić oba naraz.
    DLACZEGO kolejność przy pamięci zależy od kierunku: libvirt nie przyjmie bieżącej
    wartości większej od maksymalnej ani maksymalnej mniejszej od bieżącej.
    """
    if vcpus < 1 or memory_mib < 1:
        raise MachineError(MachineProblem.NOT_SUPPORTED, f"Złe zasoby: {vcpus} vCPU, {memory_mib} MiB")
    libvirt = _libvirt()
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.SHUTOFF}, "Zmiana zasobów")
    info = call("Dane maszyny", lambda: _info(dom))
    if vcpus != info.vcpus:
        xml = with_cores(_full_config(dom), vcpus)
        dom = call("Zmiana liczby rdzeni", lambda: conn.raw.defineXML(xml))
    kib = memory_mib * 1024
    mem_cfg = libvirt.VIR_DOMAIN_MEM_CONFIG
    mem_steps = [(kib, mem_cfg | libvirt.VIR_DOMAIN_MEM_MAXIMUM), (kib, mem_cfg)]
    if memory_mib < info.memory_mib:
        mem_steps.reverse()
    for size, flags in mem_steps:
        call("Zmiana pamięci", lambda s=size, f=flags: dom.setMemoryFlags(s, f))
    log.info("Zasoby maszyny %s: %d rdzeni, %d MiB", uuid, vcpus, memory_mib)


# Wirtualny TPM 2.0 (program swtpm). Każda maszyna ma własny, przypisany do jej UUID.
TPM_XML = "<tpm model='tpm-crb'><backend type='emulator' version='2.0'/></tpm>"


def with_tpm(xml: str, enabled: bool) -> str:
    """XML maszyny z modułem TPM albo bez niego. Istniejącego modułu nie zmienia."""
    register_namespaces(xml)
    root = ET.fromstring(xml)
    devices = root.find("devices")
    if devices is None:
        raise MachineError(MachineProblem.NOT_SUPPORTED, "XML maszyny nie ma urządzeń")
    present = devices.findall("tpm")
    if enabled and not present:
        devices.append(ET.fromstring(TPM_XML))
    elif not enabled:
        for tpm in present:
            devices.remove(tpm)
    return ET.tostring(root, encoding="unicode")


def set_tpm(conn: LibvirtConnection, uuid: str, enabled: bool) -> None:
    """Dodaje albo usuwa moduł TPM. Tylko przy wyłączonej maszynie (zmiana sprzętu).

    Secure Boot nie ma takiego przełącznika: wymagałby podmiany plików UEFI
    zainstalowanego systemu, po czym mógłby on przestać startować.
    """
    libvirt = _libvirt()
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.SHUTOFF}, "Zmiana modułu TPM")
    # SECURE: bez tej flagi libvirt pomija hasła (np. do ekranu) i zapis by je skasował.
    flags = libvirt.VIR_DOMAIN_XML_INACTIVE | libvirt.VIR_DOMAIN_XML_SECURE
    xml = call("Konfiguracja maszyny", lambda: dom.XMLDesc(flags))
    if (ET.fromstring(xml).find("./devices/tpm") is not None) == enabled:
        return
    new_xml = with_tpm(xml, enabled)
    call("Zapis konfiguracji maszyny", lambda: conn.raw.defineXML(new_xml))
    log.info("Moduł TPM w %s: %s", uuid, "dodany" if enabled else "usunięty")


def set_autostart(conn: LibvirtConnection, uuid: str, enabled: bool) -> None:
    """Włącza albo wyłącza uruchamianie maszyny razem z komputerem. W każdym stanie maszyny.

    DLACZEGO bez polkit: to ustawienie maszyny w libvirt, a nie systemu. Maszyny
    startuje usługa libvirt przy starcie komputera, także gdy Kvimo jest zamknięte.
    """
    dom = lookup(conn, uuid)
    if enabled:
        refuse_template(dom, "Automatyczny start")
    call(f"Automatyczny start maszyny {uuid}", lambda: dom.setAutostart(1 if enabled else 0))
    log.info("Maszyna %s: automatyczny start %s", uuid, "włączony" if enabled else "wyłączony")


def set_note(conn: LibvirtConnection, uuid: str, text: str) -> None:
    """Zapisuje notatkę przy maszynie, w każdym jej stanie. Pusta: usuwa notatkę.

    To zwykły opis maszyny w libvirt, więc widzą go też inne programy (virt-manager).
    """
    libvirt = _libvirt()
    dom = lookup(conn, uuid)
    # XML nie przyjmuje znaków sterujących (np. wklejonych z terminala).
    clean = "".join(c for c in text if c in "\n\t" or ord(c) >= 32).strip()
    flags = libvirt.VIR_DOMAIN_AFFECT_CONFIG
    if call("Stan maszyny", dom.isActive):
        flags |= libvirt.VIR_DOMAIN_AFFECT_LIVE   # szczegóły działającej czytamy z jej stanu
    call("Zapis notatki", lambda: dom.setMetadata(
        libvirt.VIR_DOMAIN_METADATA_DESCRIPTION, clean or None, None, None, flags))


def rename(conn: LibvirtConnection, uuid: str, new_name: str) -> None:
    """Zmienia nazwę wyłączonej maszyny. Snapshoty zostają (sprawdzone na libvirt 11.3).

    Pliki dysków zostają pod dotychczasowymi nazwami; to tylko nazwa maszyny.
    """
    name = new_name.strip()
    if not name:
        raise MachineError(MachineProblem.NOT_SUPPORTED, "Pusta nazwa maszyny")
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.SHUTOFF}, "Zmiana nazwy")
    if name == dom.name():
        return
    others = {d.name().casefold() for d in call("Lista maszyn", conn.raw.listAllDomains)
              if d.UUIDString() != uuid}
    if name.casefold() in others:
        raise MachineError(MachineProblem.ALREADY_EXISTS, f"Maszyna {name!r} już jest")
    call(f"Zmiana nazwy maszyny {uuid}", lambda: dom.rename(name, 0))
    log.info("Maszyna %s ma nową nazwę: %s", uuid, name)
