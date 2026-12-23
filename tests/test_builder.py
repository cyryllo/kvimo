"""Testy kreatora po stronie core: limity, nazwy, XML z szablonów, sprzątanie po błędzie."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from kvimo.core import builder, machines, storage
from kvimo.core.builder import (
    PROFILES, HostResources, MachineSpec, NameProblem, Zone, name_problem, resource_limits,
)
from kvimo.core.machines import MachineError
from kvimo.hw.firmware import UefiFirmware

GIB = 1024 ** 3
# Host z makiety: 12 rdzeni, 32 GB pamięci, 410 GB wolnego miejsca.
MOCKUP_HOST = HostResources(cpus=12, memory_mib=32 * 1024, free_disk_bytes=410 * GIB)


def test_limits_match_mockup() -> None:
    lim = resource_limits(MOCKUP_HOST, PROFILES["windows11"])
    # Procesor: 1..12, najwyżej 10 (2 dla hosta), zielone do 6.
    assert lim.cpu.values == tuple(range(1, 13))
    assert (lim.cpu.min_allowed, lim.cpu.max_allowed, lim.cpu.safe_max) == (2, 10, 6)
    assert lim.cpu.zone(11) is Zone.BLOCKED and lim.cpu.zone(8) is Zone.WARN
    assert lim.cpu.zone(1) is Zone.BLOCKED   # poniżej minimum Windows 11
    # Pamięć: 4..32 co 4, najwyżej 28 (4 GB dla hosta), najmniej 4 (Windows 11).
    assert lim.ram.values == (4, 8, 12, 16, 20, 24, 28, 32)
    assert (lim.ram.min_allowed, lim.ram.max_allowed, lim.ram.safe_max) == (4, 28, 16)
    # Dysk: 500 GB zablokowane (410 wolne), 20 i 40 poniżej minimum Windows 11 (64).
    assert lim.disk.max_allowed == 320 and lim.disk.min_allowed == 80
    assert lim.disk.zone(500) is Zone.BLOCKED and lim.disk.zone(40) is Zone.BLOCKED
    # Propozycja jak w makiecie: 4 rdzenie, 8 GB, 80 GB.
    assert (lim.cpu.default, lim.ram.default, lim.disk.default) == (4, 8, 80)


def test_limits_on_small_host() -> None:
    small = HostResources(cpus=2, memory_mib=6 * 1024, free_disk_bytes=30 * GIB)
    lim = resource_limits(small, PROFILES["windows11"])
    assert not lim.ram.possible        # 6 GB - 4 dla hosta < 4 GB dla Windows 11
    assert not lim.disk.possible       # 30 GB wolne < 64 GB
    linux = resource_limits(small, PROFILES["linux"])
    assert linux.cpu.default == 1      # 2 rdzenie - 2 rezerwy, ale co najmniej 1
    assert linux.disk.default == 20


def test_iso_copy_space_is_reserved() -> None:
    host = HostResources(cpus=8, memory_mib=16 * 1024, free_disk_bytes=45 * GIB)
    assert resource_limits(host, PROFILES["linux"]).disk.max_allowed == 40
    assert resource_limits(host, PROFILES["linux"], extra_disk_bytes=6 * GIB).disk.max_allowed == 20


@pytest.mark.parametrize(("name", "expected"), [
    ("Debian 13", None),
    ("  ", NameProblem.EMPTY),
    ("a" * 51, NameProblem.TOO_LONG),
    ("a/b", NameProblem.BAD_CHARS),
    ("windows 11", NameProblem.TAKEN),
])
def test_name_problem(name: str, expected: NameProblem | None) -> None:
    assert name_problem(name, {"Windows 11"}) is expected


def test_unique_name() -> None:
    assert builder.unique_name("Debian", set()) == "Debian"
    assert builder.unique_name("Debian", {"debian", "Debian (2)"}) == "Debian (3)"


FW_SB = UefiFirmware("/usr/share/OVMF/OVMF_CODE_4M.ms.fd", "/usr/share/OVMF/OVMF_VARS_4M.ms.fd",
                     secure_boot=True, requires_smm=True, description="test")
FW = UefiFirmware("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd",
                  secure_boot=False, requires_smm=False, description="test")


def _render(profile: str, lock: bool, name: str = "Test <&> 'maszyna'") -> str:
    spec = MachineSpec(name, profile, "/iso/x.iso", vcpus=4, memory_gib=8, disk_gib=80,
                       lock_memory=lock)
    return builder.render_xml(spec, disk="/pool/d.qcow2", iso="/iso/x.iso",
                              nvram="/pool/d_VARS.qcow2", firmware=FW_SB if profile != "linux" else FW)


@pytest.mark.parametrize("profile", list(PROFILES))
@pytest.mark.parametrize("lock", [False, True])
def test_rendered_xml_is_valid(tmp_path: Path, profile: str, lock: bool) -> None:
    validator = shutil.which("virt-xml-validate")
    if validator is None:
        pytest.skip("brak virt-xml-validate (pakiet libvirt-clients)")
    xml = _render(profile, lock)
    f = tmp_path / "domain.xml"
    f.write_text(xml, encoding="utf-8")
    result = subprocess.run([validator, str(f), "domain"], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_rendered_xml_content() -> None:
    import xml.etree.ElementTree as ET
    win = ET.fromstring(_render("windows11", lock=True))
    assert win.findtext("name") == "Test <&> 'maszyna'"
    assert win.find("./devices/tpm/backend").get("version") == "2.0"
    assert win.find("./os/loader").get("secure") == "yes"
    assert win.find("./os/nvram").get("format") == "qcow2"
    assert win.find("./features/smm").get("state") == "on"
    assert win.find("./memoryBacking/locked") is not None
    assert win.find("./devices/disk/target").get("bus") == "sata"
    parsed = machines.parse_domain_xml(_render("windows11", lock=False))
    assert parsed.os_id == "http://microsoft.com/win/11" and parsed.uefi
    assert not parsed.memory_locked
    linux = ET.fromstring(_render("linux", lock=False))
    assert linux.find("./devices/tpm") is None
    assert linux.find("./features/smm") is None
    assert linux.find("./devices/memballoon").get("freePageReporting") == "on"
    names = {c.find("target").get("name") for c in linux.findall("./devices/channel")}
    assert names == {"com.redhat.spice.0", "org.qemu.guest_agent.0"}


def test_linux_with_tpm_and_secure_boot(tmp_path: Path) -> None:
    spec = MachineSpec("L", "linux", "/iso/x.iso", 2, 4, 20, False, tpm=True, secure_boot=True)
    xml = builder.render_xml(spec, disk="/p/d.qcow2", iso="/iso/x.iso", nvram="/p/v.qcow2",
                             firmware=FW_SB)
    parsed = machines.parse_domain_xml(xml)
    assert parsed.tpm and parsed.secure_boot
    assert "<smm state='on'/>" in xml   # OVMF z Secure Boot bez SMM nie wystartuje
    plain = machines.parse_domain_xml(_render("linux", False))
    assert not plain.tpm and not plain.secure_boot
    validator = shutil.which("virt-xml-validate")
    if validator is not None:
        f = tmp_path / "domain.xml"
        f.write_text(xml, encoding="utf-8")
        result = subprocess.run([validator, str(f), "domain"], capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("chosen", [False, True])
def test_secure_boot_choice_picks_firmware(monkeypatch: pytest.MonkeyPatch, chosen: bool) -> None:
    asked: list[bool] = []
    monkeypatch.setattr(builder, "find_uefi", lambda sb: asked.append(sb))
    spec = MachineSpec("L", "linux", "/iso/x.iso", 2, 4, 20, False, secure_boot=chosen)
    with pytest.raises(machines.MachineError):   # None: brak firmware, dalej nie idziemy
        builder.create_machine(None, spec)
    assert asked == [chosen]


# --- sterownik testowy: sprzątanie po nieudanym zapisie -----------------------

libvirt = pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")
TEST_POOL = "default-pool"


@pytest.fixture
def conn() -> Iterator:
    from kvimo.core.connection import LibvirtConnection
    with LibvirtConnection.open("test:///default") as c:
        yield c


@pytest.fixture
def fake_nvram(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Sterownik testowy nie umie wgrywać plików; NVRAM udajemy zwykłym dyskiem."""
    paths: list[str] = []

    def make(c, name, template, pool_name):  # noqa: ANN001, ANN202
        path = storage.create_disk(c, f"{name}-nvram", 1, pool_name=pool_name)
        paths.append(path)
        return path

    monkeypatch.setattr(storage, "create_nvram", make)
    monkeypatch.setattr(builder, "iso_needs_copy", lambda path: False)
    return paths


def _volumes(conn) -> set[str]:  # noqa: ANN001
    return {v.name() for v in conn.raw.storagePoolLookupByName(TEST_POOL).listAllVolumes(0)}


def test_create_machine(conn, fake_nvram: list[str], tmp_path: Path) -> None:  # noqa: ANN001
    iso = tmp_path / "x.iso"
    iso.write_bytes(b"x")
    stages: list[builder.Stage] = []
    spec = MachineSpec("kvimo-test-build-ok", "windows11", str(iso), 2, 4, 80, True)
    uuid = builder.create_machine(conn, spec, progress=lambda st, d, t: stages.append(st),
                                  pool_name=TEST_POOL)
    try:
        details = machines.get_details(conn, uuid)
        assert details.info.name == "kvimo-test-build-ok"
        assert details.info.vcpus == 2 and details.info.memory_mib == 4096
        assert details.memory_locked and details.uefi
        assert details.os_id == "http://microsoft.com/win/11"
        assert [d.path for d in details.disks] == [
            conn.raw.storagePoolLookupByName(TEST_POOL).storageVolLookupByName(
                "kvimo-test-build-ok.qcow2").path(), str(iso)]
        assert stages == [builder.Stage.DISK, builder.Stage.FIRMWARE, builder.Stage.DEFINE]
    finally:
        machines.delete(conn, uuid)
        for path in [d for d in (conn.raw.storagePoolLookupByName(TEST_POOL)
                                 .storageVolLookupByName("kvimo-test-build-ok.qcow2").path(),
                                 *fake_nvram)]:
            storage.delete_disk(conn, path)


def test_failed_define_cleans_up(conn, fake_nvram: list[str], monkeypatch: pytest.MonkeyPatch,  # noqa: ANN001
                                 tmp_path: Path) -> None:
    iso = tmp_path / "x.iso"
    iso.write_bytes(b"x")
    monkeypatch.setattr(builder, "render_xml", lambda *a, **k: "<domain>zepsuty")
    spec = MachineSpec("kvimo-test-build", "linux", str(iso), 1, 4, 20, False)
    with pytest.raises(MachineError):
        builder.create_machine(conn, spec, pool_name=TEST_POOL)
    names = _volumes(conn)
    assert "kvimo-test-build.qcow2" not in names
    assert fake_nvram and Path(fake_nvram[0]).name not in names


@pytest.mark.parametrize(("filename", "expected"), [
    ("debian-13.2.0-amd64-netinst.iso", ("Debian 13", "linux")),
    ("ubuntu-24.04.3-desktop-amd64.iso", ("Ubuntu 24.04", "linux")),
    ("Fedora-Workstation-Live-x86_64-43-1.6.iso", ("Fedora 43", "linux")),
    ("Win11_24H2_Polish_x64.iso", ("Windows 11", "windows11")),
    ("/home/x/Pobrane/Win10_22H2_English_x64v1.iso", ("Windows 10", "windows10")),
    ("proxmox-ve_9.3-1.iso", ("Proxmox VE 9.3", "linux")),
    ("proxmox-backup-server_4.0-1.iso", ("Proxmox Backup Server 4.0", "linux")),
    ("kubuntu-24.04.3-desktop-amd64.iso", ("Kubuntu 24.04", "linux")),
    ("xubuntu-24.04-desktop-amd64.iso", ("Xubuntu 24.04", "linux")),
    ("linuxmint-22.2-cinnamon-64bit.iso", ("Linux Mint 22.2", "linux")),
    ("pop-os_24.04_amd64_intel_7.iso", ("Pop!_OS 24.04", "linux")),
    ("Zorin-OS-17.3-Core-64-bit.iso", ("Zorin OS 17.3", "linux")),
    ("Rocky-10.0-x86_64-minimal.iso", ("Rocky Linux 10.0", "linux")),
    ("AlmaLinux-10.0-x86_64-dvd.iso", ("AlmaLinux 10.0", "linux")),
    ("CentOS-Stream-10-latest-x86_64-dvd1.iso", ("CentOS Stream 10", "linux")),
    ("kali-linux-2025.3-installer-amd64.iso", ("Kali Linux 2025.3", "linux")),
    ("nixos-graphical-25.05.806273.650e572363c0-x86_64-linux.iso", ("NixOS 25.05", "linux")),
    ("archlinux-2025.12.01-x86_64.iso", ("Arch Linux", "linux")),
    ("manjaro-kde-25.0.10-250827-linux612.iso", ("Manjaro", "linux")),
    ("cos-innego.iso", None),
])
def test_guess_from_iso(filename: str, expected: tuple[str, str] | None) -> None:
    assert builder.guess_from_iso(filename) == expected


def test_find_virtio_win_picks_newest(tmp_path: Path) -> None:
    for name in ("virtio-win-0.1.248.iso", "virtio-win-0.1.271.iso", "inne.iso", "virtio-win.txt"):
        (tmp_path / name).write_bytes(b"x")
    assert builder.find_virtio_win(None, (str(tmp_path),)) == str(tmp_path / "virtio-win-0.1.271.iso")
    assert builder.find_virtio_win(None, (str(tmp_path / "nie-ma"),)) == ""


def test_windows_xml_with_drivers_disc(tmp_path: Path) -> None:
    import xml.etree.ElementTree as ET
    spec = MachineSpec("W", "windows11", "/iso/w.iso", 4, 8, 80, False, drivers_iso="/iso/virtio-win.iso")
    xml = builder.render_xml(spec, disk="/p/d.qcow2", iso="/iso/w.iso", nvram="/p/n.qcow2",
                             firmware=FW_SB, drivers_iso="/iso/virtio-win.iso")
    cdroms = [d.find("source").get("file") for d in ET.fromstring(xml).findall("./devices/disk[@device='cdrom']")]
    assert cdroms == ["/iso/w.iso", "/iso/virtio-win.iso"]
    validator = shutil.which("virt-xml-validate")
    if validator:
        f = tmp_path / "w.xml"
        f.write_text(xml, encoding="utf-8")
        assert subprocess.run([validator, str(f), "domain"], capture_output=True).returncode == 0
