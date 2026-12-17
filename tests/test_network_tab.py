"""Zakładka Sieć: wybór rodzaju połączenia karty i stan przycisków."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from kvimo.core.machines import NetworkKind
from kvimo.core.networks import NetworkSummary, Nic, NicTarget
from kvimo.hw.hostnet import HostInterface, IfaceKind
from kvimo.ui.network_tab import NetworkView, NicCard

NETS = [NetworkSummary("default", NetworkKind.NAT, True, True, "192.168.122.0/24", True, ("a",)),
        NetworkSummary("lab", NetworkKind.INTERNAL, True, True, "192.168.100.0/24", True, ())]
WIRED = HostInterface("enp5s0", IfaceKind.ETHERNET, ("192.168.0.142/24",))


def _view(uplink: HostInterface = WIRED, bridge: bool = False) -> NetworkView:
    return NetworkView([], NETS, uplink, bridge, bridge, "10.10.10.0/24", False, True)


def test_current_mode_selected_and_apply_only_on_change(app: QApplication) -> None:
    card = NicCard(1, Nic("52:54:00:00:00:01", "network", "default", "virtio", ("192.168.122.5",)),
                   _view(), removable=False)
    assert card.t_nat.isChecked()
    assert not card.b_apply.isEnabled()            # nic się nie zmieniło
    card.t_internal.click()
    assert card.target() == NicTarget("network", "lab")
    assert card.b_apply.isEnabled()


def test_bridge_quick_and_full(app: QApplication) -> None:
    card = NicCard(1, Nic("m", "network", "default", "virtio"), _view(), removable=True)
    card.t_bridge.click()
    card.r_quick.setChecked(True)
    assert card.target() == NicTarget("direct", "enp5s0")
    card.r_full.setChecked(True)
    assert card.target() is None                   # mostu jeszcze nie ma
    assert card.b_make_bridge.isVisibleTo(card)
    with_bridge = NicCard(1, Nic("m", "network", "default", "virtio"),
                          _view(HostInterface("kvimobr0", IfaceKind.BRIDGE, (), ("enp5s0",)), True),
                          removable=False)
    with_bridge.t_bridge.click()
    with_bridge.r_full.setChecked(True)
    assert with_bridge.target() == NicTarget("bridge", "kvimobr0")
    with_bridge.r_quick.setChecked(True)
    assert with_bridge.target() == NicTarget("direct", "enp5s0")   # karta fizyczna z mostu


def test_bridge_disabled_on_wifi(app: QApplication) -> None:
    card = NicCard(1, Nic("m", "network", "default", "virtio"),
                   _view(HostInterface("wlp2s0", IfaceKind.WIFI, ())), removable=False)
    assert not card.t_bridge.isEnabled()
    assert "Wi-Fi" in card.t_bridge.accessibleName()
