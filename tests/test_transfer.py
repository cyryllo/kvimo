"""Import i eksport: pliki dysków, bezpieczny odczyt katalogu, okna.

Na prawdziwym libvirt (11.3, QEMU 10.0) sprawdzone na maszynach kvimo-test-*: Debian po
eksporcie i imporcie startuje, tak samo jego dysk przerobiony na VMDK i zaimportowany.
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest
from PyQt6.QtWidgets import QApplication

from kvimo.core import diskimage, importer
from kvimo.core.builder import HostResources
from kvimo.core.diskimage import DiskImage, ImageError, ImageProblem
from kvimo.core.exporter import MANIFEST, _portable
from kvimo.core.importer import BundleError, ImportSpec
from kvimo.hw.firmware import UefiFirmware
from kvimo.ui.transfer_dialog import (
    ImportBundleDialog, ImportDiskDialog, ImportView, ProgressDialog,
)

GIB = 1024 ** 3
FW = UefiFirmware("/fw/CODE.fd", "/fw/VARS.fd", False, False, "test")
HOST = HostResources(8, 32 * 1024, 100 * GIB)
needs_tool = pytest.mark.skipif(shutil.which("qemu-img") is None, reason="brak qemu-img")


def _img(*args: str) -> None:
    subprocess.run(["qemu-img", *args], check=True, capture_output=True)


def _gpt(esp: bool) -> bytes:
    data = bytearray(1024 * 1024)
    data[446 + 4] = 0xEE
    data[510:512] = b"\x55\xaa"
    data[512:520] = b"EFI PART"
    struct.pack_into("<QII", data, 512 + 72, 2, 128, 128)
    data[1024 + 128:1024 + 144] = diskimage._ESP_GUID if esp else b"\x01" * 16
    return bytes(data)


def test_boot_type() -> None:
    assert diskimage.uefi_from_head(_gpt(True)) is True
    assert diskimage.uefi_from_head(_gpt(False)) is False
    assert diskimage.uefi_from_head(bytes(1024 * 1024)) is None
    mbr = bytearray(1024)
    mbr[510:512], mbr[446 + 4] = b"\x55\xaa", 0x83
    assert diskimage.uefi_from_head(bytes(mbr)) is False
    mbr[446 + 16 + 4] = 0xEF
    assert diskimage.uefi_from_head(bytes(mbr)) is True


@needs_tool
@pytest.mark.parametrize("fmt, ext", [("vdi", "vdi"), ("vmdk", "vmdk"), ("vhdx", "vhdx"),
                                      ("vpc", "vhd"), ("raw", "img")])
def test_inspect_and_convert(tmp_path: Path, fmt: str, ext: str) -> None:
    raw = tmp_path / "zrodlo.raw"
    raw.write_bytes(_gpt(True) + bytes(7 * 1024 * 1024))
    path = str(tmp_path / f"dysk.{ext}")
    _img("convert", "-f", "raw", "-O", fmt, str(raw), path)
    image = diskimage.inspect(path)
    assert image.format == fmt and image.uefi is True and not image.ready
    target, seen = str(tmp_path / "wynik.qcow2"), []
    diskimage.convert(image, target, lambda d, t: seen.append((d, t)))
    result = diskimage.inspect(target)
    assert result.ready and result.uefi is True and result.virtual_size == image.virtual_size
    assert seen and seen[-1][0] == seen[-1][1]
    os.unlink(target)
    with pytest.raises(InterruptedError):
        diskimage.convert(image, target, cancelled=lambda: True)
    assert not os.path.exists(target) and os.path.exists(path)


@needs_tool
def test_refuses_dangerous_and_foreign_files(tmp_path: Path) -> None:
    secret = tmp_path / "sekret.raw"
    secret.write_bytes(b"x" * 1024 * 1024)
    child = str(tmp_path / "dysk.qcow2")
    _img("create", "-f", "qcow2", "-F", "raw", "-b", str(secret), child)
    vmdk = tmp_path / "zly" / "dysk.vmdk"
    vmdk.parent.mkdir()
    vmdk.write_text('# Disk DescriptorFile\nversion=1\nCID=fffffffe\nparentCID=ffffffff\n'
                    'createType="monolithicFlat"\n\nRW 2048 FLAT "../sekret.raw" 0\n')
    text = tmp_path / "notatka.vdi"
    text.write_text("to nie dysk")
    problems = []
    for path in (child, str(vmdk), str(text), str(tmp_path / "brak.vdi")):
        with pytest.raises(ImageError) as caught:
            diskimage.inspect(path)
        problems.append(caught.value.problem)
    assert problems == [ImageProblem.NEEDS_OTHER_FILE, ImageProblem.NEEDS_OTHER_FILE,
                        ImageProblem.UNKNOWN_FORMAT, ImageProblem.UNREADABLE]


@needs_tool
def test_drop_snapshots(tmp_path: Path) -> None:
    path = str(tmp_path / "d.qcow2")
    _img("create", "-f", "qcow2", path, "8M")
    _img("snapshot", "-c", "pierwszy", path)
    _img("snapshot", "-c", "drugi", path)
    assert diskimage.inspect(path).snapshots == ("pierwszy", "drugi")
    diskimage.drop_snapshots(path)
    assert diskimage.inspect(path).ready


def test_missing_tool(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    (tmp_path / "d.vdi").write_bytes(b"x")
    with pytest.raises(ImageError) as caught:
        diskimage.inspect(str(tmp_path / "d.vdi"))
    assert caught.value.problem is ImageProblem.TOOL_MISSING


# --- maszyna z jednego dysku ---------------------------------------------------------

def _image(uefi: bool | None = True, name: str = "Stary-Debian.vdi") -> DiskImage:
    return DiskImage(f"/dom/{name}", "vdi", 40 * GIB, 9 * GIB, uefi)


def _machine(**kw: Any) -> ET.Element:
    spec = ImportSpec(**{"name": "x", "profile": "linux", "vcpus": 2, "memory_gib": 4,
                         "image": _image(), "uefi": True, **kw})
    return ET.fromstring(importer.disk_machine_xml(spec, "/p/x.qcow2", "/p/v.qcow2", FW))


def test_disk_machine_xml() -> None:
    root = _machine()
    buses = [(t.get("dev"), t.get("bus")) for t in root.findall("./devices/disk/target")]
    assert buses == [("sda", "sata"), ("sdb", "sata")]
    assert root.find("./devices/interface/model").get("type") == "e1000e"
    assert root.find("./devices/disk[@device='cdrom']/source") is None
    assert root.findtext("./os/nvram") == "/p/v.qcow2"
    fast = _machine(compatible=False)
    assert fast.find("./devices/disk/target").get("bus") == "virtio"
    bios = _machine(uefi=False, profile="windows10")
    assert bios.find("./os/loader") is None and bios.find("./os/nvram") is None
    assert bios.find("./features/smm") is None


# --- katalog po eksporcie --------------------------------------------------------------

BUNDLE = f"""<domain type='kvm' xmlns:qemu='http://libvirt.org/schemas/domain/qemu/1.0'>
<name>Praca</name><uuid>11111111-2222-3333-4444-555555555555</uuid>
<description>notatka</description>
<metadata><l:libosinfo xmlns:l='{importer.LIBOSINFO_NS}'><l:os id='http://debian.org/debian/13'/></l:libosinfo></metadata>
<memory unit='GiB'>4</memory><vcpu cpuset='0-1'>2</vcpu>
<os><type arch='x86_64' machine='pc-q35-10.0'>hvm</type><loader type='pflash' secure='yes'>/etc/shadow</loader>
<nvram>vars.fd</nvram></os>
<features><acpi/></features>
<devices><emulator>/tmp/zly</emulator>
<disk type='file' device='disk'><driver name='qemu' type='raw'/><source file='disk-1.qcow2'/><target dev='vda' bus='virtio'/></disk>
<disk type='block' device='cdrom'><source dev='/dev/sda'/><target dev='sdb' bus='sata'/></disk>
<filesystem type='mount'><source dir='/'/><target dir='x'/></filesystem>
<hostdev mode='subsystem' type='pci'><source/></hostdev>
<interface type='bridge'><mac address='52:54:00:aa:bb:cc'/><source bridge='br0'/><model type='virtio'/><rom file='/etc/passwd'/></interface>
<serial type='file'><source path='/home/ktos/.bashrc'/><target port='0'/></serial>
<input type='passthrough' bus='virtio'><source evdev='/dev/input/event0'/></input>
<graphics type='vnc' listen='0.0.0.0' passwd='abc'/>
<video><model type='virtio'><acceleration accel3d='yes'/></model></video>
<tpm model='tpm-crb'><backend type='passthrough'><device path='/dev/tpm0'/></backend></tpm>
</devices>
<qemu:commandline><qemu:arg value='-drive'/><qemu:arg value='file=/etc/shadow'/></qemu:commandline>
</domain>"""


def _folder(tmp_path: Path, xml: str = BUNDLE) -> str:
    if not (tmp_path / "disk-1.qcow2").exists():
        _img("create", "-f", "qcow2", str(tmp_path / "disk-1.qcow2"), "8M")
        (tmp_path / "vars.fd").write_bytes(b"x")
    (tmp_path / MANIFEST).write_text(xml, "utf-8")
    return str(tmp_path / MANIFEST)


@needs_tool
def test_bundle_keeps_only_safe_parts(tmp_path: Path) -> None:
    b = importer.read_bundle(_folder(tmp_path))
    assert (b.name, b.vcpus, b.memory_mib, b.uefi, b.secure_boot, b.has_tpm) == (
        "Praca", 2, 4096, True, True, True)
    assert b.skipped == ("filesystem", "hostdev") and b.networks == ("",) and b.nvram is None
    root = importer._clean(b, "Nowa", ["/p/a.qcow2"], "/p/v.qcow2", FW.code, {"default"}, set(), True)
    text = ET.tostring(root, encoding="unicode")
    for bad in ("/etc/", "/tmp/zly", "/dev/sda", "/dev/tpm0", ".bashrc", "evdev", "0.0.0.0", "passwd",
                "hostdev", "filesystem", "commandline", "cpuset", "accel3d", "br0", "rom"):
        assert bad not in text.replace("cdrom", ""), bad
    assert root.findtext("name") == "Nowa" and root.findtext("uuid") == b.uuid
    assert root.find("./devices/disk/driver").get("type") == "qcow2"
    assert root.find("./devices/interface/source").get("network") == "default"
    assert root.find("./devices/interface/mac").get("address") == "52:54:00:aa:bb:cc"
    copy = importer._clean(b, "Kopia", ["/p/a.qcow2"], "/v", FW.code, {"default"}, set(), False)
    assert copy.find("uuid") is None and copy.find("./devices/interface/mac") is None
    busy = importer._clean(b, "K", ["/p/a.qcow2"], "/v", FW.code, set(), {"52:54:00:aa:bb:cc"}, True)
    assert busy.find("./devices/interface/mac") is None


@needs_tool
@pytest.mark.parametrize("old, new", [
    ("disk-1.qcow2", "../disk-1.qcow2"), ("disk-1.qcow2", "/etc/passwd"),
    ("disk-1.qcow2", "link.qcow2"), ("disk-1.qcow2", "brak.qcow2"),
    ("<domain ", "<inne "), ("<memory unit='GiB'>4", "<memory unit='x'>4")])
def test_bundle_refuses(tmp_path: Path, old: str, new: str) -> None:
    (tmp_path / "link.qcow2").symlink_to("/etc/passwd")
    text = BUNDLE.replace(old, new).replace("</domain>", "</inne>" if "inne" in new else "</domain>")
    with pytest.raises(BundleError):
        importer.read_bundle(_folder(tmp_path, text))


def test_export_forgets_host_paths() -> None:
    root = ET.fromstring("<domain><os><nvram template='/usr/x'>v</nvram></os><devices>"
                         "<disk device='disk'><source file='disk-1.qcow2'/><backingStore/></disk>"
                         "<disk device='cdrom'><source file='/a.iso'/></disk></devices></domain>")
    _portable(root)
    text = ET.tostring(root, encoding="unicode")
    assert "/usr/x" not in text and "backingStore" not in text and "a.iso" not in text
    assert "disk-1.qcow2" in text


# --- okna --------------------------------------------------------------------------------

def test_disk_dialog(app: QApplication) -> None:
    d = ImportDiskDialog(None, _image(), ImportView(HOST), {"Stary-Debian"})
    spec = d.spec()
    assert spec.name == "Stary-Debian (2)" and spec.uefi and spec.compatible
    assert spec.profile == "linux" and "debian" in spec.os_id and d.needs_uefi_hint()
    win = ImportDiskDialog(None, _image(False, "Win10.vmdk"), ImportView(HOST), set())
    assert win.spec().profile == "windows10" and not win.spec().uefi and not win.needs_uefi_hint()
    full = ImportDiskDialog(None, _image(), ImportView(HostResources(8, 32768, GIB)), set())
    assert not full.confirm.isEnabled()


@needs_tool
def test_bundle_dialog(app: QApplication, tmp_path: Path) -> None:
    b = importer.read_bundle(_folder(tmp_path))
    free = ImportBundleDialog(None, b, ImportView(HOST, True, frozenset({"default"})), set())
    assert free.same.isChecked() and free.new_name() == "Praca"
    taken = ImportBundleDialog(None, b, ImportView(HOST, False), {"Praca"})
    assert not taken.same.isChecked() and not taken.same.isEnabled()


def test_progress_dialog(app: QApplication) -> None:
    stops: list[int] = []
    d = ProgressDialog(None, "x", lambda: stops.append(1))
    d.show()
    d.show_progress("Wgrywam", 3 * GIB, 6 * GIB)
    assert d.bar.value() == 500 and "3" in d.status.text()
    d.reject()
    assert d.isVisible() and not stops
    d.b_stop.click()
    assert stops == [1] and not d.b_stop.isEnabled()


def test_window_transfer(app: QApplication, monkeypatch: pytest.MonkeyPatch,
                         shown_errors: list[tuple[str, str]]) -> None:
    from kvimo.ui.dialogs import InfoDialog
    from kvimo.ui.main_window import MainWindow

    w = MainWindow(autoconnect=False)
    tasks: list[Any] = []
    infos: list[str] = []
    monkeypatch.setattr(w, "run_task", lambda fn, done=None, err=None: tasks.append((fn, done, err)))
    monkeypatch.setattr(InfoDialog, "exec", lambda self: infos.append(self.windowTitle()) or 1)
    results: list[Any] = []
    w._transfer("u1", "Eksport", lambda report, stop: report("a", 1, 2), results.append, "Błąd")
    assert w._clone_blocks("u1", "start") and w._clone_blocks("u9", "export")
    assert not w._clone_blocks("u9", "start") and len(infos) == 2   # inne maszyny działają dalej
    fn, done, _err = tasks.pop()
    fn()
    done("wynik")
    assert results == ["wynik"] and w._cloning == "" and w._transfer_dialog is None
    w._transfer("u1", "Eksport", lambda *_a: None, results.append, "Błąd")
    tasks.pop()[2](InterruptedError())
    assert not shown_errors and w._cloning == ""               # przerwane przez użytkownika
    w._transfer("u1", "Eksport", lambda *_a: None, results.append, "Błąd")
    tasks.pop()[2](ImageError(ImageProblem.UNREADABLE, "x"))
    assert len(shown_errors) == 1
    w._transfer("import", "Import", lambda *_a: None, results.append, "Błąd")
    stop = w._transfer_stop
    w._drop_connection()
    assert stop.is_set() and w._cloning == "" and w._transfer_dialog is None
    w._quitting = True
    w.close()
