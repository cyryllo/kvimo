"""Zrzuty okien do README i strony projektu: python tools/readme_shots.py [pl|en]

CO: okno główne, Ustawienia → System, Ustawienia → Sieć, zakładka Programy, krok „Zasoby” kreatora
i podpowiedź przed otwarciem ekranu, na sterowniku testowym libvirt z przykładowymi danymi. Polskie trafiają do docs/screenshots/, angielskie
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
NAMES = {"pl": ("glowne-okno.png", "ustawienia-maszyny.png", "siec.png",
                "programy-windows.png", "kreator-zasoby.png", "ekran-podpowiedz.png"),
         "en": ("en/main-window.png", "en/machine-settings.png", "en/network.png",
                "en/windows-programs.png", "en/wizard-resources.png", "en/screen-hint.png")}


def _letter_icon(name: str, color: str) -> bytes:
    """Zastępcza ikona programu (PNG): litera na kolorowym polu."""
    from PyQt6.QtCore import QBuffer, QRectF, Qt
    from PyQt6.QtGui import QColor, QFont, QImage, QPainter

    image = QImage(64, 64, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawRoundedRect(QRectF(2, 2, 60, 60), 14, 14)
    painter.setPen(QColor("white"))
    font = QFont()
    font.setPixelSize(36)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(QRectF(0, 0, 64, 64), Qt.AlignmentFlag.AlignCenter, name[0])
    painter.end()
    buffer = QBuffer()
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def main(lang: str) -> None:
    app = QApplication([])
    english = lang == "en"
    if english:
        _install_translator(app, "en")
    from kvimo.core.builder import HostResources
    from kvimo.core.machines import (
        LIBOSINFO_NS, DiskInfo, MachineDetails, MachineInfo, MachineState, NetworkKind, NicInfo,
    )
    from kvimo.core.openapp import AppsView
    from kvimo.core.shares import Share, ShareStatus
    from kvimo.core.snapshots import SnapshotInfo
    from kvimo.core.winapps import WindowsApp, WindowsState
    from kvimo.ui import theme
    from kvimo.ui.console_tips import ConsoleTipsDialog
    from kvimo.ui.main_window import MainWindow
    from kvimo.ui.wizard_new_vm import NewMachineWizard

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
    # Programy z Windows: przykładowa lista, zamiast ikon producentów kolorowe pola z literą.
    page = w.details.apps_page
    w.details.apps_shown.disconnect()   # maszyna testowa nie ma agenta QEMU: dane wpisujemy sami
    w.machine_list.select(windows.UUIDString())
    wait(1)
    w.details.tabs.setCurrentWidget(page)
    apps = tuple(WindowsApp(name, rf"C:\Program Files\{name}\app.exe", icon=_letter_icon(name, color))
                 for name, color in (("7-Zip", "#374151"), ("FreeCAD", "#B91C1C"),
                                     ("Inkscape", "#0F766E"), ("KiCad", "#1D4ED8"),
                                     ("LibreOffice", "#15803D"), ("Notepad++", "#4D7C0F")))
    page.set_view(AppsView(True, WindowsState("Professional", True, "kvimo", False), True, apps),
                  lambda app: app.name == "FreeCAD")
    w._network_banner.hide()
    wait(1)
    w.machine_list._items[windows.UUIDString()].show_badge()
    w.grab().save(str(out[3]))
    # Kreator, krok 3: dane komputera i plik płyty są przykładowe.
    wizard = NewMachineWizard(w)
    wizard.show()
    assert wait(10, lambda: wizard.host is not None)
    wizard.host.resources = HostResources(cpus=16, memory_mib=32 * 1024, free_disk_bytes=600 * GIB)
    next(b for b in wizard._profiles.buttons() if b.property("profile") == "windows11").click()
    wizard._go(1)
    wizard.set_iso("/var/lib/libvirt/images/Win11_25H2_"
                   + ("English" if english else "Polish") + "_x64.iso")
    wizard.iso_copy = False      # pliku nie ma na dysku, więc nie ma czego kopiować
    wizard._go(2)
    wizard.resize(wizard.width(), 1180)   # cały krok na jednym zrzucie
    wizard._prepare_resources()
    wait(1)
    wizard.grab().save(str(out[4]))
    wizard.close()
    tips = ConsoleTipsDialog(w, "Windows 11")
    tips.show()
    wait(1)
    tips.grab().save(str(out[5]))
    tips.close()
    w._quitting = True
    w.close()
    print("Zapisano:", *(str(p.relative_to(ROOT)) for p in out))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "pl")
