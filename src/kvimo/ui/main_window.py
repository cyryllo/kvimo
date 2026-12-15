"""Okno główne (etap 0): górny pasek i karta ze stanem połączenia z libvirt.

Lista maszyn i szczegóły dojdą w etapie 1 według mockupu w docs/.
"""

from __future__ import annotations

import sys
from importlib import resources

from PyQt6.QtCore import QObject, Qt, QThread, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QCloseEvent, QIcon
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QMainWindow, QPlainTextEdit, QPushButton,
    QVBoxLayout, QWidget,
)

from kvimo.core.connection import (
    DEFAULT_URI, ConnectionFailed, ConnectionInfo, ConnectionProblem, LibvirtConnection,
)
from kvimo.ui import theme


def app_icon() -> QIcon:
    """Ikona programu z pliku SVG w pakiecie."""
    path = resources.files("kvimo.resources").joinpath("kvimo.svg")
    return QIcon(str(path))


class _ConnectWorker(QObject):
    """Łączy się z libvirt w wątku tła, żeby okno się nie zawiesiło.

    DLACZEGO osobny wątek: libvirt.open() potrafi czekać kilka sekund
    (np. na usługę albo na polkit), a wątek okna musi cały czas odpowiadać.
    """

    succeeded = pyqtSignal(object)  # LibvirtConnection
    failed = pyqtSignal(object)     # ConnectionFailed
    finished = pyqtSignal()

    def __init__(self, uri: str) -> None:
        super().__init__()
        self._uri = uri

    @pyqtSlot()
    def run(self) -> None:
        try:
            conn = LibvirtConnection.open(self._uri)
        except ConnectionFailed as exc:
            self.failed.emit(exc)
        else:
            self.succeeded.emit(conn)
        finally:
            self.finished.emit()


class MainWindow(QMainWindow):
    """Okno główne. Nie woła libvirt bezpośrednio, tylko przez kvimo.core."""

    def __init__(self, uri: str = DEFAULT_URI, *, autoconnect: bool = True) -> None:
        super().__init__()
        self._uri = uri
        self._connection: LibvirtConnection | None = None
        self._thread: QThread | None = None
        self._worker: _ConnectWorker | None = None

        self.setWindowTitle("Kvimo")
        self.setWindowIcon(app_icon())
        self.resize(1100, 720)

        central = QWidget(objectName="central")
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_header())
        layout.addWidget(self._build_body(), 1)
        self.setCentralWidget(central)

        if autoconnect:
            self.connect_libvirt()

    # --- budowa okna -------------------------------------------------------

    def _build_header(self) -> QWidget:
        header = QFrame(objectName="header")
        row = QHBoxLayout(header)
        row.setContentsMargins(20, 12, 20, 12)
        row.setSpacing(10)

        size = theme.METRICS.icon_brand
        icon = QLabel()
        icon.setPixmap(app_icon().pixmap(size, size))
        row.addWidget(icon)
        row.addWidget(QLabel("Kvimo", objectName="brand"))
        row.addStretch(1)

        self._status_dot = QLabel(objectName="statusDot")
        self._status_text = QLabel(objectName="statusText")
        row.addWidget(self._status_dot)
        row.addWidget(self._status_text)
        return header

    def _build_body(self) -> QWidget:
        body = QWidget()
        outer = QVBoxLayout(body)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.addStretch(1)

        # Stała szerokość: przy zawijanym tekście Qt liczy wtedy poprawnie
        # wysokość karty i nie ucina ostatniej linii.
        card = QFrame(objectName="card")
        card.setFixedWidth(theme.METRICS.card_width)
        col = QVBoxLayout(card)
        col.setContentsMargins(28, 24, 28, 24)
        col.setSpacing(10)

        self._title = QLabel(objectName="cardTitle")
        self._body = QLabel(objectName="cardBody")
        self._hint = QLabel(objectName="cardHint")
        for label in (self._title, self._body, self._hint):
            # Zwykły tekst: adresy i komunikaty błędów nie mogą być czytane jako HTML.
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        col.addWidget(self._title)
        col.addWidget(self._body)
        col.addWidget(self._hint)

        # Szczegóły techniczne schowane pod przyciskiem, zgodnie z planem.
        self._details = QPlainTextEdit(objectName="details")
        self._details.setReadOnly(True)
        self._details.setFont(theme.monospace_font())
        self._details.setMaximumHeight(120)
        self._details.hide()
        col.addWidget(self._details)

        buttons = QHBoxLayout()
        self._details_button = QPushButton(self.tr("Pokaż szczegóły"))
        self._details_button.clicked.connect(self._toggle_details)
        self._retry_button = QPushButton(self.tr("Spróbuj ponownie"))
        self._retry_button.setProperty("primary", True)
        self._retry_button.clicked.connect(self.connect_libvirt)
        buttons.addStretch(1)
        buttons.addWidget(self._details_button)
        buttons.addWidget(self._retry_button)
        col.addLayout(buttons)

        outer.addWidget(card, 0, Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch(2)
        return body

    # --- stany -------------------------------------------------------------

    def _set_state(self, state: str, status: str, title: str, body: str, hint: str = "",
                   details: str = "") -> None:
        """Ustawia teksty i kolory. `state`: pending / ok / error (używane w theme.py)."""
        for widget in (self._status_dot, self._title):
            widget.setProperty("state", state)
            # Qt nie przelicza stylu sam po zmianie właściwości.
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        self._status_text.setText(status)
        self._title.setText(title)
        self._body.setText(body)
        self._hint.setText(hint)
        self._hint.setVisible(bool(hint))
        self._details.setPlainText(details)
        self._details.hide()
        self._details_button.setText(self.tr("Pokaż szczegóły"))
        self._details_button.setVisible(bool(details))
        self._retry_button.setVisible(state == "error")

    def show_connecting(self) -> None:
        self._set_state(
            "pending",
            status=self.tr("Łączenie…"),
            title=self.tr("Łączenie z libvirt…"),
            body=self._uri,
        )

    def show_connected(self, info: ConnectionInfo) -> None:
        self._set_state(
            "ok",
            status=self.tr("Połączono z libvirt"),
            title=self.tr("Połączono z libvirt"),
            body=self.tr("{hv} {hv_ver} · libvirt {lv_ver} · {uri}").format(
                hv=info.hypervisor, hv_ver=info.hypervisor_version,
                lv_ver=info.libvirt_version, uri=info.uri,
            ),
        )

    def show_failed(self, error: ConnectionFailed) -> None:
        title, hint = self._describe(error.problem)
        self._set_state(
            "error",
            status=self.tr("Brak połączenia"),
            title=title,
            body=self.tr("Adres połączenia: {uri}").format(uri=self._uri),
            hint=hint,
            details=error.details,
        )

    def _describe(self, problem: ConnectionProblem) -> tuple[str, str]:
        """Tytuł i podpowiedź dla użytkownika. Prosty język, bez żargonu."""
        if problem is ConnectionProblem.LIBRARY_MISSING:
            if not sys.platform.startswith("linux"):
                return (self.tr("Kvimo nie działa na tym systemie"),
                        self.tr("Kvimo działa na Linuksie z KVM. Tutaj możesz tylko "
                                "obejrzeć okno programu."))
            return (self.tr("Brakuje biblioteki libvirt dla Pythona"),
                    self.tr("Zainstaluj pakiet python3-libvirt, a potem uruchom "
                            "program ponownie:\nsudo apt install python3-libvirt"))
        if problem is ConnectionProblem.PERMISSION_DENIED:
            return (self.tr("Brak uprawnień do zarządzania maszynami"),
                    self.tr("Dodaj swoje konto do grupy libvirt, a potem wyloguj się "
                            "i zaloguj ponownie:\nsudo usermod -aG libvirt $USER"))
        if problem is ConnectionProblem.SERVICE_UNAVAILABLE:
            return (self.tr("Usługa libvirt nie działa"),
                    self.tr("Sprawdź, czy pakiet libvirt-daemon-system jest "
                            "zainstalowany i czy usługa libvirt jest uruchomiona."))
        return (self.tr("Nie udało się połączyć z libvirt"),
                self.tr("Szczegóły techniczne są pod przyciskiem poniżej."))

    def _toggle_details(self) -> None:
        visible = not self._details.isVisible()
        self._details.setVisible(visible)
        self._details_button.setText(
            self.tr("Ukryj szczegóły") if visible else self.tr("Pokaż szczegóły"))

    # --- połączenie --------------------------------------------------------

    @pyqtSlot()
    def connect_libvirt(self) -> None:
        """Startuje łączenie w wątku tła. Ponowne kliknięcie w trakcie nic nie robi."""
        if self._thread is not None:
            return
        self._drop_connection()
        self.show_connecting()

        thread = QThread(self)
        worker = _ConnectWorker(self._uri)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.succeeded.connect(self._on_connected)
        worker.failed.connect(self.show_failed)
        worker.finished.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(self._on_thread_finished)
        self._thread, self._worker = thread, worker
        thread.start()

    @pyqtSlot(object)
    def _on_connected(self, conn: LibvirtConnection) -> None:
        self._connection = conn
        self.show_connected(conn.info)

    @pyqtSlot()
    def _on_thread_finished(self) -> None:
        if self._thread is not None:
            self._thread.deleteLater()
        self._thread, self._worker = None, None

    def _drop_connection(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (nazwa z Qt)
        # Czekamy na wątek łączenia, bo Qt nie pozwala zniszczyć działającego
        # QThread. libvirt.open() nie da się przerwać z zewnątrz.
        if self._thread is not None:
            self._thread.quit()
            self._thread.wait()
        self._drop_connection()
        super().closeEvent(event)
