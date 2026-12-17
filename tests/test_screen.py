"""Testy zrzutu ekranu na sterowniku testowym (oddaje stały obrazek PNG)."""

from __future__ import annotations

import pytest

from kvimo.core import screen
from kvimo.core.connection import LibvirtConnection
from kvimo.core.machines import MachineError, MachineProblem

pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")


@pytest.fixture
def conn():  # noqa: ANN201
    with LibvirtConnection.open("test:///default") as c:
        yield c


def _vm(conn: LibvirtConnection, name: str) -> str:
    xml = (f"<domain type='test'><name>{name}</name><memory unit='MiB'>256</memory>"
           "<vcpu>1</vcpu><os><type>hvm</type></os></domain>")
    return conn.raw.defineXML(xml).UUIDString()


def test_screenshot_of_running_machine(conn: LibvirtConnection) -> None:
    uuid = _vm(conn, "kvimo-test-screen-on")
    dom = conn.raw.lookupByUUIDString(uuid)
    dom.create()
    try:
        shot = screen.take_screenshot(conn, uuid)
        assert shot.mime == "image/png"
        assert shot.data.startswith(b"\x89PNG")
    finally:
        dom.destroy()
        dom.undefine()


def test_screenshot_of_stopped_machine_is_refused(conn: LibvirtConnection) -> None:
    uuid = _vm(conn, "kvimo-test-screen-off")
    try:
        with pytest.raises(MachineError) as info:
            screen.take_screenshot(conn, uuid)
        assert info.value.problem is MachineProblem.WRONG_STATE
    finally:
        conn.raw.lookupByUUIDString(uuid).undefine()


def test_failed_screenshot_is_logged_quietly(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    import libvirt

    from kvimo.core.machines import call

    def broken() -> None:
        raise libvirt.libvirtError("Unable to write to monitor: Broken pipe")

    with caplog.at_level(logging.DEBUG), pytest.raises(MachineError):
        call("Zrzut ekranu", broken, quiet=True)
    assert all(r.levelno == logging.DEBUG for r in caplog.records)
    caplog.clear()
    with caplog.at_level(logging.DEBUG), pytest.raises(MachineError):
        call("Start", broken)
    assert any(r.levelno == logging.WARNING for r in caplog.records)
