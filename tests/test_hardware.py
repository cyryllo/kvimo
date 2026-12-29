"""Ekran "Co potrafi mój komputer": odczyt z /sys i ocena na sztucznych drzewach plików.

Prawdziwy komputer ma jeden zestaw sprzętu, więc scenariusze z planu (dwie karty,
Intel z SR-IOV, wyłączone IOMMU, karta we wspólnej grupie) budujemy z plików.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from kvimo.hw import probe
from kvimo.hw.report import Status, Verdict, build_report

AMD, INTEL, NVIDIA = 0x1002, 0x8086, 0x10DE


def make_root(tmp: Path, *, cpu: str = "AuthenticAMD", flags: str = "fpu svm sse",
              iommu: bool = True, kvm: bool = True) -> Path:
    (tmp / "proc").mkdir(parents=True)
    (tmp / "proc/cpuinfo").write_text(f"vendor_id\t: {cpu}\nmodel name\t: Test CPU\n"
                                      f"flags\t\t: {flags}\n")
    (tmp / "proc/cmdline").write_text("BOOT_IMAGE=/vmlinuz ro quiet\n")
    (tmp / "sys/bus/pci/devices").mkdir(parents=True)
    (tmp / "sys/kernel/iommu_groups").mkdir(parents=True)
    (tmp / "sys/class/iommu").mkdir(parents=True)
    if iommu:
        (tmp / "sys/class/iommu/ivhd0").mkdir()
    if kvm:
        (tmp / "dev").mkdir()
        (tmp / "dev/kvm").write_text("")
    return tmp


def add_device(root: Path, address: str, pci_class: int, *, vendor: int = AMD,
               device: int = 0x1234, driver: str = "", group: int | None = None, boot_vga: bool = False,
               monitor: bool = False, sriov: int = 0) -> None:
    dev = root / "sys/bus/pci/devices" / address
    dev.mkdir()
    (dev / "class").write_text(f"0x{pci_class:06x}\n")
    (dev / "vendor").write_text(f"0x{vendor:04x}\n")
    (dev / "device").write_text(f"0x{device:04x}\n")
    if pci_class >> 16 == 0x03:
        (dev / "boot_vga").write_text("1\n" if boot_vga else "0\n")
        conn = dev / "drm/card0/card0-HDMI-A-1"
        conn.mkdir(parents=True)
        (conn / "status").write_text("connected\n" if monitor else "disconnected\n")
    if sriov:
        (dev / "sriov_totalvfs").write_text(f"{sriov}\n")
    if driver:
        drv = root / "sys/bus/pci/drivers" / driver
        drv.mkdir(parents=True, exist_ok=True)
        os.symlink(os.path.relpath(drv, dev), dev / "driver")
    if group is not None:
        gdir = root / "sys/kernel/iommu_groups" / str(group) / "devices"
        gdir.mkdir(parents=True, exist_ok=True)
        os.symlink(os.path.relpath(dev, gdir), gdir / address)
        os.symlink(os.path.relpath(gdir.parent, dev), dev / "iommu_group")


def report_for(root: Path, opengl_problem: str | None = None):  # noqa: ANN201
    return build_report(probe.cpu_info(root), probe.kvm_state(root), probe.iommu_info(root),
                        probe.list_gpu_devices(root), opengl_problem)


def cap(rep, key: str):  # noqa: ANN001, ANN201
    return next(i for i in rep.capabilities if i.key == key)


def chk(rep, key: str):  # noqa: ANN001, ANN201
    return [i for i in rep.checks if i.key == key]


def test_probe_reads_tree(tmp_path: Path) -> None:
    root = make_root(tmp_path)
    add_device(root, "0000:0c:00.0", 0x030000, driver="amdgpu", group=21, boot_vga=True, monitor=True)
    add_device(root, "0000:0c:00.1", 0x040300, driver="snd_hda_intel", group=21)
    add_device(root, "0000:00:14.0", 0x0c0330, group=5)          # USB, nie karta
    cpu = probe.cpu_info(root)
    assert (cpu.vendor, cpu.model, cpu.virt_flag) == ("amd", "Test CPU", True)
    info = probe.iommu_info(root)
    assert info.enabled and info.groups == 2
    (gpu,) = probe.list_gpu_devices(root)
    assert (gpu.address, gpu.driver, gpu.boot_vga, gpu.displays, gpu.iommu_group) == (
        "0000:0c:00.0", "amdgpu", True, True, 21)
    assert [m.address for m in gpu.group_members] == ["0000:0c:00.1"]
    assert gpu.isolated          # dźwięk HDMI tej samej karty nie przeszkadza


def test_single_gpu_like_this_computer(tmp_path: Path) -> None:
    root = make_root(tmp_path)
    add_device(root, "0000:0c:00.0", 0x030000, driver="amdgpu", group=21, boot_vga=True, monitor=True)
    rep = report_for(root)
    assert cap(rep, "linux3d").state is Verdict.YES
    assert (cap(rep, "passthrough").state, cap(rep, "passthrough").reason) == (Verdict.ADVANCED, "single")
    assert (cap(rep, "sriov").state, cap(rep, "sriov").reason) == (Verdict.NO, "not_intel")
    assert chk(rep, "virt")[0].state is Status.OK and chk(rep, "iommu")[0].state is Status.OK
    assert chk(rep, "gpu")[0].reason == "host"
    assert rep.passthrough_gpu == ""


def test_two_gpus_dedicated_goes_to_machine(tmp_path: Path) -> None:
    root = make_root(tmp_path, cpu="GenuineIntel", flags="vmx")
    add_device(root, "0000:00:02.0", 0x030000, vendor=INTEL, driver="i915", group=0,
               boot_vga=True, monitor=True)
    add_device(root, "0000:01:00.0", 0x030000, vendor=NVIDIA, driver="nvidia", group=12)
    add_device(root, "0000:01:00.1", 0x040300, vendor=NVIDIA, group=12)
    rep = report_for(root)
    pt = cap(rep, "passthrough")
    assert (pt.state, pt.params["gpu"]) == (Verdict.YES, "0000:01:00.0")
    assert rep.passthrough_gpu == "0000:01:00.0"
    assert [i.reason for i in chk(rep, "gpu")] == ["host", "free"]
    assert cap(rep, "sriov").reason == "intel_unsupported"


def test_second_gpu_with_monitor_explains_the_cable(app, tmp_path: Path) -> None:  # noqa: ANN001
    from kvimo.ui.hardware_dialog import describe
    root = make_root(tmp_path)
    add_device(root, "0000:0c:00.0", 0x030000, group=21, boot_vga=True, monitor=True)
    add_device(root, "0000:03:00.0", 0x030000, group=3, monitor=True)
    rep = report_for(root)
    item = cap(rep, "passthrough")
    assert (item.state, item.reason, rep.passthrough_gpu) == (Verdict.NEEDS_CHANGE, "monitor", "")
    assert [i.reason for i in chk(rep, "gpu")] == ["monitor", "host"]
    assert "odłącz" in describe(item, {})[1]
    assert "przepnij monitor" in describe(chk(rep, "gpu")[0], {})[1]


def test_laptop_gpu_with_its_pcie_port(tmp_path: Path) -> None:
    # MSI GL75: GTX 1650 Mobile w grupie IOMMU tylko ze swoim portem PCIe (pcieport).
    root = make_root(tmp_path, cpu="GenuineIntel", flags="vmx")
    add_device(root, "0000:00:02.0", 0x030000, vendor=INTEL, driver="i915", group=0,
               boot_vga=True, monitor=True)
    add_device(root, "0000:00:01.0", 0x060400, vendor=INTEL, driver="pcieport", group=2)
    add_device(root, "0000:01:00.0", 0x030200, vendor=NVIDIA, driver="nvidia", group=2)
    rep = report_for(root)
    gpu = next(g for g in probe.list_gpu_devices(root) if g.address == "0000:01:00.0")
    assert gpu.isolated and gpu.blocking_members == ()
    assert (cap(rep, "passthrough").state, rep.passthrough_gpu) == (Verdict.YES, "0000:01:00.0")
    assert [i.reason for i in chk(rep, "gpu")] == ["host", "free"]


def test_bridge_with_other_driver_still_blocks(tmp_path: Path) -> None:
    root = make_root(tmp_path)
    add_device(root, "0000:0c:00.0", 0x030000, group=21, boot_vga=True, monitor=True)
    add_device(root, "0000:00:01.0", 0x060400, driver="jakis-sterownik", group=3)
    add_device(root, "0000:01:00.0", 0x030000, vendor=NVIDIA, group=3)
    rep = report_for(root)
    assert (cap(rep, "passthrough").state, cap(rep, "passthrough").reason) == (Verdict.NO, "group")


def test_dedicated_gpu_sharing_group(tmp_path: Path) -> None:
    root = make_root(tmp_path)
    add_device(root, "0000:0c:00.0", 0x030000, group=21, boot_vga=True, monitor=True)
    add_device(root, "0000:01:00.0", 0x030000, vendor=NVIDIA, group=3)
    add_device(root, "0000:00:01.0", 0x060400, driver="pcieport", group=3)  # port: nie wymieniany
    add_device(root, "0000:02:00.0", 0x0c0330, group=3)          # kontroler USB w tej samej grupie
    rep = report_for(root)
    assert (cap(rep, "passthrough").state, cap(rep, "passthrough").reason) == (Verdict.NO, "group")
    shared = next(i for i in chk(rep, "gpu") if i.params["gpu"] == "0000:01:00.0")
    assert (shared.state, shared.reason, shared.params["members"]) == (
        Status.UNAVAILABLE, "shared", "0000:02:00.0")


def test_iommu_off(tmp_path: Path) -> None:
    root = make_root(tmp_path, cpu="GenuineIntel", flags="vmx", iommu=False)
    add_device(root, "0000:00:02.0", 0x030000, vendor=INTEL, boot_vga=True, monitor=True)
    add_device(root, "0000:01:00.0", 0x030000, vendor=NVIDIA)
    rep = report_for(root)
    iommu = chk(rep, "iommu")[0]
    assert (iommu.state, iommu.reason) == (Status.TO_ENABLE, "intel")
    assert (cap(rep, "passthrough").state, cap(rep, "passthrough").reason) == (
        Verdict.NEEDS_CHANGE, "iommu")
    assert chk(rep, "gpu")[1].reason == "unknown"


def test_intel_sriov(tmp_path: Path) -> None:
    root = make_root(tmp_path, cpu="GenuineIntel", flags="vmx")
    add_device(root, "0000:00:02.0", 0x030000, vendor=INTEL, driver="xe", group=0,
               boot_vga=True, monitor=True, sriov=7)
    rep = report_for(root)
    sriov = cap(rep, "sriov")
    assert (sriov.state, sriov.params["count"]) == (Verdict.YES, "7")
    assert chk(rep, "sriov")[0].state is Status.OK


def test_no_virtualization(tmp_path: Path) -> None:
    root = make_root(tmp_path, flags="fpu sse", kvm=False)
    rep = report_for(root, opengl_problem="no_qemu_gl")
    assert (chk(rep, "virt")[0].state, chk(rep, "virt")[0].reason) == (Status.TO_ENABLE, "bios")
    assert cap(rep, "linux3d").state is Verdict.NO
    assert cap(rep, "passthrough").reason == "virt"
    assert chk(rep, "opengl")[0].reason == "no_qemu_gl"
    # Flaga jest, ale /dev/kvm brak: KVM nie działa (np. moduł niezaładowany).
    root2 = make_root(tmp_path / "b", kvm=False)
    assert chk(report_for(root2), "virt")[0].reason == "kvm"


def test_nodedev_name() -> None:
    from kvimo.core.hardware import nodedev_name
    assert nodedev_name("0000:0c:00.0") == "pci_0000_0c_00_0"


def test_hardware_dialog_shows_report(app, tmp_path: Path) -> None:  # noqa: ANN001
    from kvimo.core.hardware import HardwareState
    from kvimo.ui.hardware_dialog import HardwareDialog, describe

    root = make_root(tmp_path, cpu="GenuineIntel", flags="vmx")
    add_device(root, "0000:00:02.0", 0x030000, vendor=INTEL, group=0, boot_vga=True, monitor=True)
    add_device(root, "0000:01:00.0", 0x030000, vendor=NVIDIA, group=12)
    rep = report_for(root)
    names = {"0000:01:00.0": "NVIDIA RTX"}
    state = HardwareState(probe.cpu_info(root), probe.KvmState.OK, probe.iommu_info(root),
                          tuple(probe.list_gpu_devices(root)), names, rep)
    dialog = HardwareDialog(None)
    assert not dialog.b_refresh.isEnabled()          # trwa sprawdzanie
    dialog.set_state(state)
    assert dialog.b_refresh.isEnabled()
    assert len(dialog.rows) == len(rep.capabilities) + len(rep.checks)
    assert dialog.rows[1].pill.property("kind") == "ok"       # Windows z własną kartą: TAK
    assert "NVIDIA RTX" in dialog.rows[1].text.text()
    # Każdy punkt ma tytuł i opis (żaden kod nie zostaje bez tekstu).
    for item in rep.capabilities + rep.checks:
        title, text = describe(item, names)
        assert title and text, item
    dialog.set_state(state)                                    # ponowne sprawdzenie
    assert len(dialog.rows) == len(rep.capabilities) + len(rep.checks)


# --- /dev/kvm dostępne dla użytkownika, ale nie dla maszyn (28.12.2026) ---------------------

USER, QEMU = 1000, probe.Account(64055, frozenset({64055, 993}))
# Lista z prawdziwego /dev/kvm: właściciel, użytkownik z ACL, grupa pliku, maska, reszta.
KVM_ACL = [(0x01, 6, 0xFFFFFFFF), (0x02, 6, USER), (0x04, 6, 0xFFFFFFFF), (0x10, 6, 0xFFFFFFFF),
           (0x20, 0, 0xFFFFFFFF)]


def test_kvm_access_follows_machine_account() -> None:
    def can(group: int, account: probe.Account = QEMU, acl: list = KVM_ACL, mode: int = 0o660) -> bool:
        return probe.account_can_use(mode, 0, group, acl, account)

    user = probe.Account(USER, frozenset({USER}))
    assert can(993) and can(993, acl=[])
    assert not can(994) and not can(994, acl=[])                   # grupa "clock" zamiast "kvm"
    assert can(994, user)                                          # użytkownik nadal ma dostęp z ACL
    assert not can(993, acl=[], mode=0o640) and can(994, acl=[], mode=0o666)
    assert can(994, acl=[*KVM_ACL, (0x02, 6, 64055)])              # dostęp dany wprost kontu maszyn
    assert can(994, acl=[*KVM_ACL, (0x08, 6, 993)])
    read_only_mask = [(t, 4 if t == 0x10 else p, i) for t, p, i in KVM_ACL]
    assert not can(993, acl=read_only_mask)
    assert can(994, probe.Account(0, frozenset()))


def test_kvm_denied_in_report_and_window(tmp_path: Path, app) -> None:  # noqa: ANN001
    from kvimo.core.hardware import HardwareState
    from kvimo.ui.hardware_dialog import HardwareDialog, describe

    root = make_root(tmp_path)
    (root / "dev/kvm").chmod(0o660)
    stranger = probe.Account(os.getuid() + 1, frozenset({os.getgid() + 1}))
    assert probe.kvm_state(root) is probe.KvmState.OK              # sam użytkownik ma dostęp
    state = probe.kvm_state(root, stranger)
    assert state is probe.KvmState.DENIED
    assert probe.kvm_state(tmp_path / "brak", stranger) is probe.KvmState.MISSING
    rep = build_report(probe.cpu_info(root), state, probe.iommu_info(root), [], None)
    item = chk(rep, "virt")[0]
    assert (item.state, item.reason) == (Status.TO_ENABLE, "denied")
    assert "/dev/kvm" in describe(item, {})[1]
    for key in ("linux3d", "passthrough"):
        assert (cap(rep, key).state, cap(rep, key).reason) == (Verdict.NEEDS_CHANGE, "kvm_access")
        assert "KVM" in describe(cap(rep, key), {})[1]
    dialog = HardwareDialog(None)
    asked: list[int] = []
    dialog.repair_requested.connect(lambda: asked.append(1))
    for kvm, shown in ((state, True), (probe.KvmState.OK, False)):
        dialog.set_state(HardwareState(probe.cpu_info(root), kvm, probe.iommu_info(root), (), {}, rep))
        assert dialog.b_repair.isVisibleTo(dialog) is shown
    dialog.b_repair.click()
    assert asked == [1]


def test_machine_account_from_libvirt(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from kvimo.core import hardware
    from kvimo.core.hardware import machine_account

    def account(label: str) -> probe.Account | None:
        xml = (f"<capabilities><host><secmodel><model>apparmor</model></secmodel><secmodel><model>dac"
               f"</model>{label}</secmodel></host></capabilities>")
        return machine_account(SimpleNamespace(raw=SimpleNamespace(getCapabilities=lambda: xml)))

    found = account("<baselabel type='kvm'>+4000001:+4000002</baselabel>")
    assert found == probe.Account(4000001, frozenset({4000002}))    # konto spoza /etc/passwd
    # Debian: libvirt podaje grupę 64055, a "kvm" (993) to grupa główna konta.
    monkeypatch.setattr(hardware.pwd, "getpwuid",
                        lambda _u: SimpleNamespace(pw_name="libvirt-qemu", pw_gid=993))
    monkeypatch.setattr(hardware.os, "getgrouplist", lambda _name, gid: [gid])
    assert account("<baselabel type='kvm'>+64055:+64055</baselabel>") == QEMU
    assert account("") is None and account("<baselabel type='kvm'>qemu:qemu</baselabel>") is None


# --- etap 4B: przygotowanie karty w oknie "Mój komputer" -----------------------------

def _laptop_state(tmp_path: Path, driver: str, *, config: bool = False):  # noqa: ANN202
    from dataclasses import replace

    from kvimo.core.hardware import HardwareState
    from kvimo.hw import report, vfio
    from tests.test_vfio import laptop
    root = laptop(tmp_path, nvidia_driver=driver)
    rep = report_for(root)
    gpu = next(g for g in probe.list_gpu_devices(root) if g.address == rep.passthrough_gpu)
    card = vfio.card_state(gpu, root)
    rep = replace(rep, checks=rep.checks + (report.prepare_item(card),))
    names = {"0000:01:00.0": "NVIDIA GTX 1650 Mobile"}
    return HardwareState(probe.cpu_info(root), probe.KvmState.OK, probe.iommu_info(root),
                         tuple(probe.list_gpu_devices(root)), names, rep, card, config)


@pytest.mark.parametrize(("driver", "reason", "status"), [
    ("nvidia", "todo", Status.TO_ENABLE),
    ("vfio-pci", "ready", Status.OK),
])
def test_prepare_item_in_report(tmp_path: Path, driver: str, reason: str, status: Status) -> None:
    from kvimo.ui.hardware_dialog import describe
    state = _laptop_state(tmp_path, driver)
    item = chk(state.report, "prepare")[0]
    assert (item.state, item.reason, item.params["outputs"]) == (status, reason, "no")
    title, text = describe(item, state.names)
    assert "GTX 1650" in title and "wyjścia na monitor" in text


def test_prepare_item_restart_and_conflict() -> None:
    from kvimo.hw import report, vfio
    gpu = probe.GpuDevice("0000:01:00.0", NVIDIA, 0x1F99, "nvidia", False, False, 2, (), 0)
    func = vfio.SlotFunction("0000:01:00.0", NVIDIA, 0x1F99, 0x030000, "nvidia")
    restart = report.prepare_item(vfio.PassthroughCard(gpu, (func,), vfio.CardState.NEEDS_RESTART))
    assert (restart.reason, restart.params["outputs"]) == ("restart", "yes")
    conflict = report.prepare_item(vfio.PassthroughCard(gpu, (func,), vfio.CardState.CONFLICT,
                                                        ("0000:02:00.0",)))
    assert (conflict.state, conflict.params["members"]) == (Status.UNAVAILABLE, "0000:02:00.0")


def test_dialog_prepare_and_undo_buttons(app, tmp_path: Path) -> None:  # noqa: ANN001
    from kvimo.ui.hardware_dialog import HardwareDialog
    dialog = HardwareDialog(None)
    dialog.set_state(_laptop_state(tmp_path / "a", "nvidia"))
    assert not dialog.b_prepare.isHidden() and dialog.b_undo.isHidden()
    asked = []
    dialog.prepare_requested.connect(asked.append)
    dialog.b_prepare.click()
    assert asked and asked[0].gpu.address == "0000:01:00.0"
    dialog.set_state(_laptop_state(tmp_path / "b", "vfio-pci", config=True))
    assert dialog.b_prepare.isHidden() and not dialog.b_undo.isHidden()


def test_prepare_flow_in_main_window(app, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    from kvimo.core import passthrough
    from kvimo.ui.dialogs import InfoDialog
    from kvimo.ui.main_window import MainWindow
    w = MainWindow(autoconnect=False)
    card = _laptop_state(tmp_path, "nvidia").card
    shown: list[str] = []
    answers = [1, 0]          # zgoda w pytaniu, potem zamknięcie informacji o restarcie

    def fake_exec(self: InfoDialog) -> int:
        shown.append(self.windowTitle() + "|" + (self._steps.toPlainText() if self._steps else ""))
        return answers.pop(0) if answers else 0

    monkeypatch.setattr(InfoDialog, "exec", fake_exec)
    monkeypatch.setattr(passthrough, "helper_available", lambda: True)
    monkeypatch.setattr(passthrough, "prepare", lambda c: "/var/lib/kvimo/kopie/x")
    monkeypatch.setattr(w, "run_task", lambda fn, done=None, err=None: done(fn()))
    refreshed = []
    w._prepare_card(w, card, lambda: refreshed.append(1))
    assert "kvimo-vfio.conf" in shown[0] and "disable_idle_d3=1" in shown[0]   # podgląd zmian
    assert refreshed == [1] and len(shown) == 2                                 # potem: restart
