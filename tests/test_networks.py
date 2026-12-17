"""Testy sieci na sterowniku testowym (ma działającą sieć "default")."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from kvimo.core import networks
from kvimo.core.connection import LibvirtConnection
from kvimo.core.networks import NetworkStatus


@pytest.mark.parametrize(("xml", "expected"), [
    ("<network><ip address='192.168.122.1' netmask='255.255.255.0'/></network>", "192.168.122.0/24"),
    ("<network><ip address='10.10.10.1' prefix='24'/></network>", "10.10.10.0/24"),
    ("<network><ip address='10.0.0.1' prefix='16'/></network>", "10.0.0.1/16"),
    ("<network/>", ""),
])
def test_subnet_of(xml: str, expected: str) -> None:
    assert networks.subnet_of(xml) == expected


pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")


@pytest.fixture
def conn() -> Iterator[LibvirtConnection]:
    with LibvirtConnection.open("test:///default") as c:
        yield c


def test_missing_network(conn: LibvirtConnection) -> None:
    assert networks.network_info(conn, "kvimo-test-brak").status is NetworkStatus.MISSING


def test_enable_inactive_network(conn: LibvirtConnection) -> None:
    name = "kvimo-test-net"
    net = conn.raw.networkDefineXML(
        f"<network><name>{name}</name><bridge name='kvtest0'/>"
        "<ip address='10.77.0.1' prefix='24'/></network>")
    try:
        info = networks.network_info(conn, name)
        assert info.status is NetworkStatus.INACTIVE and not info.active
        assert info.subnet == "10.77.0.0/24"
        networks.enable_network(conn, name)
        info = networks.network_info(conn, name)
        assert info.status is NetworkStatus.READY and info.active and info.autostart
    finally:
        if net.isActive():
            net.destroy()
        net.undefine()
