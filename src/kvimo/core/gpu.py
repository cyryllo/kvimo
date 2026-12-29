"""Akceleracja grafiki 3D dla maszyn z Linuksem (etap 3): OpenGL przez VirGL.

CO:
- Karty graficzne hosta, które mogą renderować dla maszyn (węzły /dev/dri/renderD*),
  odczytane przez libvirt razem z nazwą karty.
- Czy ten komputer obsługuje OpenGL w maszynach (karta + moduł OpenGL w QEMU).
- Włączanie i wyłączanie akceleracji w konfiguracji maszyny.

JAK DZIAŁA VirGL: system w maszynie widzi kartę virtio i wysyła polecenia
OpenGL do QEMU, a biblioteka virglrenderer wykonuje je na karcie hosta. Host
dalej normalnie używa swojej karty (to dzielenie karty, nie oddanie jej).
W libvirt to trzy ustawienia:
- <video><model type='virtio'><acceleration accel3d='yes'/></model></video>
- <graphics type='egl-headless'><gl rendernode=.../></graphics>: QEMU rysuje na
  karcie hosta i kopiuje gotowy obraz do zwykłego ekranu,
- <graphics type='spice'> bez OpenGL: okno ekranu jak dla każdej maszyny.
Dlaczego nie OpenGL wprost w SPICE: opis przy with_opengl().

OGRANICZENIA (sprawdzone na libvirt 11.3 i QEMU 10.0, Debian 13):
- Snapshot działającej maszyny nie działa: QEMU nie umie zapisać stanu karty 3D
  ("virgl is not yet migratable"). Snapshot wyłączonej maszyny działa.
- Zrzut ekranu (miniatura w Kvimo) nie działa: obraz powstaje od razu na karcie
  hosta, QEMU nie trzyma jego kopii ("screendump: no surface").
- Vulkan (Venus) odłożony: libvirt nie ma dla niego ustawień, a obejście przez
  parametry QEMU wymaga wyłączenia ochrony seccomp dla wszystkich maszyn
  (szczegóły w docs/plan.md, etap 3). Native context: QEMU 10.0 go nie ma.
- Windows nie ma stabilnych sterowników do tego trybu.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from kvimo.core import connection
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import (
    MachineDetails, MachineError, MachineProblem, MachineState, call, has_accel3d, lookup, register_namespaces,
    require_state,
)
from kvimo.hw import probe

log = logging.getLogger(__name__)

# Ekran bez akceleracji: jak w szablonach Kvimo (tylko ten komputer, port wybiera libvirt).
PLAIN_LISTEN = {"type": "address", "address": "127.0.0.1"}
# Atrybuty <model>, które mają sens tylko dla kart QXL/VGA (pamięć karty).
_LEGACY_VIDEO_ATTRS = ("vram", "ram", "vgamem", "vram64")


@dataclass(frozen=True)
class HostGpu:
    render_node: str    # ścieżka do podania libvirt, najlepiej stała (/dev/dri/by-path/...)
    device: str         # zwykła nazwa węzła, np. /dev/dri/renderD128
    vendor: str         # producent z bazy PCI, np. "Advanced Micro Devices, Inc. [AMD/ATI]"
    product: str        # model z bazy PCI, np. "Phoenix1"
    driver: str         # sterownik w jądrze hosta, np. "amdgpu"

    @property
    def label(self) -> str:
        """Krótka nazwa do okna, np. "AMD Phoenix1"."""
        return " ".join(p for p in (short_vendor(self.vendor), self.product) if p) or self.device


@dataclass(frozen=True)
class HostSupport:
    gpus: tuple[HostGpu, ...]
    qemu_gl: bool       # QEMU ma urządzenie virtio-vga-gl (moduł OpenGL)

    @property
    def opengl(self) -> bool:
        return bool(self.gpus) and self.qemu_gl

    @property
    def gpu(self) -> HostGpu | None:
        """Karta, której użyje maszyna: pierwsza na liście (zwykle jedyna)."""
        return self.gpus[0] if self.gpus else None


def short_vendor(vendor: str) -> str:
    """ "Advanced Micro Devices, Inc. [AMD/ATI]" -> "AMD", "Intel Corporation" -> "Intel"."""
    bracket = re.search(r"\[([^\]/]+)", vendor)
    if bracket:
        return bracket.group(1).strip()
    return vendor.split()[0].rstrip(",") if vendor.split() else ""


# --- karty hosta -------------------------------------------------------------------

def parse_render_node(xml: str) -> tuple[str, str, str] | None:
    """Z opisu urządzenia DRM: (węzeł, stała ścieżka, rodzic PCI). None: to nie węzeł renderowania."""
    root = ET.fromstring(xml)
    cap = root.find("capability[@type='drm']")
    if cap is None or cap.findtext("type") != "render":
        return None
    dev = root.findtext("devnode[@type='dev']") or ""
    link = root.findtext("devnode[@type='link']") or ""
    if not dev:
        return None
    return dev, link or dev, root.findtext("parent") or ""


def parse_pci_names(xml: str) -> tuple[str, str, str]:
    """Z opisu urządzenia PCI: (producent, model, sterownik)."""
    root = ET.fromstring(xml)
    cap = root.find("capability[@type='pci']")
    vendor = cap.findtext("vendor") if cap is not None else ""
    product = cap.findtext("product") if cap is not None else ""
    return (vendor or "").strip(), (product or "").strip(), (root.findtext("driver/name") or "")


def list_gpus(conn: LibvirtConnection) -> list[HostGpu]:
    """Karty hosta z węzłem renderowania: najpierw karta pulpitu, potem według nazw węzłów.

    DLACZEGO karta pulpitu pierwsza: maszyny rysują na pierwszej karcie z listy. Druga
    karta może kiedyś trafić do maszyny na wyłączność i wtedy zniknie komputerowi, a jej
    węzeł bywa wcześniejszy (renderD128), gdy jądro znajdzie ją pierwszą.
    """
    main = {"pci_" + re.sub(r"[:.]", "_", g.address) for g in probe.list_gpu_devices() if g.boot_vga}
    ranks = {}
    libvirt = connection._load_libvirt()
    flag = getattr(libvirt, "VIR_CONNECT_LIST_NODE_DEVICES_CAP_DRM", 0)
    gpus = []
    for node in call("Lista kart graficznych", lambda: conn.raw.listAllDevices(flag), quiet=True):
        parsed = parse_render_node(call("Opis karty", node.XMLDesc, quiet=True))
        if parsed is None:
            continue
        dev, stable, parent = parsed
        vendor = product = driver = ""
        if parent:
            try:
                vendor, product, driver = parse_pci_names(
                    call("Opis karty PCI", conn.raw.nodeDeviceLookupByName(parent).XMLDesc,
                         quiet=True))
            except (MachineError, libvirt.libvirtError) as exc:
                log.debug("Nazwa karty %s: %r", parent, exc)
        gpus.append(HostGpu(stable, dev, vendor, product, driver))
        ranks[dev] = (parent not in main, dev)
    return sorted(gpus, key=lambda g: ranks[g.device])


def qemu_binary(conn: LibvirtConnection) -> str:
    """Ścieżka QEMU, którego libvirt użyje dla maszyn x86_64 (q35, KVM)."""
    xml = call("Możliwości QEMU",
               lambda: conn.raw.getDomainCapabilities(None, "x86_64", "q35", "kvm", 0), quiet=True)
    return ET.fromstring(xml).findtext("path") or "qemu-system-x86_64"


def host_support(conn: LibvirtConnection) -> HostSupport:
    """Czy ten komputer da maszynom OpenGL: karta z węzłem renderowania i moduł OpenGL w QEMU."""
    gpus = tuple(list_gpus(conn))
    try:
        binary = qemu_binary(conn)
    except MachineError as exc:
        log.info("Nie znam ścieżki QEMU (%s), sprawdzam domyślne", exc.details)
        binary = "qemu-system-x86_64"
    qemu_gl = probe.VIRTIO_GL_DEVICE in probe.qemu_devices(binary)
    log.info("Akceleracja 3D: karty %s, OpenGL w QEMU: %s",
             [g.label for g in gpus] or "brak", qemu_gl)
    return HostSupport(gpus, qemu_gl)


# --- konfiguracja maszyny --------------------------------------------------------------

def render_node_of(xml: str) -> str:
    """Karta hosta, na której renderuje maszyna (z <gl rendernode>); pusty, gdy wybiera libvirt."""
    root = ET.fromstring(xml)
    gl = root.find("./devices/graphics[@type='egl-headless']/gl")
    if gl is None:
        gl = root.find("./devices/graphics/gl")
    return gl.get("rendernode", "") if gl is not None else ""


def uses_spice_gl(xml: str) -> bool:
    """Czy maszyna ma starsze ustawienie 3D: OpenGL wprost w ekranie SPICE (Kvimo 0.4.1)."""
    gl = ET.fromstring(xml).find("./devices/graphics[@type='spice']/gl")
    return gl is not None and gl.get("enable") == "yes"


def _primary_video(root: ET.Element) -> ET.Element | None:
    models = root.findall("./devices/video/model")
    return next((m for m in models if m.get("primary") == "yes"), models[0] if models else None)


def _spice(root: ET.Element) -> ET.Element | None:
    return root.find("./devices/graphics[@type='spice']")


def _plain_spice(spice: ET.Element) -> None:
    """Ekran SPICE bez OpenGL, tylko dla tego komputera (jak w szablonach Kvimo)."""
    for old in spice.findall("gl"):
        spice.remove(old)
    if not any(el.get("type") == "address" for el in spice.findall("listen")):
        for old in spice.findall("listen"):
            spice.remove(old)
        spice.insert(0, ET.Element("listen", PLAIN_LISTEN))
        spice.set("autoport", "yes")


def _remove_egl_headless(root: ET.Element) -> None:
    devices = root.find("devices")
    if devices is not None:
        for old in devices.findall("graphics[@type='egl-headless']"):
            devices.remove(old)


def with_opengl(xml: str, render_node: str) -> str:
    """XML maszyny z akceleracją OpenGL (VirGL) na wskazanej karcie hosta.

    JAK: karta virtio z 3D, zwykły ekran SPICE i dodatkowy ekran "egl-headless",
    który rysuje na karcie hosta i kopiuje gotowy obraz do SPICE.

    DLACZEGO nie OpenGL wprost w SPICE (<gl enable='yes'>, tak było w 0.4.1):
    sprawdzone na Debianie 13 (QEMU 10.0, libspice-server 0.15.2), że wtedy
    - QEMU przy każdej klatce czeka na potwierdzenie od okna ekranu; przy starcie
      pulpitu z otwartym oknem KDE uznawało kartę za martwą i rysowało programowo
      (czarny obraz),
    - restart systemu w maszynie przy otwartym oknie kończył QEMU awarią
      (spice_qxl_gl_scanout, 4 na 6 prób).
    Z egl-headless: 0 awarii na 3 próby, pulpit zawsze z kartą 3D, glxgears
    szybszy (2500-3300 zamiast 500-1800 klatek/s), a okno ekranu działa jak dla
    zwykłych maszyn (także zdalnie i przez Xwayland). Podglądu ekranu w Kvimo
    (zrzut) to nie przywraca: QEMU dalej odpowiada "no surface".
    """
    register_namespaces(xml)
    root = ET.fromstring(xml)
    model, spice = _primary_video(root), _spice(root)
    if model is None or spice is None:
        raise MachineError(MachineProblem.NOT_SUPPORTED,
                           "Akceleracja 3D wymaga karty graficznej i ekranu SPICE")
    # Karta: virtio z 3D. Maszyna z kartą QXL (np. dodana innym programem) dostaje
    # virtio; Linux ma do niej sterownik w jądrze od lat.
    model.set("type", "virtio")
    for attr in _LEGACY_VIDEO_ATTRS:
        model.attrib.pop(attr, None)
    for old in model.findall("acceleration"):
        model.remove(old)
    ET.SubElement(model, "acceleration", accel3d="yes")
    # Ekran SPICE zwykły (także naprawa starszego ustawienia z OpenGL w SPICE).
    _plain_spice(spice)
    # Rysowanie na karcie hosta: osobny ekran bez okna, zaraz za SPICE.
    _remove_egl_headless(root)
    devices = root.find("devices")
    egl = ET.Element("graphics", type="egl-headless")
    if render_node:   # bez karty: libvirt wybiera sam
        ET.SubElement(egl, "gl", rendernode=render_node)
    devices.insert(list(devices).index(spice) + 1, egl)
    return ET.tostring(root, encoding="unicode")


def without_opengl(xml: str) -> str:
    """XML maszyny ze zwykłą grafiką: bez 3D, ekran jak w szablonach Kvimo."""
    register_namespaces(xml)
    root = ET.fromstring(xml)
    for model in root.findall("./devices/video/model"):
        for old in model.findall("acceleration"):
            model.remove(old)
    _remove_egl_headless(root)
    spice = _spice(root)
    if spice is not None:
        _plain_spice(spice)
    return ET.tostring(root, encoding="unicode")


def with_render_node(xml: str, old: str, new: str) -> str:
    """XML maszyny, w którym rysowanie na karcie `old` przechodzi na kartę `new`."""
    register_namespaces(xml)
    root = ET.fromstring(xml)
    for gl in root.findall("./devices/graphics/gl"):
        if gl.get("rendernode") == old:
            gl.set("rendernode", new)
    return ET.tostring(root, encoding="unicode")


def refresh_render_node(conn: LibvirtConnection, uuid: str) -> str:
    """Wpisuje maszynie z 3D aktualną kartę komputera, gdy zapisanej już nie ma.

    Zwraca nową ścieżkę albo "", gdy nic nie zmieniono. Wołane przed startem maszyny.
    DLACZEGO: stała ścieżka karty (/dev/dri/by-path/pci-0000:0c:00.0-render) zawiera adres
    PCI, a ten przesuwa się po dołożeniu albo wyjęciu innej karty (29.12.2026: 0c -> 0d po
    włożeniu GTX 950). Wtedy żadna maszyna z 3D nie startowała.
    """
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    # SECURE: zapisujemy całą konfigurację, więc nie może zgubić np. hasła ekranu.
    flags = (getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2)
             | getattr(libvirt, "VIR_DOMAIN_XML_SECURE", 1))
    xml = call("Konfiguracja maszyny", lambda: dom.XMLDesc(flags))
    old = render_node_of(xml)
    if not old or Path(old).exists():
        return ""
    gpus = list_gpus(conn)
    if not gpus:
        log.warning("Karty %s już nie ma, a innej do rysowania 3D nie znaleziono", old)
        return ""       # libvirt zgłosi błąd startu, nie wyłączamy 3D po cichu
    new = gpus[0].render_node
    call("Zapis konfiguracji maszyny", lambda: conn.raw.defineXML(with_render_node(xml, old, new)))
    log.info("Karta do 3D w maszynie %s: %s zamiast nieistniejącej %s", uuid, new, old)
    return new


def set_opengl(conn: LibvirtConnection, uuid: str, enabled: bool, render_node: str = "") -> None:
    """Włącza albo wyłącza OpenGL w maszynie. Tylko przy wyłączonej maszynie.

    DLACZEGO tylko wyłączona: karta graficzna i ekran zmieniają się dopiero przy
    starcie, więc przy działającej maszynie okno pokazywałoby stan, który jeszcze
    nie obowiązuje.
    """
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.SHUTOFF}, "Zmiana grafiki")
    xml = call("Konfiguracja maszyny",
               lambda: dom.XMLDesc(getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2)))
    # Nic do zmiany: ten sam stan i (przy 3D) ten sam sposób i ta sama karta.
    # Starsze ustawienie (OpenGL w SPICE) zapisujemy na nowo, to naprawa.
    if has_accel3d(ET.fromstring(xml)) == enabled and (
            not enabled or (not uses_spice_gl(xml) and render_node_of(xml) == render_node)):
        return
    new_xml = with_opengl(xml, render_node) if enabled else without_opengl(xml)
    call("Zapis konfiguracji maszyny", lambda: conn.raw.defineXML(new_xml))
    log.info("Akceleracja 3D w %s: %s%s", uuid, "OpenGL" if enabled else "wyłączona",
             f" ({render_node})" if enabled and render_node else "")


# --- pamięć obrazu karty QXL (maszyny z Windows) -----------------------------------

# 64 MB pamięci obrazu: starcza na 4K (3840x2160x4 B = ok. 33 MB) i szerokie monitory.
# Domyślne 16 MB libvirt mieści tylko ok. 2560x1440, więc Windows nie pokazywał
# rozdzielczości np. 3440x1440 (sprawdzone: QEMU 10.0 przyjmuje te wartości).
QXL_VGAMEM_KIB = 65536
QXL_VRAM_KIB = 65536
QXL_RAM_KIB = 131072


def with_more_video_memory(xml: str) -> str:
    """XML maszyny z kartą QXL powiększoną do 64 MB pamięci obrazu."""
    register_namespaces(xml)
    root = ET.fromstring(xml)
    model = _primary_video(root)
    if model is None or model.get("type") != "qxl":
        raise MachineError(MachineProblem.NOT_SUPPORTED, "Maszyna nie ma karty QXL")
    for attr, value in (("ram", QXL_RAM_KIB), ("vram", QXL_VRAM_KIB), ("vgamem", QXL_VGAMEM_KIB)):
        current = model.get(attr)
        if not (current and current.isdigit() and int(current) >= value):
            model.set(attr, str(value))
    return ET.tostring(root, encoding="unicode")


def needs_virtio_video(details: MachineDetails) -> bool:
    """Czy Windows nie dopasuje obrazu do okna: karta QXL obok oddanej prawdziwej karty.

    DLACZEGO: agent SPICE w Windows (desktop_layout.cpp, consistent_displays) nie zmienia
    rozdzielczości, gdy widzi QXL razem z inną kartą. Z kartą virtio robi to usługa
    vgpusrv z płyty virtio-win (sprawdzone 29.12.2026: Windows 11 z GTX 950).
    """
    return details.is_windows and bool(details.host_cards) and details.video_model == "qxl"


def with_windows_video(xml: str, virtio: bool) -> str:
    """XML maszyny z Windows z wirtualną kartą virtio albo QXL (z pamięcią 64 MB)."""
    register_namespaces(xml)
    root = ET.fromstring(xml)
    model = _primary_video(root)
    if model is None or model.get("type") not in ("qxl", "virtio"):
        raise MachineError(MachineProblem.NOT_SUPPORTED, "Maszyna nie ma karty QXL ani virtio")
    for attr in _LEGACY_VIDEO_ATTRS:
        model.attrib.pop(attr, None)
    model.set("type", "virtio" if virtio else "qxl")
    if not virtio:
        for old in model.findall("acceleration"):    # tylko dla karty virtio
            model.remove(old)
        model.attrib.update(ram=str(QXL_RAM_KIB), vram=str(QXL_VRAM_KIB), vgamem=str(QXL_VGAMEM_KIB))
    return ET.tostring(root, encoding="unicode")


def set_windows_video(conn: LibvirtConnection, uuid: str, virtio: bool) -> None:
    """Zmienia wirtualną kartę maszyny z Windows. Tylko przy wyłączonej maszynie."""
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.SHUTOFF}, "Zmiana karty ekranu")
    xml = call("Konfiguracja maszyny", lambda: dom.XMLDesc(
        getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2) | getattr(libvirt, "VIR_DOMAIN_XML_SECURE", 1)))
    new_xml = with_windows_video(xml, virtio)
    call("Zapis konfiguracji maszyny", lambda: conn.raw.defineXML(new_xml))
    log.info("Karta ekranu w %s: %s", uuid, "virtio" if virtio else "qxl")


# Polecenia dla Windows (PowerShell jako administrator): sterownik karty virtio i usługa
# zmieniająca rozdzielczość, z płyty virtio-win. Usługa musi leżeć na dysku, nie na płycie.
WINDOWS_VIRTIO_VIDEO_STEPS = r"""$cd = (Get-Volume | Where-Object FileSystemLabel -like 'virtio-win*' | Select-Object -First 1).DriveLetter
$sys = if ([Environment]::OSVersion.Version.Build -ge 22000) { 'w11' } else { 'w10' }
$src = "${cd}:\viogpudo\$sys\amd64"
$dst = "$env:ProgramFiles\Virtio-Win\VioGpu"
pnputil /add-driver "$src\viogpudo.inf" /install
New-Item -ItemType Directory -Force $dst | Out-Null
Copy-Item "$src\vgpusrv.exe", "$src\viogpuap.exe" $dst
& "$dst\vgpusrv.exe" -i
"""


def raise_video_memory(conn: LibvirtConnection, uuid: str) -> None:
    """Zwiększa pamięć obrazu karty QXL. Tylko przy wyłączonej maszynie (zmiana sprzętu)."""
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    require_state(dom, {MachineState.SHUTOFF}, "Zmiana pamięci obrazu")
    xml = call("Konfiguracja maszyny",
               lambda: dom.XMLDesc(getattr(libvirt, "VIR_DOMAIN_XML_INACTIVE", 2)))
    new_xml = with_more_video_memory(xml)
    call("Zapis konfiguracji maszyny", lambda: conn.raw.defineXML(new_xml))
    log.info("Pamięć obrazu QXL w %s: %d KiB", uuid, QXL_VGAMEM_KIB)
