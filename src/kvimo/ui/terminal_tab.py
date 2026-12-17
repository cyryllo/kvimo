"""Zakładka "Terminal": konsola szeregowa albo SSH do wybranej maszyny (makieta: Zakładka Terminal).

Zakładka sama prowadzi sesję (TerminalSession z kvimo.core.terminal). Otwieranie
konsoli idzie w wątku tła (okno.run_task), a dane z wątków sesji wracają do
wątku okna sygnałami Qt.
"""

from __future__ import annotations

import getpass
import logging
from typing import Any

from PyQt6.QtCore import QCoreApplication, QObject, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QButtonGroup, QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from kvimo.core import terminal
from kvimo.ui import icons, theme
from kvimo.ui.dialogs import ErrorDialog, show_error
from kvimo.ui.terminal_widget import TerminalWidget

log = logging.getLogger(__name__)


def _tr(text: str) -> str:
    return QCoreApplication.translate("terminal", text)


class _Bridge(QObject):
    data = pyqtSignal(bytes)
    closed = pyqtSignal(str)


def _button(text: str, shape: str, primary: bool = False, checkable: bool = False) -> QPushButton:
    b = QPushButton(icons.icon(shape, on_accent=primary), text) if shape else QPushButton(text)
    b.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
    if primary:
        b.setProperty("primary", True)
    b.setCheckable(checkable)
    return b


class TerminalTab(QWidget):
    add_serial_requested = pyqtSignal()

    def __init__(self, window: Any) -> None:
        super().__init__()
        self._window = window            # MainWindow: connection, run_task
        self._session: Any = None
        self._uuid = ""
        self._has_serial = False
        self._windows = False
        self._bridge = _Bridge(self)
        self._bridge.data.connect(self._on_data)
        self._bridge.closed.connect(self._on_closed)

        col = QVBoxLayout(self)
        col.setContentsMargins(0, theme.METRICS.gap, 0, 0)
        col.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.b_serial = QPushButton(_tr("Konsola szeregowa"), objectName="choice")
        self.b_ssh = QPushButton(_tr("SSH"), objectName="choice")
        self.mode = QButtonGroup(self)
        for b in (self.b_serial, self.b_ssh):
            b.setCheckable(True)
            b.setMinimumHeight(theme.METRICS.button_min_height)
            self.mode.addButton(b)
            top.addWidget(b)
        self.b_serial.setChecked(True)
        self.mode.buttonClicked.connect(self._update)
        top.addSpacing(12)
        self.user = QLineEdit(getpass.getuser())
        self.user.setPlaceholderText(_tr("użytkownik"))
        self.user.setMaximumWidth(160)
        self.address = QComboBox()
        self.address.setEditable(True)
        self.address.setMinimumWidth(180)
        top.addWidget(self.user)
        top.addWidget(self.address)
        top.addStretch(1)
        self.b_connect = _button(_tr("Połącz"), "play", primary=True)
        self.b_connect.clicked.connect(self.connect_session)
        self.b_disconnect = _button(_tr("Rozłącz"), "close")
        self.b_disconnect.clicked.connect(self.disconnect_session)
        self.b_add_serial = _button(_tr("Dodaj konsolę szeregową"), "plus")
        self.b_add_serial.clicked.connect(self.add_serial_requested)
        top.addWidget(self.b_add_serial)
        top.addWidget(self.b_connect)
        top.addWidget(self.b_disconnect)
        col.addLayout(top)

        self.status = QLabel(objectName="muted")
        self.status.setWordWrap(True)
        col.addWidget(self.status)
        self.term = TerminalWidget()
        self.term.send.connect(self._send)
        self.term.resized.connect(self._resized)
        col.addWidget(self.term, 1)
        self.note = QLabel(objectName="cardNote")
        self.note.setWordWrap(True)
        self.note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        col.addWidget(self.note)
        self._running = False
        self._update()

    # --- stan maszyny ---------------------------------------------------------------

    def set_machine(self, uuid: str, running: bool, has_serial: bool, windows: bool,
                    addresses: list[str]) -> None:
        if uuid != self._uuid:
            self.disconnect_session()
            self.term.reset()
            self._uuid = uuid
            if windows:
                self.b_ssh.setChecked(True)   # konsola szeregowa nic nie da w Windows
        if self._running and not running:
            self.disconnect_session()
        self._running, self._has_serial, self._windows = running, has_serial, windows
        current = self.address.currentText()
        self.address.blockSignals(True)
        self.address.clear()
        self.address.addItems(addresses)
        if current and current not in addresses:
            self.address.setEditText(current)
        self.address.blockSignals(False)
        self._update()

    def _update(self) -> None:
        ssh = self.b_ssh.isChecked()
        connected = self._session is not None
        self.user.setVisible(ssh)
        self.address.setVisible(ssh)
        self.b_add_serial.setVisible(not ssh and not self._has_serial)
        self.b_connect.setVisible(not connected)
        self.b_connect.setEnabled(self._running and (ssh or self._has_serial))
        self.b_disconnect.setVisible(connected)
        self.b_serial.setEnabled(not connected)
        self.b_ssh.setEnabled(not connected)
        if not connected:
            if not self._running:
                self.status.setText(_tr("Maszyna jest wyłączona. Terminal działa, gdy maszyna działa."))
            elif not ssh and not self._has_serial:
                self.status.setText(_tr("Ta maszyna nie ma konsoli szeregowej. Możesz ją dodać; "
                                        "zadziała po ponownym uruchomieniu maszyny."))
            elif ssh and not self.address.count():
                self.status.setText(_tr("Program nie zna jeszcze adresu maszyny. Wpisz go albo "
                                        "poczekaj, aż system w maszynie połączy się z siecią."))
            else:
                self.status.setText(_tr("Kliknij „Połącz”."))
        hints = [_tr("Konsola szeregowa działa także bez sieci w maszynie. SSH daje kolory, "
                     "kopiowanie i wklejanie.")]
        if not ssh and not self._windows:
            hints.append(_tr("Jeśli konsola milczy, włącz ją w maszynie z Linuksem:\n"
                             "sudo systemctl enable --now serial-getty@ttyS0.service"))
        hints.append(_tr("Kopiowanie: zaznacz myszą i naciśnij Ctrl+Shift+C. Wklejanie: "
                         "Ctrl+Shift+V."))
        self.note.setText("\n".join(hints))

    # --- sesja ------------------------------------------------------------------------

    def connect_session(self) -> None:
        conn = self._window.connection
        if conn is None or not self._uuid or self._session is not None:
            return
        self.term.reset()
        cols, rows = self.term.size_in_cells()
        bridge = self._bridge
        if self.b_ssh.isChecked():
            user, host = self.user.text().strip(), self.address.currentText().strip()
            if not host:
                return
            session = terminal.SshSession(user, host)
            try:
                session.start(bridge.data.emit, bridge.closed.emit, cols, rows)
            except terminal.SshMissing as exc:
                ErrorDialog(self, _tr("Brakuje programu"),
                            _tr("Zainstaluj pakiet openssh-client:\nsudo apt install openssh-client"),
                            str(exc)).exec()
                return
            self._session = session
            self.status.setText(_tr("Połączono z {host} jako {user}. Adres odczytany z maszyny.")
                                .format(host=host, user=user or getpass.getuser()))
            self._update()
            self.term.setFocus()
            return

        uuid = self._uuid
        session = terminal.SerialConsole(conn, uuid)

        def work() -> None:
            terminal.require_running_serial(conn, uuid)
            session.start(bridge.data.emit, bridge.closed.emit)

        def done(_r: object) -> None:
            if self._uuid != uuid:     # w międzyczasie wybrano inną maszynę
                session.close()
                return
            self._session = session
            self.status.setText(_tr("Połączono z konsolą szeregową maszyny. Naciśnij Enter, "
                                    "jeśli nic nie widać."))
            self._update()
            self.term.setFocus()

        self._window.run_task(work, done, lambda exc: show_error(
            self, exc, _tr("Nie udało się otworzyć konsoli")))

    def disconnect_session(self) -> None:
        session, self._session = self._session, None
        if session is not None:
            session.close()
        self._update()

    def _send(self, data: bytes) -> None:
        if self._session is not None:
            self._session.write(data)

    def _resized(self, cols: int, rows: int) -> None:
        if self._session is not None:
            self._session.resize(cols, rows)

    def _on_data(self, data: bytes) -> None:
        self.term.feed(data)

    def _on_closed(self, reason: str) -> None:
        log.info("Terminal zamknięty: %s", reason)
        if self._session is not None:
            self._session = None
            self.status.setText(_tr("Połączenie zakończone."))
            self._update()
