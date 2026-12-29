"""Akceleracja 3D: XML maszyny, karty hosta i sprawdzenie QEMU."""

from __future__ import annotations

import shutil
import subprocess
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from pathlib import Path

import pytest

from kvimo.core import gpu, machines
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineDetails, MachineInfo, MachineState
from kvimo.core.builder import MachineSpec, render_xml
from kvimo.hw import probe
from kvimo.hw.firmware import UefiFirmware

FW = UefiFirmware("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd",
                  secure_boot=False, requires_smm=False, description="test")
NODE = "/dev/dri/by-path/pci-0000:0c:00.0-render"


def _linux_xml() -> str:
    spec = MachineSpec("Debian", "linux", "/iso/x.iso", vcpus=2, memory_gib=4, disk_gib=20,
                       lock_memory=False)
    return render_xml(spec, disk="/pool/d.qcow2", iso="/iso/x.iso", nvram="/pool/n.qcow2",
                      firmware=FW)


def _validate(tmp_path: Path, xml: str) -> None:
    validator = shutil.which("virt-xml-validate")
    if validator is None:
        pytest.skip("brak virt-xml-validate (pakiet libvirt-clients)")
    f = tmp_path / "domain.xml"
    f.write_text(xml, encoding="utf-8")
    result = subprocess.run([validator, str(f), "domain"], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_opengl_on_and_off(tmp_path: Path) -> None:
    plain = _linux_xml()
    assert not machines.parse_domain_xml(plain).accel3d

    xml = gpu.with_opengl(plain, NODE)
    _validate(tmp_path, xml)
    root = ET.fromstring(xml)
    assert machines.parse_domain_xml(xml).accel3d
    # Rysowanie na karcie hosta: osobny ekran egl-headless ze wskazaną kartą.
    egl = root.find("./devices/graphics[@type='egl-headless']")
    assert egl.find("gl").attrib == {"rendernode": NODE}
    # Okno ekranu: zwykły SPICE, bez OpenGL (stąd brak awarii i czarnego ekranu).
    spice = root.find("./devices/graphics[@type='spice']")
    assert spice.find("gl") is None
    assert spice.find("listen").attrib == gpu.PLAIN_LISTEN
    assert not gpu.uses_spice_gl(xml)
    assert gpu.render_node_of(xml) == NODE
    assert "libosinfo:os" in xml                     # metadane z tym samym przedrostkiem
    again = gpu.with_opengl(xml, NODE)               # drugie włączenie nie dubluje
    assert again.count("<acceleration") == 1 and again.count("egl-headless") == 1

    off = gpu.without_opengl(xml)
    _validate(tmp_path, off)
    root = ET.fromstring(off)
    assert not machines.parse_domain_xml(off).accel3d
    assert root.find("./devices/graphics[@type='egl-headless']") is None
    assert root.find("./devices/graphics[@type='spice']/listen").attrib == gpu.PLAIN_LISTEN


# Starsze ustawienie 3D z Kvimo 0.4.1: OpenGL wprost w SPICE (listen none).
OLD_SPICE_GL = ("<domain type='kvm'><name>x</name><devices>"
                "<graphics type='spice'><listen type='none'/>"
                f"<gl enable='yes' rendernode='{NODE}'/></graphics>"
                "<video><model type='virtio' heads='1' primary='yes'>"
                "<acceleration accel3d='yes'/></model></video></devices></domain>")


def test_old_spice_gl_is_repaired(tmp_path: Path) -> None:
    assert gpu.uses_spice_gl(OLD_SPICE_GL)
    assert gpu.render_node_of(OLD_SPICE_GL) == NODE
    new = gpu.with_opengl(OLD_SPICE_GL, NODE)
    root = ET.fromstring(new)
    assert not gpu.uses_spice_gl(new)
    spice = root.find("./devices/graphics[@type='spice']")
    assert spice.find("listen").attrib == gpu.PLAIN_LISTEN and spice.get("autoport") == "yes"
    assert root.find("./devices/graphics[@type='egl-headless']/gl").get("rendernode") == NODE
    # Wyłączenie starszego ustawienia też zostawia czysty ekran.
    off = ET.fromstring(gpu.without_opengl(OLD_SPICE_GL))
    assert off.find("./devices/graphics[@type='spice']/gl") is None


def test_opengl_turns_qxl_into_virtio() -> None:
    xml = ("<domain type='kvm'><name>x</name><devices>"
           "<graphics type='spice' port='5900' autoport='no'><listen type='address' address='0.0.0.0'/></graphics>"
           "<video><model type='qxl' ram='65536' vram='65536' vgamem='16384' heads='1' primary='yes'/></video>"
           "</devices></domain>")
    root = ET.fromstring(gpu.with_opengl(xml, ""))
    model = root.find("./devices/video/model")
    assert model.get("type") == "virtio" and model.get("vram") is None and model.get("heads") == "1"
    egl = root.find("./devices/graphics[@type='egl-headless']")
    assert egl is not None and egl.find("gl") is None      # bez karty: wybiera libvirt
    # Istniejący adres ekranu (tu: z sieci) zostaje; Kvimo go nie zmienia.
    assert root.find("./devices/graphics[@type='spice']/listen").get("address") == "0.0.0.0"


def test_opengl_needs_spice() -> None:
    xml = ("<domain type='kvm'><name>x</name><devices><graphics type='vnc'/>"
           "<video><model type='virtio'/></video></devices></domain>")
    with pytest.raises(machines.MachineError) as err:
        gpu.with_opengl(xml, NODE)
    assert err.value.problem is machines.MachineProblem.NOT_SUPPORTED


DRM = """<device><name>drm_renderD128</name>
  <devnode type='dev'>/dev/dri/renderD128</devnode>
  <devnode type='link'>/dev/dri/by-path/pci-0000:0c:00.0-render</devnode>
  <parent>pci_0000_0c_00_0</parent>
  <capability type='drm'><type>render</type></capability></device>"""
CARD = DRM.replace("renderD128", "card0").replace("<type>render</type>", "<type>primary</type>")
PCI = """<device><name>pci_0000_0c_00_0</name><driver><name>amdgpu</name></driver>
  <capability type='pci'><product id='0x15bf'>Phoenix1</product>
  <vendor id='0x1002'>Advanced Micro Devices, Inc. [AMD/ATI]</vendor></capability></device>"""


def test_parse_host_devices() -> None:
    assert gpu.parse_render_node(DRM) == ("/dev/dri/renderD128", NODE, "pci_0000_0c_00_0")
    assert gpu.parse_render_node(CARD) is None
    vendor, product, driver = gpu.parse_pci_names(PCI)
    assert (product, driver) == ("Phoenix1", "amdgpu")
    assert gpu.HostGpu(NODE, "/dev/dri/renderD128", vendor, product, driver).label == "AMD Phoenix1"
    assert gpu.short_vendor("Intel Corporation") == "Intel"
    assert gpu.short_vendor("NVIDIA Corporation") == "NVIDIA"


def test_host_support() -> None:
    card = gpu.HostGpu(NODE, "/dev/dri/renderD128", "AMD", "X", "amdgpu")
    assert gpu.HostSupport((card,), True).opengl
    assert not gpu.HostSupport((card,), False).opengl      # brak modułu OpenGL w QEMU
    assert not gpu.HostSupport((), True).opengl            # brak karty
    assert gpu.HostSupport((), True).gpu is None


def test_qemu_devices(tmp_path: Path) -> None:
    fake = tmp_path / "qemu"
    fake.write_text('#!/bin/sh\necho \'name "virtio-vga", bus PCI\'\n'
                    'echo \'name "virtio-vga-gl", bus PCI\'\n')
    fake.chmod(0o755)
    assert probe.qemu_devices(str(fake)) == {"virtio-vga", "virtio-vga-gl"}
    assert probe.qemu_devices(str(tmp_path / "brak")) == frozenset()


@pytest.fixture
def conn() -> Iterator[LibvirtConnection]:
    with LibvirtConnection.open("test:///default") as c:
        yield c


def test_set_opengl_on_test_driver(conn: LibvirtConnection) -> None:
    raw = conn.raw
    dom = raw.defineXML("<domain type='test'><name>kvimo-test-3d</name><memory unit='MiB'>256</memory>"
                        "<os><type>hvm</type></os><devices><graphics type='spice' autoport='yes'>"
                        "<listen type='address' address='127.0.0.1'/></graphics>"
                        "<video><model type='virtio' heads='1' primary='yes'/></video></devices></domain>")
    uuid = dom.UUIDString()
    try:
        gpu.set_opengl(conn, uuid, True, NODE)
        assert machines.get_details(conn, uuid).accel3d
        gpu.set_opengl(conn, uuid, False)
        assert not machines.get_details(conn, uuid).accel3d
        dom.create()
        with pytest.raises(machines.MachineError) as err:   # działająca: najpierw wyłącz
            gpu.set_opengl(conn, uuid, True, NODE)
        assert err.value.problem is machines.MachineProblem.WRONG_STATE
    finally:
        if dom.isActive():
            dom.destroy()
        dom.undefine()


# --- okienka ----------------------------------------------------------------------

libvirt = pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")


def test_start_repairs_moved_card(conn: LibvirtConnection, tmp_path: Path,
                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """Po dołożeniu karty adres karty pulpitu się przesuwa: start wpisuje maszynie nowy."""
    here = tmp_path / "pci-0000:0d:00.0-render"
    here.touch()
    gone = str(tmp_path / "pci-0000:0c:00.0-render")
    dom = conn.raw.defineXML(
        "<domain type='test'><name>kvimo-test-karta</name><memory unit='MiB'>512</memory>"
        "<os><type>hvm</type></os><devices><graphics type='spice' autoport='yes' passwd='tajne'/>"
        f"<graphics type='egl-headless'><gl rendernode='{gone}'/></graphics></devices></domain>")
    uuid = dom.UUIDString()
    saved = lambda: conn.raw.lookupByUUIDString(uuid).XMLDesc(  # noqa: E731
        libvirt.VIR_DOMAIN_XML_INACTIVE | libvirt.VIR_DOMAIN_XML_SECURE)
    try:
        # Brak karty na komputerze: zapis zostaje, 3D nie znika po cichu.
        monkeypatch.setattr(gpu, "list_gpus", lambda c: [])
        assert gpu.refresh_render_node(conn, uuid) == "" and gpu.render_node_of(saved()) == gone
        monkeypatch.setattr(gpu, "list_gpus",
                            lambda c: [gpu.HostGpu(str(here), "/dev/dri/renderD128", "AMD", "x", "amdgpu")])
        machines.start(conn, uuid)
        assert gpu.render_node_of(saved()) == str(here)
        assert "tajne" in saved()                               # reszta zapisu bez strat
        assert gpu.refresh_render_node(conn, uuid) == ""         # karta jest: bez zmian
    finally:
        dom = conn.raw.lookupByUUIDString(uuid)
        if dom.isActive():
            dom.destroy()
        dom.undefine()


def test_desktop_card_is_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """Karta pulpitu przed dodatkową, także gdy dodatkowa ma wcześniejszy węzeł."""
    from types import SimpleNamespace as NS

    def drm(dev: str, pci: str) -> NS:
        return NS(XMLDesc=lambda: f"<device><devnode type='dev'>/dev/dri/{dev}</devnode>"
                                  f"<parent>{pci}</parent><capability type='drm'><type>render</type>"
                                  "</capability></device>")
    raw = NS(listAllDevices=lambda f: [drm("renderD128", "pci_0000_01_00_0"),
                                       drm("renderD129", "pci_0000_0d_00_0")],
             nodeDeviceLookupByName=lambda n: NS(XMLDesc=lambda: "<device/>"))
    monkeypatch.setattr(probe, "list_gpu_devices", lambda: [
        NS(address="0000:01:00.0", boot_vga=False), NS(address="0000:0d:00.0", boot_vga=True)])
    assert [g.device for g in gpu.list_gpus(NS(raw=raw))] == ["/dev/dri/renderD129", "/dev/dri/renderD128"]


def _details(state: MachineState, accel3d: bool, windows: bool = False) -> MachineDetails:
    os_id = "http://microsoft.com/win/11" if windows else "http://debian.org/debian/13"
    return MachineDetails(MachineInfo("u", "Debian", state, 2, 4096), (), (), True, False, os_id,
                          graphics=("spice",), accel3d=accel3d)


CARD_OK = gpu.HostGpu(NODE, "/dev/dri/renderD128", "Advanced Micro Devices, Inc. [AMD/ATI]",
                      "Phoenix1", "amdgpu")


def test_graphics_card_states(app) -> None:  # noqa: ANN001
    from kvimo.ui.graphics_card import GraphicsCard

    card = GraphicsCard()
    ok = gpu.HostSupport((CARD_OK,), True)
    card.set_state(_details(MachineState.SHUTOFF, False), ok)
    assert card.change.isEnabled() and not card.pill.isVisibleTo(card)
    assert "AMD Phoenix1" in card.note.text()

    card.set_state(_details(MachineState.RUNNING, True), ok)
    assert card.pill.text() and not card.change.isEnabled()
    assert "Wyłącz maszynę" in card.note.text()

    card.set_state(_details(MachineState.SHUTOFF, False), gpu.HostSupport((CARD_OK,), False))
    assert "qemu-system-modules-opengl" in card.note.text()

    card.set_state(_details(MachineState.SHUTOFF, False, windows=True), ok)
    assert not card.change.isVisibleTo(card)


def test_graphics_dialog(app) -> None:  # noqa: ANN001
    from kvimo.ui.graphics_card import GraphicsModeDialog

    ok = gpu.HostSupport((CARD_OK,), True)
    dialog = GraphicsModeDialog(None, "Debian", False, ok)
    assert not dialog.opengl() and dialog.opengl_choice.isEnabled()
    dialog.opengl_choice.click()
    assert dialog.opengl()
    # Bez modułu OpenGL wyboru nie ma, chyba że maszyna już ma 3D (wtedy da się wyłączyć).
    assert not GraphicsModeDialog(None, "D", False, gpu.HostSupport((), True)).opengl_choice.isEnabled()
    on = GraphicsModeDialog(None, "D", True, gpu.HostSupport((), True))
    assert on.opengl() and on.opengl_choice.isEnabled()


def test_crash_banner_mentions_old_3d(app) -> None:  # noqa: ANN001
    from dataclasses import replace
    from kvimo.ui.main_window import MainWindow

    w = MainWindow(autoconnect=False)
    info = MachineInfo("u3d", "Debian", MachineState.SHUTOFF, 2, 4096)
    w.details.set_info(info)
    w._show_crash(info)
    plain = w.details.info_banner.text()
    assert "awaryjnie" in plain and "3D" not in plain
    # Obecne 3D (egl-headless) nie ma tej awarii, więc bez wzmianki o 3D.
    w._details_cache["u3d"] = _details(MachineState.SHUTOFF, True)
    w._show_crash(info)
    assert "3D" not in w.details.info_banner.text()
    # Starsze ustawienie (OpenGL w SPICE): wyjaśnienie z 3D.
    w._details_cache["u3d"] = replace(_details(MachineState.SHUTOFF, True), spice_gl=True)
    w._show_crash(info)
    assert "3D" in w.details.info_banner.text()
    assert w.details.info_banner.isVisibleTo(w.details)


def test_graphics_card_old_setting(app) -> None:  # noqa: ANN001
    from dataclasses import replace
    from kvimo.ui.graphics_card import GraphicsCard

    card = GraphicsCard()
    ok = gpu.HostSupport((CARD_OK,), True)
    card.set_state(replace(_details(MachineState.SHUTOFF, True), spice_gl=True), ok)
    assert card.pill.property("kind") == "warn" and "Zmień tryb" in card.note.text()
    card.set_state(_details(MachineState.SHUTOFF, True), ok)
    assert card.pill.property("kind") == "ok" and "Zmień tryb" not in card.note.text()


# --- pamięć obrazu karty QXL (Windows) -----------------------------------------------

QXL_DEFAULT = ("<domain type='kvm'><name>w</name><devices>"
               "<video><model type='qxl' ram='65536' vram='65536' vgamem='16384' heads='1' "
               "primary='yes'/></video></devices></domain>")


def test_qxl_video_memory() -> None:
    assert machines.parse_domain_xml(QXL_DEFAULT).vgamem_kib == 16384
    assert machines.parse_domain_xml(QXL_DEFAULT).video_model == "qxl"
    # Bez atrybutu vgamem libvirt daje 16 MB.
    bare = QXL_DEFAULT.replace(" vgamem='16384'", "")
    assert machines.parse_domain_xml(bare).vgamem_kib == 16384
    model = ET.fromstring(gpu.with_more_video_memory(QXL_DEFAULT)).find("./devices/video/model")
    assert (model.get("vgamem"), model.get("vram"), model.get("ram")) == ("65536", "65536", "131072")
    with pytest.raises(machines.MachineError):          # karta virtio: nie dotyczy
        gpu.with_more_video_memory(_linux_xml())


def test_windows_template_has_64mb_video_memory() -> None:
    spec = MachineSpec("W", "windows11", "/iso/w.iso", vcpus=4, memory_gib=8, disk_gib=80,
                       lock_memory=False)
    fw = UefiFirmware("/usr/share/OVMF/OVMF_CODE_4M.ms.fd", "/usr/share/OVMF/OVMF_VARS_4M.ms.fd",
                      secure_boot=True, requires_smm=True, description="test")
    xml = render_xml(spec, disk="/p/d.qcow2", iso="/iso/w.iso", nvram="/p/n.qcow2", firmware=fw)
    assert machines.parse_domain_xml(xml).vgamem_kib == gpu.QXL_VGAMEM_KIB


def test_graphics_card_offers_more_video_memory(app) -> None:  # noqa: ANN001
    from dataclasses import replace
    from kvimo.ui.graphics_card import GraphicsCard

    card = GraphicsCard()
    win = replace(_details(MachineState.SHUTOFF, False, windows=True), video_model="qxl",
                  vgamem_kib=16384)
    card.set_state(win, gpu.HostSupport((CARD_OK,), True))
    assert card.more_memory.isVisibleTo(card) and card.more_memory.isEnabled()
    assert "16 MB" in card.note.text()
    card.set_state(replace(win, vgamem_kib=65536), gpu.HostSupport((CARD_OK,), True))
    assert not card.more_memory.isVisibleTo(card)


# --- karta ekranu virtio dla Windows z oddaną kartą -------------------------------------

def test_windows_video_there_and_back() -> None:
    virtio = gpu.with_windows_video(QXL_DEFAULT, True)
    model = ET.fromstring(virtio).find("./devices/video/model")
    assert model.attrib == {"type": "virtio", "heads": "1", "primary": "yes"}
    back = machines.parse_domain_xml(gpu.with_windows_video(virtio, False))
    assert (back.video_model, back.vgamem_kib) == ("qxl", gpu.QXL_VGAMEM_KIB)
    with pytest.raises(machines.MachineError):
        gpu.with_windows_video("<domain><devices><video><model type='vga'/></video></devices></domain>", True)


def test_windows_steps_have_plain_paths() -> None:
    steps = gpu.WINDOWS_VIRTIO_VIDEO_STEPS
    assert "\\\\" not in steps and "\\viogpudo\\$sys\\amd64" in steps and "vgpusrv.exe" in steps


def test_graphics_card_offers_virtio_only_with_own_card(app) -> None:  # noqa: ANN001
    from dataclasses import replace
    from kvimo.ui.graphics_card import GraphicsCard

    card, asked = GraphicsCard(), []
    card.video_model_requested.connect(asked.append)
    ok = gpu.HostSupport((CARD_OK,), True)
    win = replace(_details(MachineState.SHUTOFF, False, windows=True), video_model="qxl",
                  vgamem_kib=65536)
    card.set_state(win, ok)                                    # bez własnej karty QXL wystarcza
    assert not card.video_model.isVisibleTo(card)
    card.set_state(replace(win, host_cards=("GTX 950",)), ok)
    assert card.video_model.isVisibleTo(card) and "nie dopasuje" in card.note.text()
    card.video_model.click()
    card.set_state(replace(win, video_model="virtio", vgamem_kib=None), ok)
    assert "QXL" in card.video_model.text()
    card.video_model.click()
    assert asked == [True, False]
    card.set_state(_details(MachineState.SHUTOFF, False), ok)  # Linux
    assert not card.video_model.isVisibleTo(card)


def test_window_changes_windows_video(app, conn: LibvirtConnection,  # noqa: ANN001
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    from kvimo.ui.dialogs import InfoDialog
    from kvimo.ui.main_window import MainWindow

    dom = conn.raw.defineXML(QXL_DEFAULT.replace("type='kvm'", "type='test'").replace(
        "<name>w</name>", "<name>kvimo-test-ekran</name><memory>65536</memory><os><type>hvm</type></os>"))
    try:
        w = MainWindow(autoconnect=False)
        w._connection = conn
        w.details.info = machines.get_machine(conn, dom.UUIDString())
        monkeypatch.setattr(w, "run_task", lambda fn, done=None, err=None: fn())
        monkeypatch.setattr(InfoDialog, "exec", lambda self: InfoDialog.DialogCode.Rejected)
        w.details.graphics_card.video_model_requested.emit(True)
        assert "qxl" in dom.XMLDesc(2)                         # anulowane: bez zmian
        monkeypatch.setattr(InfoDialog, "exec", lambda self: InfoDialog.DialogCode.Accepted)
        w.details.graphics_card.video_model_requested.emit(True)
        assert machines.parse_domain_xml(dom.XMLDesc(2)).video_model == "virtio"
    finally:
        dom.undefine()
