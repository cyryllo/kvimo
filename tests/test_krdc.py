"""Programy z Windows w oknie KRDC: ustawienia, wykrywanie końca i wybór programu."""

from __future__ import annotations

import pytest

from kvimo.core import krdc, openapp, rdp, shortcuts
from kvimo.core.wallet import Login
from tests import test_apps_ui
from tests.test_apps_ui import SAVED, UUID

# Ta sama udawana maszyna; przypisanie zamiast importu, bo pyflakes brałby go za nieużywany
flow = test_apps_ui.flow

URL = "rdp://kvimo@10.0.0.5"
OTHER = "[hostpreferences][rdp://jan@pc]"


def test_config_changes_only_one_address() -> None:
    text = f"[General]\na=1\n\n[hostpreferences][{URL}]\nshareMedia=/media\nwidth=9\n\n{OTHER}\nshareMedia=/media\n"
    out = krdc.config(text, URL, "/r/Linux").splitlines()
    start, other = out.index(f"[hostpreferences][{URL}]"), out.index(OTHER)
    assert "shareMedia=/r/Linux" in out[start:other] and "width=9" in out[start:other]
    assert "shareMedia=/media" not in out[:other] and out[other + 1] == "shareMedia=/media"
    assert "resolution=3" in krdc.config("", URL, "")


def test_connection_is_found_by_address_port_and_state() -> None:
    row = "   0: 017AA8C0:9C40 {}:{} {} 00000000:00000000"
    table = "naglowek\n" + row
    assert krdc.connected("192.168.122.100", table.format("647AA8C0", "0D3D", "01"))
    assert not krdc.connected("192.168.122.100", table.format("647AA8C0", "0D3D", "06"))
    assert not krdc.connected("192.168.122.100", table.format("647AA8C0", "0016", "01"))
    assert not krdc.connected("192.168.122.101", table.format("647AA8C0", "0D3D", "01"))


def test_krdc_opens_programs_only_when_it_can(flow, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(openapp.rdp, "open_krdc_session", lambda session: "krdc")
    monkeypatch.setattr(openapp.rdp, "krdc_ready", lambda: True)

    def opened(app: shortcuts.SavedApp = SAVED, login: Login | None = None) -> object:
        return openapp.open_app(None, app, (800, 600), login=login, client="krdc")

    assert opened() == "krdc"
    assert opened(login=Login("Jan Żak", "x")) == "proces"
    assert opened(shortcuts.desktop_session(UUID), Login("Jan", "x")) == "proces"
    monkeypatch.setattr(openapp.rdp, "krdc_ready", lambda: False)
    assert opened() == "proces"
    assert openapp.open_app(None, SAVED, (800, 600)) == "proces"


def test_failed_krdc_is_reported_as_problem() -> None:
    assert rdp.end_problem(krdc.FAILED) is rdp.SessionProblem.OTHER
