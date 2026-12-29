"""Pomocnik administratora etapu 4B na sztucznym katalogu głównym (core/vfio_helper.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from kvimo.core import hostsetup, passthrough, vfio_helper
from kvimo.hw import vfio

DEBIAN_MODULES = ("# List of modules that you want to include in your initramfs.\n"
                  "# They will be loaded at boot time in the order below.\n#\n# raid1\n# sd_mod\n")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "etc/modprobe.d").mkdir(parents=True)
    (tmp_path / "etc/initramfs-tools").mkdir(parents=True)
    (tmp_path / vfio.INITRAMFS_MODULES).write_text(DEBIAN_MODULES)
    (tmp_path / "usr/sbin").mkdir(parents=True)
    (tmp_path / vfio_helper.UPDATE_INITRAMFS).write_text("#!/bin/sh\n")
    return tmp_path


class Runs(list):
    """Zapisuje wywołane polecenia zamiast je uruchamiać."""

    def __init__(self, code: int = 0) -> None:
        super().__init__()
        self.code = code

    def __call__(self, cmd: list[str]) -> int:
        self.append(cmd)
        return self.code


LAPTOP = ["vfio-apply", "--ids", "10de:1f99", "--drivers", "nvidia,nouveau"]


def test_apply_writes_files_and_updates_initramfs(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    runs = Runs()
    assert vfio_helper.main(LAPTOP, root, runs) == vfio_helper.EXIT_OK
    conf = (root / vfio.CONFIG_PATH).read_text()
    assert "options vfio-pci ids=10de:1f99 disable_idle_d3=1\n" in conf
    assert "softdep nvidia pre: vfio-pci\n" in conf
    assert (root / vfio.INITRAMFS_MODULES).read_text() == DEBIAN_MODULES + "vfio_pci  # Kvimo\n"
    assert runs == [["/usr/sbin/update-initramfs", "-u"]]
    # Kopia oryginału w katalogu z datą.
    backup = capsys.readouterr().out.split("KOPIA ", 1)[1].strip()
    saved = root / backup.lstrip("/") / vfio.INITRAMFS_MODULES
    assert saved.read_text() == DEBIAN_MODULES


def test_apply_twice_keeps_one_line_and_two_backups(root: Path) -> None:
    vfio_helper.main(LAPTOP, root, Runs())
    vfio_helper.main(LAPTOP, root, Runs())
    assert (root / vfio.INITRAMFS_MODULES).read_text().count("vfio_pci") == 1
    backups = list((root / vfio_helper.BACKUP_DIR).iterdir())
    assert len(backups) == 2      # druga kopia nie nadpisała pierwszej (błąd z 29.12.2026)
    first = min(backups)
    assert (first / vfio.INITRAMFS_MODULES).read_text() == DEBIAN_MODULES


def test_undo_restores_original(root: Path) -> None:
    vfio_helper.main(LAPTOP, root, Runs())
    runs = Runs()
    assert vfio_helper.main(["vfio-undo"], root, runs) == vfio_helper.EXIT_OK
    assert not (root / vfio.CONFIG_PATH).exists()
    assert (root / vfio.INITRAMFS_MODULES).read_text() == DEBIAN_MODULES
    assert runs == [["/usr/sbin/update-initramfs", "-u"]]


@pytest.mark.parametrize("argv", [
    ["vfio-apply", "--ids", "10de:1f99\ninstall nvidia /bin/sh", "--drivers", "nvidia"],
    ["vfio-apply", "--ids", "10de:1f99", "--drivers", "nvidia;rm -rf /"],
    ["vfio-apply", "--ids", "", "--drivers", "nvidia"],
    ["vfio-apply", "--drivers", "nvidia", "--ids", "10de:1f99"],
    ["cos-innego"],
    [],
])
def test_bad_arguments_change_nothing(root: Path, argv: list[str]) -> None:
    runs = Runs()
    assert vfio_helper.main(argv, root, runs) == vfio_helper.EXIT_USAGE
    assert not (root / vfio.CONFIG_PATH).exists()
    assert (root / vfio.INITRAMFS_MODULES).read_text() == DEBIAN_MODULES
    assert runs == []


def test_without_initramfs_tools_refuses(root: Path) -> None:
    (root / vfio_helper.UPDATE_INITRAMFS).unlink()     # np. Fedora z dracut
    assert vfio_helper.main(LAPTOP, root, Runs()) == vfio_helper.EXIT_UNSUPPORTED
    assert not (root / vfio.CONFIG_PATH).exists()


def test_failed_update_initramfs_reported(root: Path) -> None:
    assert vfio_helper.main(LAPTOP, root, Runs(code=1)) == vfio_helper.EXIT_FAILED


def test_real_root_needs_root_account() -> None:
    import os
    if os.geteuid() == 0:
        pytest.skip("testy uruchomione jako root")
    assert vfio_helper.main(LAPTOP) == vfio_helper.EXIT_USAGE


def test_kvimo_side_change_and_preview(tmp_path: Path) -> None:
    from tests.test_passthrough import LAPTOP_GPU, _card
    card = _card(tmp_path, "nvidia")
    change = passthrough.prepare_change(card)
    assert change.command == ("pkexec", passthrough.HELPER, "vfio-apply", "--ids", "10de:1f99",
                              "--drivers", "nvidia,nouveau")
    assert change.undo == ("pkexec", passthrough.HELPER, "vfio-undo")
    preview = passthrough.prepare_preview(card)
    assert "/etc/modprobe.d/kvimo-vfio.conf" in preview and "disable_idle_d3=1" in preview
    assert "vfio_pci  # Kvimo" in preview and "update-initramfs -u" in preview
    assert card.gpu.address == LAPTOP_GPU


def test_prepare_returns_backup_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.test_passthrough import _card
    seen: list[hostsetup.Change] = []

    def fake_run(change: hostsetup.Change) -> str:
        seen.append(change)
        return "KOPIA /var/lib/kvimo/kopie/20261229-210000\n"

    monkeypatch.setattr(hostsetup, "run_change", fake_run)
    assert passthrough.prepare(_card(tmp_path, "nvidia")) == "/var/lib/kvimo/kopie/20261229-210000"
    assert passthrough.undo_prepare() == "/var/lib/kvimo/kopie/20261229-210000"
    assert [c.command[2] for c in seen] == ["vfio-apply", "vfio-undo"]
