"""Małe okno przy otwieraniu programu z Windows: `kvimo --open-app <id>`.

CO: pokazuje, na co czekamy (start maszyny, Windows, połączenie), i znika, gdy otworzy się
okno programu. Proces żyje do zamknięcia programu, żeby pokazać błąd, gdyby połączenie padło.

DLACZEGO osobny proces, także dla przycisku "Otwórz": skrót w menu działa bez otwartego
Kvimo, a obie drogi idą tym samym kodem.
"""

from __future__ import annotations

import logging
import subprocess

from PyQt6.QtCore import QCoreApplication, QTimer, pyqtSignal
from PyQt6.QtGui import QCloseEvent, QGuiApplication, QIcon
from PyQt6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout

from kvimo.core import openapp, rdp, settings, shortcuts
from kvimo.core.connection import ConnectionFailed, LibvirtConnection
from kvimo.core.openapp import Step
from kvimo.core.shortcuts import SavedApp
from kvimo.core.wallet import Login
from kvimo.ui import icons, theme
from kvimo.ui.apps_page import LoginDialog
from kvimo.ui.apps_text import describe_end, show_app_error
from kvimo.ui.dialogs import ErrorDialog
from kvimo.ui.tasks import TaskRunner

log = logging.getLogger(__name__)

# Tyle czekamy, aż FreeRDP pokaże okno; błędy logowania przychodzą wcześniej.
HIDE_AFTER_MS = 3000
# Tyle widać zdanie, że program jest w oknie otwartym wcześniej.
ADDED_MS = 5000


def _tr(text: str) -> str:
    return QCoreApplication.translate("apps", text)


def show_missing() -> None:
    """Skrót wskazuje na program, którego opisu już nie ma."""
    ErrorDialog(None, _tr("Ten skrót już nie działa"),
                _tr("Usuń go i dodaj ponownie w Kvimo, na zakładce „Programy”.")).exec()


class AppLauncher(QDialog):
    _progress = pyqtSignal(object)   # z wątku tła do okna

    def __init__(self, app: SavedApp, uri: str) -> None:
        super().__init__()
        self._app, self._uri = app, uri
        self._cancelled = False
        self._ended = False
        self._login: Login | None = None   # konto wpisane w tym oknie (tylko pulpit)
        self._tasks = TaskRunner(self)
        self.setWindowTitle(app.name)
        icon = shortcuts.icon_path(app.id)
        self.setWindowIcon(QIcon(str(icon)) if icon.exists() else icons.app_icon())
        self.setMinimumWidth(theme.METRICS.launcher_width)
        col = QVBoxLayout(self)
        col.setContentsMargins(24, 20, 24, 16)
        col.setSpacing(12)
        title = QLabel(_tr("Otwieram „{name}”").format(name=app.name), objectName="cardTitle")
        title.setWordWrap(True)
        col.addWidget(title)
        self.text = QLabel(_tr("Łączę z maszyną…"), objectName="cardNote")
        self.text.setWordWrap(True)
        col.addWidget(self.text)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)   # nie wiadomo, ile to potrwa
        self.bar.setTextVisible(False)
        col.addWidget(self.bar)
        row = QHBoxLayout()
        row.addStretch(1)
        self.b_cancel = QPushButton(icons.icon("close"), _tr("Anuluj"))
        self.b_cancel.clicked.connect(self.reject)
        row.addWidget(self.b_cancel)
        col.addLayout(row)
        self._progress.connect(self._show_step)

    def start(self) -> None:
        self.show()
        screen = QGuiApplication.primaryScreen()
        area = screen.availableSize() if screen is not None else self.size()
        # FreeRDP liczy w prawdziwych pikselach, Qt w powiększonych (skala ekranu).
        ratio = (screen.devicePixelRatio() if screen is not None else 1) * 0.8
        size = (int(area.width() * ratio), int(area.height() * ratio))
        chosen = settings.load()
        try:
            folder = settings.ensure_shared_folder(chosen)
        except OSError as exc:
            log.warning("Nie udało się założyć folderu wymiany plików: %s", exc)
            folder = ""      # program ma się otworzyć także bez folderu
        if folder and not settings.usable_folder(folder):
            log.warning("Nie można udostępnić folderu %s w Windows", folder)
            folder = ""

        def work() -> subprocess.Popen | None:
            conn = LibvirtConnection.open(self._uri)
            return openapp.open_app(conn, self._app, size, folder, self._progress.emit,
                                    lambda: self._cancelled, self._login, chosen.apps_client)

        self._tasks.run(work, self._opened, self._failed)

    def _ask_login(self, note: str) -> bool:
        """Pulpit na koncie, którego Kvimo nie zna: pyta i próbuje od nowa."""
        dialog = LoginDialog(None, note, self._login.account if self._login else "")
        if dialog.exec() != dialog.DialogCode.Accepted:
            return False
        self._login = dialog.login()
        self._ended = False
        self.start()
        return True

    def _show_step(self, step: Step) -> None:
        self.text.setText({
            Step.STARTING: _tr("Włączam maszynę…"),
            Step.WAITING: _tr("Czekam na Windows. Po włączeniu maszyny może to potrwać minutę."),
            Step.CONNECTING: _tr("Otwieram program…"),
        }[step])

    def _opened(self, proc: subprocess.Popen | None) -> None:
        if proc is None:
            self._ended = True
            if self._cancelled:
                self._quit()
                return
            self.text.setText(_tr("Program jest w oknie, które masz już otwarte. Windows pokazuje "
                                  "wszystkie programy w jednym oknie."))
            self.bar.hide()
            self.b_cancel.hide()
            QTimer.singleShot(ADDED_MS, self._quit)
            return
        if self._cancelled:
            proc.terminate()
        else:
            QTimer.singleShot(HIDE_AFTER_MS, lambda: None if self._ended else self.hide())

        def wait() -> tuple[int, str]:
            output = proc.stdout.read() if proc.stdout is not None else ""
            return proc.wait(), output

        self._tasks.run(wait, self._finished, self._failed)

    def _finished(self, result: tuple[int, str]) -> None:
        self._ended = True
        code, output = result
        log.info("FreeRDP zakończony, kod %d", code)
        problem = rdp.end_problem(code)
        if problem is not None and not self._cancelled:
            self.hide()
            title, hint = describe_end(problem)
            if (problem is rdp.SessionProblem.LOGIN and not self._app.command
                    and self._ask_login(title + ". " + _tr("Spróbuj jeszcze raz."))):
                return
            ErrorDialog(None, title, hint, "\n".join(output.splitlines()[-30:])).exec()
        self._quit()

    def _failed(self, exc: Exception) -> None:
        self._ended = True
        self.hide()
        if isinstance(exc, openapp.NoLogin) and not self._app.command and self._ask_login(
                _tr("Podaj konto Windows z hasłem. Kvimo go nie zapisze.")):
            return
        if not isinstance(exc, openapp.Cancelled) and not self._cancelled:
            log.warning("Otwieranie programu: %r", exc)
            action = _tr("Nie udało się otworzyć „{name}”").format(name=self._app.name)
            if isinstance(exc, ConnectionFailed):
                ErrorDialog(None, action, _tr("Kvimo nie może połączyć się z usługą maszyn (libvirt). "
                                              "Otwórz Kvimo, pokaże, co zrobić."), str(exc)).exec()
            else:
                show_app_error(None, exc, action)
        self._quit()

    def _quit(self) -> None:
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def reject(self) -> None:
        # Zadanie w tle samo zauważy rezygnację i zakończy program.
        self._cancelled = True
        if self._ended:       # tylko zdanie o otwartym oknie, nic już nie działa w tle
            self._quit()
        self.hide()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (nazwa z Qt)
        event.ignore()
        self.reject()
