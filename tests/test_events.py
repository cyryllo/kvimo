"""Testy zdarzeń libvirt na sterowniku testowym test:///default."""

from __future__ import annotations

import queue
import uuid as uuidlib

import pytest

from kvimo.core import events, machines
from kvimo.core.connection import LibvirtConnection
from kvimo.core.events import EventSubscription, MachineEvent, MachineEventKind

libvirt = pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")

TIMEOUT = 5  # s; zdarzenia sterownika testowego przychodzą w milisekundach


def test_event_kind() -> None:
    assert events.event_kind(libvirt, libvirt.VIR_DOMAIN_EVENT_DEFINED) is MachineEventKind.ADDED
    assert events.event_kind(libvirt, libvirt.VIR_DOMAIN_EVENT_UNDEFINED) is MachineEventKind.REMOVED
    assert events.event_kind(libvirt, libvirt.VIR_DOMAIN_EVENT_STARTED) is MachineEventKind.CHANGED


def test_is_crash() -> None:
    stopped = libvirt.VIR_DOMAIN_EVENT_STOPPED
    assert events.is_crash(libvirt, stopped, libvirt.VIR_DOMAIN_EVENT_STOPPED_FAILED)
    assert events.is_crash(libvirt, stopped, libvirt.VIR_DOMAIN_EVENT_STOPPED_CRASHED)
    assert not events.is_crash(libvirt, stopped, libvirt.VIR_DOMAIN_EVENT_STOPPED_SHUTDOWN)
    assert not events.is_crash(libvirt, stopped, libvirt.VIR_DOMAIN_EVENT_STOPPED_DESTROYED)
    # Ta sama liczba szczegółu przy innym zdarzeniu (np. starcie) to nie awaria.
    assert not events.is_crash(libvirt, libvirt.VIR_DOMAIN_EVENT_STARTED,
                               libvirt.VIR_DOMAIN_EVENT_STOPPED_FAILED)


def _next_for(q: "queue.Queue[MachineEvent]", name: str) -> MachineEvent:
    """Następne zdarzenie dla danej maszyny (inne testy mogą dorzucać swoje)."""
    while True:
        ev = q.get(timeout=TIMEOUT)
        if ev.name == name:
            return ev


def test_lifecycle_events_arrive() -> None:
    received: queue.Queue[MachineEvent] = queue.Queue()
    name = f"kvimo-test-{uuidlib.uuid4().hex[:8]}"
    xml = (f"<domain type='test'><name>{name}</name><memory unit='MiB'>256</memory>"
           "<vcpu>1</vcpu><os><type>hvm</type></os></domain>")
    with LibvirtConnection.open("test:///default") as conn:
        sub = EventSubscription(conn, received.put)
        try:
            uuid = conn.raw.defineXML(xml).UUIDString()
            assert _next_for(received, name).kind is MachineEventKind.ADDED
            machines.start(conn, uuid)
            ev = _next_for(received, name)
            assert ev.kind is MachineEventKind.CHANGED
            assert ev.uuid == uuid
            machines.force_off(conn, uuid)
            assert _next_for(received, name).kind is MachineEventKind.CHANGED
            machines.delete(conn, uuid)
            assert _next_for(received, name).kind is MachineEventKind.REMOVED
        finally:
            sub.close()


def test_close_is_safe_twice() -> None:
    with LibvirtConnection.open("test:///default") as conn:
        sub = EventSubscription(conn, lambda ev: None, on_closed=lambda reason: None)
        sub.close()
        sub.close()
