"""Testy połączenia z libvirt.

Część działa wszędzie (udawana biblioteka libvirt), a część wymaga prawdziwego
libvirt-python i używa sterownika testowego test:///default, bez prawdziwych maszyn.
"""

from __future__ import annotations

import types

import pytest

from kvimo.core import connection
from kvimo.core.connection import (
    ConnectionFailed, ConnectionProblem, LibvirtConnection, classify_error, format_version,
)

# --- logika bez libvirt ----------------------------------------------------


def test_format_version() -> None:
    assert format_version(9_002_000) == "9.2.0"
    assert format_version(11_003_001) == "11.3.1"
    assert format_version(2) == "0.0.2"


@pytest.mark.parametrize(("names", "message", "expected"), [
    ({"VIR_ERR_AUTH_UNAVAILABLE"},
     "authentication unavailable: no polkit agent available to authenticate action",
     ConnectionProblem.PERMISSION_DENIED),
    ({"VIR_ERR_SYSTEM_ERROR"},
     "Failed to connect socket to '/var/run/libvirt/libvirt-sock': Permission denied",
     ConnectionProblem.PERMISSION_DENIED),
    ({"VIR_ERR_SYSTEM_ERROR"},
     "Failed to connect socket to '/var/run/libvirt/libvirt-sock': No such file or directory",
     ConnectionProblem.SERVICE_UNAVAILABLE),
    ({"VIR_ERR_NO_CONNECT"}, "no connection driver available for qemu:///system",
     ConnectionProblem.SERVICE_UNAVAILABLE),
    ({"VIR_ERR_INTERNAL_ERROR"}, "something odd", ConnectionProblem.UNKNOWN),
    (set(), "", ConnectionProblem.UNKNOWN),
])
def test_classify_error(names: set[str], message: str, expected: ConnectionProblem) -> None:
    assert classify_error(names, message) is expected


def _fake_libvirt(open_impl):  # noqa: ANN001, ANN202
    """Najmniejsza udawana biblioteka libvirt potrzebna w LibvirtConnection.open()."""

    class FakeError(Exception):
        def __init__(self, code: int, message: str) -> None:
            super().__init__(message)
            self._code, self._message = code, message

        def get_error_code(self) -> int:
            return self._code

        def get_error_message(self) -> str:
            return self._message

    mod = types.SimpleNamespace(
        libvirtError=FakeError,
        VIR_ERR_SYSTEM_ERROR=38,
        VIR_ERR_AUTH_FAILED=45,
        open=None,
    )
    mod.open = lambda uri: open_impl(mod, uri)
    return mod


def test_open_maps_libvirt_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(mod, _uri):  # noqa: ANN001, ANN202
        raise mod.libvirtError(45, "authentication failed")

    monkeypatch.setattr(connection, "_load_libvirt", lambda: _fake_libvirt(fail))
    with pytest.raises(ConnectionFailed) as info:
        LibvirtConnection.open("qemu:///system")
    assert info.value.problem is ConnectionProblem.PERMISSION_DENIED
    assert "authentication failed" in info.value.details


def test_open_reads_versions(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeConn:
        closed = False

        def getURI(self) -> str: return "qemu:///system"  # noqa: N802, E704
        def getType(self) -> str: return "QEMU"  # noqa: N802, E704
        def getVersion(self) -> int: return 9_002_000  # noqa: N802, E704
        def getLibVersion(self) -> int: return 11_003_000  # noqa: N802, E704
        def close(self) -> None: self.closed = True  # noqa: E704

    fake = FakeConn()
    monkeypatch.setattr(connection, "_load_libvirt", lambda: _fake_libvirt(lambda m, u: fake))
    conn = LibvirtConnection.open()
    assert conn.info.hypervisor == "QEMU"
    assert conn.info.hypervisor_version == "9.2.0"
    assert conn.info.libvirt_version == "11.3.0"
    conn.close()
    assert fake.closed


def test_missing_library_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_lib():  # noqa: ANN202
        raise ConnectionFailed(ConnectionProblem.LIBRARY_MISSING, "No module named 'libvirt'")

    monkeypatch.setattr(connection, "_load_libvirt", no_lib)
    with pytest.raises(ConnectionFailed) as info:
        LibvirtConnection.open()
    assert info.value.problem is ConnectionProblem.LIBRARY_MISSING


# --- prawdziwy libvirt, sterownik testowy ---------------------------------

def test_connect_to_test_driver() -> None:
    pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")
    with LibvirtConnection.open("test:///default") as conn:
        assert conn.info.uri == "test:///default"
        assert conn.info.hypervisor  # sterownik testowy zwraca "TEST"
        assert conn.info.libvirt_version.count(".") == 2


def test_bad_uri_gives_readable_error() -> None:
    pytest.importorskip("libvirt", reason="brak libvirt-python (python3-libvirt)")
    with pytest.raises(ConnectionFailed) as info:
        LibvirtConnection.open("test:///nie/ma/takiego/pliku.xml")
    assert info.value.details
