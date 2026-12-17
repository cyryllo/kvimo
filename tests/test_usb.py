"""USB: odczyt urządzeń i XML maszyny, reguły, ustawienia i lista w oknie."""

from __future__ import annotations

from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication

from kvimo.core import settings, usb
from kvimo.core.usb import UsbDevice, UsbKind, UsbRule

NODE_XML = """<device><name>usb_1_9</name><parent>usb_usb1</parent>
<capability type='usb_device'><bus>1</bus><device>3</device>
<product id='0x00c6'>ENDORFY Thock V2 Wireless</product><vendor id='0x3738'>Telink</vendor>
</capability></device>"""

DOMAIN_XML = """<domain><devices>
<hostdev mode='subsystem' type='usb' managed='yes'><source>
<vendor id='0x0951'/><product id='0x1666'/><address bus='2' device='7'/></source></hostdev>
<hostdev mode='subsystem' type='usb' managed='yes'><source>
<vendor id='0x046d'/><product id='0x0825'/></source></hostdev>
</devices></domain>"""


def _dev(vid: int = 0x0951, pid: int = 0x1666, bus: int = 2, num: int = 7,
         used_by: str = "", kind: UsbKind = UsbKind.STORAGE) -> UsbDevice:
    return UsbDevice("usb_2_1", vid, pid, "Kingston", "DataTraveler 3.0", bus, num, kind, used_by)


def test_parse_node_device() -> None:
    assert usb.parse_node_device(NODE_XML) == (
        "usb_1_9", 0x3738, 0x00C6, "Telink", "ENDORFY Thock V2 Wireless", 1, 3)
    assert usb.parse_node_device("<device><name>x</name></device>") is None


def test_parse_attached() -> None:
    assert usb.parse_attached(DOMAIN_XML) == [
        usb.AttachedUsb(0x0951, 0x1666, 2, 7), usb.AttachedUsb(0x046D, 0x0825, None, None)]


def test_hostdev_xml_and_label() -> None:
    dev = _dev()
    assert "<vendor id='0x0951'/>" in usb.hostdev_xml(dev)
    assert "<address bus='2' device='7'/>" in usb.hostdev_xml(dev)
    assert dev.label == "Kingston DataTraveler 3.0"
    # Producent w nazwie modelu: bez powtórzenia.
    assert UsbDevice("x", 1, 2, "Logitech", "Logitech Webcam", 1, 1, UsbKind.CAMERA).label \
        == "Logitech Webcam"


def test_rules_to_apply() -> None:
    free = _dev()
    busy = _dev(vid=0x046D, pid=0x0825, used_by="vm-b")
    rules = [UsbRule(0x0951, 0x1666, "vm-a"), UsbRule(0x046D, 0x0825, "vm-a")]
    # Wolne urządzenie do działającej maszyny; zajęte zostaje tam, gdzie jest.
    assert usb.rules_to_apply([free, busy], rules, running={"vm-a"}) == [("vm-a", free)]
    # Maszyna z reguły nie działa: nic.
    assert usb.rules_to_apply([free], rules, running={"vm-b"}) == []


def test_settings_keep_usb_rules(tmp_path: Path) -> None:
    path = tmp_path / "settings.toml"
    s = settings.Settings()
    s.set_rule(0x0951, 0x1666, "uuid-a")
    s.set_rule(0x046D, 0x0825, "uuid-b")
    s.set_rule(0x0951, 0x1666, "uuid-c")   # to samo urządzenie: nowa maszyna zamiast starej
    settings.save(s, path)
    loaded = settings.load(path)
    assert loaded.usb_rules == [UsbRule(0x046D, 0x0825, "uuid-b"), UsbRule(0x0951, 0x1666, "uuid-c")]
    loaded.set_rule(0x046D, 0x0825, None)
    assert loaded.rule_for(0x046D, 0x0825) is None


def test_usb_list_states(app: QApplication) -> None:
    from kvimo.ui.usb_tab import UsbList
    lst = UsbList(with_rule=True)
    mine, other, free = _dev(used_by="me"), _dev(vid=1, used_by="vm-b"), _dev(vid=2)
    lst.set_data([mine, other, free], "me", True, {mine.key}, {"vm-b": "Windows 11"})
    rows = {r.dev.vendor_id: r for r in lst.rows}
    assert rows[0x0951].switch.isChecked() and rows[0x0951].rule.isChecked()
    assert not rows[1].switch.isEnabled()                 # używa go inna maszyna
    assert rows[2].switch.isEnabled() and not rows[2].switch.isChecked()
    lst.set_data([free], "me", False, set(), {})
    assert not lst.rows[0].switch.isEnabled()             # maszyna wyłączona


libvirt = pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")


def test_list_host_devices_on_test_driver() -> None:
    from kvimo.core.connection import LibvirtConnection
    with LibvirtConnection.open("test:///default") as conn:
        devices = usb.list_host_devices(conn)
    assert all(d.vendor_id != usb.ROOT_HUB_VENDOR for d in devices)


@pytest.mark.parametrize(("cls", "protocol", "kind"), [
    (3, 1, UsbKind.INPUT),     # klawiatura
    (3, 2, UsbKind.INPUT),     # mysz
    (3, 0, None),              # sterownik LED, przyciski głośności
    (8, 80, UsbKind.STORAGE),
    (14, 0, UsbKind.CAMERA),
    (1, 0, UsbKind.AUDIO),
    (9, 0, None),              # koncentrator
])
def test_interface_kind(cls: int, protocol: int, kind: UsbKind | None) -> None:
    assert usb.interface_kind(cls, protocol) is kind
