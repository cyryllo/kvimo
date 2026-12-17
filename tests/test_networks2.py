"""Etap 2: sieci wirtualne, karty maszyn, sieć hosta i plan mostu (bez zmian w systemie)."""

from __future__ import annotations

import ipaddress
from pathlib import Path

import pytest

from kvimo.core import hostbridge, networks
from kvimo.core.machines import NetworkKind
from kvimo.core.networks import NetworkProblem, NicTarget
from kvimo.hw import hostnet

HOME = [ipaddress.ip_network("192.168.0.0/24"), ipaddress.ip_network("172.17.0.0/16"),
        ipaddress.ip_network("192.168.122.0/24")]


def test_suggest_subnet_avoids_host_networks() -> None:
    assert networks.suggest_subnet(HOME) == "192.168.100.0/24"
    taken = HOME + [ipaddress.ip_network("192.168.100.0/22")]
    assert networks.suggest_subnet(taken) == "192.168.110.0/24"


def test_network_xml() -> None:
    nat = networks.network_xml("lab", True, "10.10.10.0/24", True)
    assert "<forward mode='nat'/>" in nat
    assert "address='10.10.10.1' prefix='24'" in nat
    assert "start='10.10.10.2' end='10.10.10.254'" in nat
    internal = networks.network_xml("lab", False, "10.10.10.0/24", False)
    assert "<forward" not in internal and "<dhcp>" not in internal
    assert networks.network_kind_of(internal) is NetworkKind.INTERNAL
    assert networks.network_kind_of(nat) is NetworkKind.NAT


def test_interface_xml_and_target_change() -> None:
    assert "<source dev='enp5s0' mode='bridge'/>" in networks.interface_xml(
        NicTarget("direct", "enp5s0"), "e1000e")
    import xml.etree.ElementTree as ET
    nic = ET.fromstring("<interface type='network'><mac address='52:54:00:aa:bb:cc'/>"
                        "<source network='default'/><target dev='vnet0'/><model type='virtio'/>"
                        "<address type='pci' bus='0x01'/></interface>")
    out = networks._with_target(nic, NicTarget("bridge", "kvimobr0"))
    assert out.startswith("<interface type=\"bridge\"")
    assert "<source bridge=\"kvimobr0\" />" in out and "vnet0" not in out
    assert "52:54:00:aa:bb:cc" in out and "bus=\"0x01\"" in out   # MAC i adres PCI zostają


def test_iface_kind(tmp_path: Path) -> None:
    (tmp_path / "wlp2s0" / "wireless").mkdir(parents=True)
    (tmp_path / "br0" / "bridge").mkdir(parents=True)
    (tmp_path / "enp5s0" / "device").mkdir(parents=True)
    (tmp_path / "veth1").mkdir()
    assert hostnet.iface_kind("wlp2s0", tmp_path) is hostnet.IfaceKind.WIFI
    assert hostnet.iface_kind("br0", tmp_path) is hostnet.IfaceKind.BRIDGE
    assert hostnet.iface_kind("enp5s0", tmp_path) is hostnet.IfaceKind.ETHERNET
    assert hostnet.iface_kind("veth1", tmp_path) is hostnet.IfaceKind.VIRTUAL


def test_bridge_commands_keep_mac_and_old_connection() -> None:
    cmds = hostbridge.build_commands("nmcli", "enp5s0", "9c:6b:00:7d:f7:6f", "OLD-UUID")
    flat = [" ".join(c) for c in cmds]
    assert "bridge.mac-address 9c:6b:00:7d:f7:6f" in flat[0]
    assert "master kvimobr0" in flat[1] and "ifname enp5s0" in flat[1]
    assert flat[2] == "nmcli connection modify OLD-UUID connection.autoconnect no"
    assert flat[3].endswith("connection up kvimo-most-karta")
    undo = [" ".join(c) for c in hostbridge.undo_commands("nmcli", "OLD-UUID")]
    assert undo[0].endswith("OLD-UUID connection.autoconnect yes")
    assert undo[1].endswith("connection up OLD-UUID")
    assert "delete kvimo-most-karta" in undo[2] and "delete kvimo-most" in undo[3]


def test_bridge_refused_on_wifi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hostbridge, "_nmcli", lambda: "nmcli")
    monkeypatch.setattr(hostbridge, "uplink",
                        lambda: hostnet.HostInterface("wlp2s0", hostnet.IfaceKind.WIFI, ()))
    with pytest.raises(hostbridge.BridgeProblem) as info:
        hostbridge.plan()
    assert info.value.reason == "wifi"


def test_failed_bridge_rolls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []

    def fake_run(args: list[str], timeout: int = 15) -> str:
        ran.append(" ".join(args))
        if "up kvimo-most-karta" in ran[-1]:
            raise hostbridge.BridgeProblem("failed", "brak DHCP")
        return ""

    monkeypatch.setattr(hostbridge, "_run", fake_run)
    monkeypatch.setattr(hostbridge, "_nmcli", lambda: "nmcli")
    plan = hostbridge.BridgePlan("enp5s0", "aa", "OLD", "Wired",
                                 hostbridge.build_commands("nmcli", "enp5s0", "aa", "OLD"))
    with pytest.raises(hostbridge.BridgeProblem):
        hostbridge.apply(plan)
    # Po błędzie: stare połączenie znów startuje samo i jest włączone, most usunięty.
    assert ran[-4:] == [" ".join(c) for c in hostbridge.undo_commands("nmcli", "OLD")]
    assert hostbridge.saved_plan() == plan    # zapis do cofnięcia jest w katalogu ustawień (testowym)


libvirt = pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")


def test_create_list_delete_network_on_test_driver() -> None:
    from kvimo.core.connection import LibvirtConnection
    with LibvirtConnection.open("test:///default") as conn:
        networks.create_network(conn, "kvimo-test-lab", False, "10.77.77.0/24", True, HOME)
        try:
            lab = next(n for n in networks.list_networks(conn) if n.name == "kvimo-test-lab")
            assert lab.kind is NetworkKind.INTERNAL and lab.dhcp and lab.active and lab.autostart
            with pytest.raises(NetworkProblem) as info:
                networks.create_network(conn, "kvimo-test-2", True, "10.77.77.128/25", True, HOME)
            assert info.value.reason == "overlap"
            with pytest.raises(NetworkProblem) as info:
                networks.create_network(conn, "zła nazwa", True, "10.88.0.0/24", True, HOME)
            assert info.value.reason == "name"
        finally:
            networks.delete_network(conn, "kvimo-test-lab")
        assert "kvimo-test-lab" not in {n.name for n in networks.list_networks(conn)}
