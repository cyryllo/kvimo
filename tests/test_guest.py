"""Kanały agentów SPICE i QEMU: odczyt z XML, stan karty i dodawanie na sterowniku testowym."""

from __future__ import annotations

import pytest
from PyQt6.QtWidgets import QApplication

from kvimo.core import guest, machines
from kvimo.core.machines import MachineDetails, MachineInfo, MachineState

XML = """<domain><name>x</name><os><type>hvm</type></os><devices>
<graphics type='spice'/>
<channel type='spicevmc'><target type='virtio' name='com.redhat.spice.0' state='connected'/></channel>
<channel type='unix'><target type='virtio' name='org.qemu.guest_agent.0' state='disconnected'/></channel>
</devices></domain>"""


def test_channels_parsed() -> None:
    parsed = machines.parse_domain_xml(XML)
    assert parsed.channels == {guest.SPICE_CHANNEL: "connected", guest.AGENT_CHANNEL: "disconnected"}
    assert parsed.graphics == ("spice",)
    g = guest.integration_from(parsed.channels, parsed.graphics, running=True)
    assert g.spice_connected is True and g.agent_connected is False
    off = guest.integration_from(parsed.channels, parsed.graphics, running=False)
    assert off.spice_channel and off.spice_connected is None


def _details(channels: dict, graphics: tuple, state: MachineState, os_id: str | None = None) -> MachineDetails:
    info = MachineInfo("u", "m", state, 1, 1024)
    return MachineDetails(info, (), (), False, False, os_id, channels, graphics)


@pytest.mark.parametrize(("channels", "graphics", "state", "pill", "button"), [
    ({guest.SPICE_CHANNEL: "connected", guest.AGENT_CHANNEL: "connected"}, ("spice",),
     MachineState.RUNNING, "Działa", False),
    ({guest.SPICE_CHANNEL: "disconnected", guest.AGENT_CHANNEL: None}, ("spice",),
     MachineState.RUNNING, "Brakuje programu w maszynie", False),
    ({}, ("spice",), MachineState.SHUTOFF, "Wyłączone", True),
    ({}, ("vnc",), MachineState.SHUTOFF, "", False),
])
def test_guest_card(app: QApplication, channels: dict, graphics: tuple, state: MachineState,
                    pill: str, button: bool) -> None:
    from kvimo.ui.vm_details import GuestCard
    card = GuestCard()
    card.set_details(_details(channels, graphics, state))
    assert card.pill.text() == pill
    assert card.enable.isVisibleTo(card) is button


def test_windows_hint(app: QApplication) -> None:
    from kvimo.ui.vm_details import GuestCard
    card = GuestCard()
    card.set_details(_details({guest.SPICE_CHANNEL: None}, ("spice",), MachineState.RUNNING,
                              "http://microsoft.com/win/11"))
    assert "virtio-win-guest-tools" in card.text.text()


libvirt = pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")


def test_add_channels_on_test_driver() -> None:
    from kvimo.core.connection import LibvirtConnection
    with LibvirtConnection.open("test:///default") as conn:
        xml = ("<domain type='test'><name>kvimo-test-guest</name><memory unit='MiB'>256</memory>"
               "<vcpu>1</vcpu><os><type>hvm</type></os><devices><graphics type='spice'/>"
               "</devices></domain>")
        uuid = conn.raw.defineXML(xml).UUIDString()
        try:
            try:
                guest.add_channels(conn, uuid, spice=True, agent=True)
            except machines.MachineError as exc:
                pytest.skip(f"sterownik testowy nie obsługuje dodawania urządzeń: {exc.details}")
            channels = machines.get_details(conn, uuid).channels
            assert guest.SPICE_CHANNEL in channels and guest.AGENT_CHANNEL in channels
        finally:
            conn.raw.lookupByUUIDString(uuid).undefine()
