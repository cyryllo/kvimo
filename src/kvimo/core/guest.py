"""Współpraca z systemem w maszynie: kanały agentów SPICE i QEMU.

CO:
- Kanał SPICE (com.redhat.spice.0): wspólny schowek i dopasowanie rozdzielczości
  do okna. W maszynie musi działać spice-vdagent (Linux) albo spice-guest-tools
  z płyty virtio-win (Windows).
- Kanał agenta QEMU (org.qemu.guest_agent.0): m.in. adres IP maszyny w trybie
  "jak zwykła karta", gdzie libvirt nie zna dzierżaw DHCP. W maszynie: qemu-guest-agent.

DLACZEGO stan z XML: działająca maszyna ma przy kanale state='connected', gdy
program w maszynie odpowiada. Dzięki temu okno mówi wprost, czy trzeba coś
doinstalować, zamiast zgadywać.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from kvimo.core import connection
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineState, call, domain_state, lookup

log = logging.getLogger(__name__)

SPICE_CHANNEL = "com.redhat.spice.0"
AGENT_CHANNEL = "org.qemu.guest_agent.0"
SPICE_CHANNEL_XML = (f"<channel type='spicevmc'><target type='virtio' name='{SPICE_CHANNEL}'/>"
                     "</channel>")
AGENT_CHANNEL_XML = (f"<channel type='unix'><target type='virtio' name='{AGENT_CHANNEL}'/>"
                     "</channel>")


@dataclass(frozen=True)
class GuestIntegration:
    spice_graphics: bool        # ekran SPICE (bez niego kanał SPICE nic nie da)
    spice_channel: bool         # kanał w konfiguracji
    spice_connected: bool | None   # None: maszyna nie działa, więc nie wiadomo
    agent_channel: bool
    agent_connected: bool | None


def integration_from(channels: dict[str, str | None], graphics: tuple[str, ...],
                     running: bool) -> GuestIntegration:
    """Stan integracji z odczytanego XML (machines.parse_domain_xml)."""
    def connected(name: str) -> bool | None:
        if not running or name not in channels:
            return None
        return channels[name] == "connected"

    return GuestIntegration(
        spice_graphics="spice" in graphics,
        spice_channel=SPICE_CHANNEL in channels,
        spice_connected=connected(SPICE_CHANNEL),
        agent_channel=AGENT_CHANNEL in channels,
        agent_connected=connected(AGENT_CHANNEL),
    )


def add_channels(conn: LibvirtConnection, uuid: str, *, spice: bool, agent: bool) -> bool:
    """Dodaje brakujące kanały do konfiguracji maszyny.

    Zwraca True, gdy zmiana zadziała dopiero po ponownym uruchomieniu maszyny
    (działająca maszyna nie przyjęła urządzenia na żywo).
    """
    libvirt = connection._load_libvirt()
    dom = lookup(conn, uuid)
    running = domain_state(dom) in (MachineState.RUNNING, MachineState.PAUSED)
    needs_restart = False
    for wanted, xml in ((spice, SPICE_CHANNEL_XML), (agent, AGENT_CHANNEL_XML)):
        if not wanted:
            continue
        call("Dodanie kanału do konfiguracji",
             lambda x=xml: dom.attachDeviceFlags(x, libvirt.VIR_DOMAIN_AFFECT_CONFIG))
        if running:
            try:
                dom.attachDeviceFlags(xml, libvirt.VIR_DOMAIN_AFFECT_LIVE)
            except libvirt.libvirtError as exc:
                log.info("Kanał dopiero po restarcie maszyny: %s", exc.get_error_message())
                needs_restart = True
    return needs_restart
