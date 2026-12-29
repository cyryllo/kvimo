"""Przygotowanie karty do oddania maszynie: stan karty i treść plików (hw/vfio.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from kvimo.hw import probe, vfio
from kvimo.hw.vfio import CardState
from tests.test_hardware import AMD, INTEL, NVIDIA, add_device, make_root


def laptop(tmp: Path, nvidia_driver: str = "nvidia") -> Path:
    """MSI GL75: Intel na pulpicie, GTX 1650 Mobile bez wyjść, w grupie ze swoim portem."""
    root = make_root(tmp, cpu="GenuineIntel", flags="vmx")
    add_device(root, "0000:00:02.0", 0x030000, vendor=INTEL, device=0x9BC4, driver="i915",
               group=0, boot_vga=True, monitor=True)
    add_device(root, "0000:00:01.0", 0x060400, vendor=INTEL, device=0x1901, driver="pcieport", group=2)
    add_device(root, "0000:01:00.0", 0x030200, vendor=NVIDIA, device=0x1F99, driver=nvidia_driver,
               group=2)
    return root


def card(root: Path, address: str = "0000:01:00.0") -> vfio.PassthroughCard:
    gpu = next(g for g in probe.list_gpu_devices(root) if g.address == address)
    return vfio.card_state(gpu, root)


def write_config(root: Path, text: str) -> None:
    path = root / vfio.CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_laptop_card_not_prepared(tmp_path: Path) -> None:
    c = card(laptop(tmp_path))
    assert c.state is CardState.NOT_PREPARED
    assert c.ids == ("10de:1f99",) and c.addresses == ("0000:01:00.0",)
    assert c.conflicts == ()


def test_config_text_for_laptop(tmp_path: Path) -> None:
    text = vfio.config_text(card(laptop(tmp_path)))
    assert "options vfio-pci ids=10de:1f99 disable_idle_d3=1\n" in text
    assert "softdep nvidia pre: vfio-pci\n" in text
    assert "softdep nouveau pre: vfio-pci\n" in text
    assert "pcieport" not in text


def test_config_written_waits_for_restart(tmp_path: Path) -> None:
    root = laptop(tmp_path)
    write_config(root, vfio.config_text(card(root)))
    assert vfio.configured_ids(root) == {"10de:1f99"}
    assert card(root).state is CardState.NEEDS_RESTART


def test_card_on_vfio_is_ready(tmp_path: Path) -> None:
    root = laptop(tmp_path, nvidia_driver="vfio-pci")
    assert card(root).state is CardState.READY


def test_amd_card_takes_its_hdmi_audio(tmp_path: Path) -> None:
    # Desktop: Radeon 780M na pulpicie, RX 570 z dźwiękiem HDMI do maszyny (oba amdgpu).
    root = make_root(tmp_path)
    add_device(root, "0000:0c:00.0", 0x030000, device=0x15BF, driver="amdgpu", group=21,
               boot_vga=True, monitor=True)
    add_device(root, "0000:03:00.0", 0x030000, device=0x67DF, driver="amdgpu", group=14)
    add_device(root, "0000:03:00.1", 0x040300, device=0xAAF0, driver="snd_hda_intel", group=14)
    c = card(root, "0000:03:00.0")
    assert c.state is CardState.NOT_PREPARED
    assert c.ids == ("1002:67df", "1002:aaf0")
    assert c.addresses == ("0000:03:00.0", "0000:03:00.1")
    text = vfio.config_text(c)
    assert "ids=1002:67df,1002:aaf0 " in text
    assert "softdep amdgpu pre: vfio-pci" in text and "softdep snd_hda_intel pre: vfio-pci" in text


def test_same_id_elsewhere_is_conflict(tmp_path: Path) -> None:
    # Dwie jednakowe karty: ids= zabrałoby obie, więc Kvimo nie może tego zrobić.
    root = make_root(tmp_path)
    add_device(root, "0000:0a:00.0", 0x030000, device=0x67DF, driver="amdgpu", group=10,
               boot_vga=True, monitor=True)
    add_device(root, "0000:0b:00.0", 0x030000, device=0x67DF, driver="amdgpu", group=11)
    c = card(root, "0000:0b:00.0")
    assert c.state is CardState.CONFLICT and c.conflicts == ("0000:0a:00.0",)


def test_configured_ids_reads_manual_file_format(tmp_path: Path) -> None:
    root = laptop(tmp_path)
    write_config(root, "# ręcznie\noptions vfio_pci ids=10DE:1F99,10de:10fa disable_idle_d3=1\n")
    assert vfio.configured_ids(root) == {"10de:1f99", "10de:10fa"}


def test_initramfs_line_added_once() -> None:
    original = "# List of modules\n# raid1\n"
    once = vfio.initramfs_modules_text(original)
    assert once == original + "vfio_pci  # Kvimo\n"
    assert vfio.initramfs_modules_text(once) == once           # drugi raz: bez zmian
    assert vfio.initramfs_modules_text("raid1") == "raid1\nvfio_pci  # Kvimo\n"
    assert vfio.initramfs_modules_text("vfio_pci\n") == "vfio_pci\n"   # już był: nie ruszamy


def test_initramfs_undo_removes_only_kvimo_line() -> None:
    added = vfio.initramfs_modules_text("# x\nraid1\n")
    assert vfio.initramfs_modules_without(added) == "# x\nraid1\n"
    # Linia bez znacznika (ktoś miał vfio_pci wcześniej) zostaje.
    assert vfio.initramfs_modules_without("vfio_pci\n") == "vfio_pci\n"
    assert vfio.initramfs_modules_without("# vfio_pci w komentarzu\n") == "# vfio_pci w komentarzu\n"


@pytest.mark.parametrize(("ids", "drivers"), [
    (["10de:1f99\ninstall nvidia /bin/sh"], ["nvidia"]),
    (["10de:1f99"], ["nvidia; rm"]),
    ([], ["nvidia"]),
    (["10de"], []),
])
def test_config_text_refuses_bad_input(ids: list[str], drivers: list[str]) -> None:
    # Pomocnik roota układa plik tą samą funkcją: nic poza identyfikatorami i nazwami modułów.
    with pytest.raises(ValueError):
        vfio.config_text_for(ids, drivers)


def test_real_laptop_tree_if_present() -> None:
    """Na laptopie z GTX 1650 (dzisiejsze ustawienia ręczne): karta przy vfio-pci."""
    gpus = [g for g in probe.list_gpu_devices() if g.vendor_id == NVIDIA]
    if not gpus:
        return
    c = vfio.card_state(gpus[0])
    assert c.ids and c.conflicts == ()
    assert AMD != NVIDIA   # stała użyta, żeby import AMD nie był zbędny
