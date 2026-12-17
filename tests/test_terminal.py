"""Terminal: klawisze, ekran pyte, sesja w pseudoterminalu i port szeregowy w XML."""

from __future__ import annotations

import time

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from kvimo.core import machines, terminal
from kvimo.ui.terminal_widget import TerminalWidget, key_bytes

NO = Qt.KeyboardModifier.NoModifier
CTRL = Qt.KeyboardModifier.ControlModifier


@pytest.mark.parametrize(("key", "text", "mods", "expected"), [
    (Qt.Key.Key_A, "a", NO, b"a"),
    (Qt.Key.Key_A, "ą", NO, "ą".encode()),
    (Qt.Key.Key_C, "", CTRL, b"\x03"),
    (Qt.Key.Key_Return, "\r", NO, b"\r"),
    (Qt.Key.Key_Up, "", NO, b"\x1b[A"),
    (Qt.Key.Key_Backspace, "", NO, b"\x7f"),
    (Qt.Key.Key_F5, "", NO, b"\x1b[15~"),
    (Qt.Key.Key_Shift, "", NO, b""),
])
def test_key_bytes(key: int, text: str, mods: Qt.KeyboardModifier, expected: bytes) -> None:
    assert key_bytes(key, text, mods) == expected


def test_widget_renders_text_and_selection(app: QApplication) -> None:
    w = TerminalWidget()
    w.resize(800, 300)
    w.feed("zażółć\n\x1b[31mczerwony\x1b[0m\n".encode())
    assert "".join(w.screen.buffer[0][x].data for x in range(6)) == "zażółć"
    assert w.screen.buffer[1][0].fg == "red"
    from PyQt6.QtCore import QPoint
    w._sel_start, w._sel_end = QPoint(0, 0), QPoint(5, 0)
    assert w.selected_text() == "zażółć"
    w.grab()   # rysowanie bez błędów


def test_serial_in_xml() -> None:
    assert terminal.has_serial("<domain><devices><serial type='pty'/></devices></domain>")
    assert not terminal.has_serial("<domain><devices/></domain>")
    parsed = machines.parse_domain_xml("<domain><os/><devices><console type='pty'/></devices></domain>")
    assert parsed.serial


def test_ssh_session_gets_controlling_tty(monkeypatch: pytest.MonkeyPatch) -> None:
    # Zamiast ssh: polecenie, które sprawdza, czy dostało terminal sterujący
    # (bez niego ssh nie zapytałoby o hasło) i rozmiar okna.
    monkeypatch.setattr(terminal, "ssh_command", lambda user, host: [
        "setsid", "-c", "sh", "-c", "tty; stty size; read x; echo got:$x"])
    out: list[bytes] = []
    closed: list[str] = []
    session = terminal.SshSession("u", "h")
    session.start(out.append, closed.append, cols=100, rows=30)
    time.sleep(0.5)
    session.write(b"abc\r")
    deadline = time.monotonic() + 5
    while not closed and time.monotonic() < deadline:
        time.sleep(0.05)
    text = b"".join(out).decode(errors="replace")
    assert "/dev/pts/" in text
    assert "30 100" in text
    assert "got:abc" in text
    assert closed and closed[0] == "exit 0"
