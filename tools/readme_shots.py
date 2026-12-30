"""Zrzuty okien do README i strony projektu: python tools/readme_shots.py [pl|en]

CO: okno główne, Ustawienia → System i Ustawienia → Sieć, na sterowniku testowym
libvirt z przykładowymi danymi. Polskie trafiają do docs/screenshots/, angielskie
do docs/screenshots/en/.
DLACZEGO sterownik testowy i offscreen: zrzuty nie pokazują danych użytkownika,
a okna nie pojawiają się na pulpicie.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()   # bez ustawień użytkownika

from kvimo.main import _install_translator, prepare_qt_environment  # noqa: E402

prepare_qt_environment()

from PyQt6.QtWidgets import QApplication  # noqa: E402

GIB = 1024 ** 3
ROOT = Path(__file__).resolve().parent.parent
NAMES = {"pl": ("glowne-okno.png", "ustawienia-maszyny.png", "siec.png"),
         "en": ("en/main-window.png", "en/machine-settings.png", "en/network.png")}


def main(lang: str) -> None:
    app = QApplication([])
    english = lang == "en"
    if english:
        _install_translator(app, "en")
    from kvimo.core.builder import HostResources
    from kvimo.core.machines import (
        LIBOSINFO_NS, DiskInfo, MachineDetails, MachineInfo, MachineState, NetworkKind, NicInfo,
    )
    from kvimo.core.shares import Share, ShareStatus
    from kvimo.core.snapshots import SnapshotInfo
    from kvimo.ui import theme
    from kvimo.ui.main_window import MainWindow

    theme.apply(app)

    def wait(seconds: float, cond=None) -> bool:  # noqa: ANN001
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.03)
            if cond is not None and cond():
                return True
        return cond is None

    out = [ROOT / "docs" / "screenshots" / name for name in NAMES[lang]]
    w = MainWindow(uri="test:///default")
    w.resize(1424, 860)
    w.show()
    assert wait(10, lambda: w.machine_list.count() > 0)
    raw = w.connection.raw
    def define(name: str, os_id: str, memory: int):  # noqa: ANN202
        """Przykładowa maszyna; os_id w metadanych daje jej ikonę systemu na liście."""
        return raw.defineXML(
            f"<domain type='test'><name>{name}</name><metadata>"
            f"<libosinfo:libosinfo xmlns:libosinfo='{LIBOSINFO_NS}'><libosinfo:os id='{os_id}'/>"
            f"</libosinfo:libosinfo></metadata><memory unit='GiB'>{memory}</memory>"
            f"<vcpu>4</vcpu><os><type>hvm</type></os></domain>")

    # Kilka systemów, żeby było widać listę z ikonami, w tym jedna działająca maszyna.
    dom = define("Debian 13", "http://debian.org/debian/13", 4)
    define("Linux Mint", "http://linuxmint.com/linuxmint/22", 4)
    windows = define("Windows 11", "http://microsoft.com/win/11", 8)
    windows.create()
    for d in raw.listAllDomains():
        if d.name() == "test":
            if d.isActive():
                d.destroy()
            d.undefine()
    uuid = dom.UUIDString()
    assert wait(10, lambda: w.machine_list.info(uuid) is not None)
    w.machine_list.select(uuid)
    wait(1)
    det = MachineDetails(
        MachineInfo(uuid, "Debian 13", MachineState.SHUTOFF, 4, 4096,
                    os_id="http://debian.org/debian/13"),
        (DiskInfo("vda", "disk", "/var/lib/libvirt/images/debian.qcow2", 40 * GIB, int(9.6 * GIB)),),
        (NicInfo(NetworkKind.NAT, "default", "52:54:00:12:34:56"),), True, False,
        "http://debian.org/debian/13",
        channels={"com.redhat.spice.0": None, "org.qemu.guest_agent.0": None},
        graphics=("spice",), serial=True)
    w._details_cache[uuid] = det
    w.details.set_details(det)
    w.details.set_graphics(det, w._gpu_support)
    w.details.set_drives(uuid, [type("D", (), {
        "target": "sda", "bus": "sata",
        "path": "/var/lib/libvirt/images/debian-13.2.0-amd64-netinst.iso"})()])
    share = (Share("/home/john/Documents", "Documents", False) if english
             else Share("/home/jan/Dokumenty", "Dokumenty", False))
    w.details.set_shares(uuid, [ShareStatus(share, False)], False)
    w.details.set_snapshots(uuid, [SnapshotInfo(
        "s1", "Clean install" if english else "Czysta instalacja", "",
        datetime(2026, 12, 18, 20, 15), False, True)])
    w._network_banner.hide()
    wait(1)
    # Sterownik testowy daje jako ekran obrazek, który nie przypomina Windows: zostaje ikona.
    w.machine_list._items[windows.UUIDString()].show_badge()
    w.grab().save(str(out[0]))
    w.details.open_settings("system")
    wait(1)
    w.details.set_host_resources(HostResources(cpus=16, memory_mib=32 * 1024,
                                               free_disk_bytes=400 * GIB))
    wait(1)
    w.details.settings_dialog.grab().save(str(out[1]))
    w.details.settings_dialog.open_page("network")
    wait(2)
    w.details.settings_dialog.grab().save(str(out[2]))
    w.details.settings_dialog.close()
    w._quitting = True
    w.close()
    print("Zapisano:", *(str(p.relative_to(ROOT)) for p in out))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "pl")
