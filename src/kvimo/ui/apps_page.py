"""Zakładka "Programy" maszyny z Windows: programy otwierane jak zwykłe okna w Linuksie.

Pokazuje listę z menu Start Windows z przyciskami "Otwórz" i "Dodaj do menu". Gdy Windows
nie jest jeszcze przygotowany, zamiast listy jest wyjaśnienie i dwa sposoby: konto założone
przez Kvimo albo konto, które użytkownik już ma. Dane liczy core.openapp.view w tle.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PyQt6.QtCore import QCoreApplication, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from kvimo.core.openapp import AppsView
from kvimo.core.wallet import Login
from kvimo.core.winapps import WindowsApp
from kvimo.ui import icons, theme


def _tr(text: str) -> str:
    return QCoreApplication.translate("apps", text)


def _button(text: str, shape: str, primary: bool = False) -> QPushButton:
    button = QPushButton(icons.icon(shape, on_accent=primary), text)
    button.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
    if primary:
        button.setProperty("primary", True)
    return button


class _AppRow(QFrame):
    """Jeden program: ikona, nazwa i przyciski."""

    def __init__(self, app: WindowsApp, in_menu: bool) -> None:
        super().__init__(objectName="card")
        self.app = app
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 8, 10, 8)
        row.setSpacing(12)
        size = theme.METRICS.app_icon
        picture = QLabel()
        picture.setFixedSize(size, size)
        pixmap = QPixmap()
        if not app.icon or not pixmap.loadFromData(app.icon):
            pixmap = icons.icon("monitor").pixmap(size, size)
        picture.setPixmap(pixmap.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))
        row.addWidget(picture)
        name = QLabel(app.name, objectName="machineName")
        name.setTextFormat(Qt.TextFormat.PlainText)
        name.setToolTip(app.path)
        row.addWidget(name, 1)
        self.b_menu = _button("", "plus")
        row.addWidget(self.b_menu)
        self.b_open = _button(_tr("Otwórz"), "play")
        self.b_open.setAccessibleName(_tr("Otwórz {name}").format(name=app.name))
        row.addWidget(self.b_open)
        self.set_in_menu(in_menu)

    def set_in_menu(self, in_menu: bool) -> None:
        self.in_menu = in_menu
        self.b_menu.setText(_tr("Usuń z menu") if in_menu else _tr("Dodaj do menu"))
        self.b_menu.setIcon(icons.icon("close" if in_menu else "plus"))


class AppsPage(QWidget):
    open_requested = pyqtSignal(object)            # WindowsApp
    menu_requested = pyqtSignal(object, bool)      # WindowsApp, True: dodaj
    prepare_requested = pyqtSignal()               # konto od Kvimo
    own_account_requested = pyqtSignal()           # "Mam już konto w Windows…"
    undo_requested = pyqtSignal()
    refresh_requested = pyqtSignal()
    start_requested = pyqtSignal()
    folder_open_requested = pyqtSignal()
    folder_pick_requested = pyqtSignal()
    folder_off_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._rows: list[_AppRow] = []
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 16, 0, 0)
        col.setSpacing(12)
        self.status = QLabel(objectName="cardTitle")
        self.status.setWordWrap(True)
        col.addWidget(self.status)
        self.note = QLabel(objectName="cardNote")
        self.note.setWordWrap(True)
        col.addWidget(self.note)

        actions = QHBoxLayout()
        self.b_start = _button(_tr("Uruchom maszynę"), "play", primary=True)
        self.b_start.clicked.connect(self.start_requested)
        self.b_prepare = _button(_tr("Przygotuj Windows…"), "check", primary=True)
        self.b_prepare.clicked.connect(self.prepare_requested)
        self.b_own = _button(_tr("Mam już konto w Windows…"), "settings")
        self.b_own.clicked.connect(self.own_account_requested)
        self.b_undo = _button(_tr("Cofnij przygotowanie…"), "restore")
        self.b_undo.clicked.connect(self.undo_requested)
        self.b_refresh = _button(_tr("Odśwież"), "refresh")
        self.b_refresh.clicked.connect(self.refresh_requested)
        for button in (self.b_start, self.b_prepare, self.b_own, self.b_refresh, self.b_undo):
            actions.addWidget(button)
        actions.addStretch(1)
        col.addLayout(actions)

        # Folder wymiany plików: bez niego programu z Windows nie da się użyć do pracy z plikami Linuksa.
        self._folder = QWidget()
        folder = QHBoxLayout(self._folder)
        folder.setContentsMargins(0, 0, 0, 0)
        self.folder = QLabel(objectName="cardNote")
        self.folder.setWordWrap(True)
        self.folder.setTextFormat(Qt.TextFormat.PlainText)
        folder.addWidget(self.folder, 1)
        self.b_folder_open = _button(_tr("Otwórz katalog"), "folder")
        self.b_folder_open.clicked.connect(self.folder_open_requested)
        self.b_folder_pick = _button(_tr("Zmień…"), "settings")
        self.b_folder_pick.clicked.connect(self.folder_pick_requested)
        self.b_folder_off = _button(_tr("Wyłącz"), "close")
        self.b_folder_off.clicked.connect(self.folder_off_requested)
        for button in (self.b_folder_open, self.b_folder_pick, self.b_folder_off):
            folder.addWidget(button)
        col.addWidget(self._folder)

        self.search = QLineEdit()
        self.search.setPlaceholderText(_tr("Szukaj programu"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.tools = QCheckBox(_tr("Pokaż też narzędzia Windows"))
        self.tools.toggled.connect(self._filter)
        self._find = QWidget()
        find = QHBoxLayout(self._find)
        find.setContentsMargins(0, 0, 0, 0)
        find.addWidget(self.search, 1)
        find.addWidget(self.tools)
        col.addWidget(self._find)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        body = QWidget(objectName="scrollBody")
        self._list = QVBoxLayout(body)
        self._list.setContentsMargins(0, 0, theme.METRICS.scroll_gap, 0)
        self._list.setSpacing(8)
        self._list.addStretch(1)
        self.scroll.setWidget(body)
        col.addWidget(self.scroll, 1)
        self._spacer = QWidget()   # trzyma tekst u góry, gdy nie ma listy
        col.addWidget(self._spacer, 1)
        self.set_busy(_tr("Sprawdzam programy w Windows…"))

    # --- stany ----------------------------------------------------------------

    def _show(self, status: str, note: str, *buttons: QPushButton, listing: bool = False) -> None:
        self.status.setText(status)
        self.note.setText(note)
        self.note.setVisible(bool(note))
        for button in (self.b_start, self.b_prepare, self.b_own, self.b_undo, self.b_refresh):
            button.setVisible(button in buttons)
        self._folder.setVisible(listing)
        self._find.setVisible(listing)
        self.scroll.setVisible(listing)
        self._spacer.setVisible(not listing)

    def set_busy(self, text: str) -> None:
        self._show(text, "")

    def set_folder(self, path: str) -> None:
        """Folder wymiany plików; pusty: wyłączony."""
        home = str(Path.home())
        shown = "~" + path[len(home):] if path.startswith(home + "/") else path
        self.folder.setText(
            _tr("Katalog wymiany plików\n"
                "W Windows: Ten komputer → dysk „Linux”\n"
                "Na Linuksie: {path}").format(path=shown)
            if path else
            _tr("Katalog wymiany plików jest wyłączony. Programy z Windows nie widzą plików z Linuksa."))
        self.folder.setToolTip(path)
        self.b_folder_open.setVisible(bool(path))
        self.b_folder_off.setVisible(bool(path))

    def set_off(self) -> None:
        self._show(_tr("Maszyna jest wyłączona."),
                   _tr("Uruchom ją, żeby zobaczyć programy z Windows. Skróty dodane do menu Linuksa "
                       "same włączają maszynę."), self.b_start)

    def set_failed(self) -> None:
        self._show(_tr("Nie udało się odczytać programów z Windows."), "", self.b_refresh)

    def set_view(self, view: AppsView, in_menu: Callable[[WindowsApp], bool]) -> None:
        if not view.agent or view.state is None:
            self._show(_tr("Windows nie odpowiada."),
                       _tr("Jeśli dopiero się uruchamia, poczekaj chwilę i odśwież. W maszynie musi "
                           "działać agent QEMU: zainstaluj go w Windows z płyty virtio-win "
                           "(plik virtio-win-guest-tools.exe)."), self.b_refresh)
            return
        if not view.state.supports_rdp:
            self._show(_tr("Ta wersja Windows nie przyjmuje połączeń."),
                       _tr("Programy otwierają się przez Pulpit zdalny, a Windows Home go nie ma. "
                           "Potrzebny jest Windows Pro."))
            return
        if not view.prepared:
            self._show(_tr("Otwieraj programy z Windows jak zwykłe okna w Linuksie."),
                       _tr("Program działa w maszynie, a na Twoim pulpicie jest tylko jego okno. "
                           "Najpierw wybierz konto Windows:\n\n"
                           "• „Przygotuj Windows” zakłada osobne konto. Hasło wymyśla Kvimo, nie musisz "
                           "go znać.\n"
                           "• „Mam już konto w Windows” używa Twojego konta z hasłem, np. w maszynie "
                           "z importu."), self.b_prepare, self.b_own)
            return
        self._show(_tr("Programy z Windows"),
                   _tr("Otwierają się na koncie „{account}”. Kilka programów naraz działa w jednym oknie.").format(
                       account=view.state.account),
                   self.b_refresh, self.b_own, self.b_undo, listing=True)
        self._set_apps(view.apps, in_menu)

    # --- lista ----------------------------------------------------------------

    def _set_apps(self, apps: tuple[WindowsApp, ...], in_menu: Callable[[WindowsApp], bool]) -> None:
        for row in self._rows:
            self._list.removeWidget(row)
            row.deleteLater()
        self._rows = []
        for app in apps:
            row = _AppRow(app, in_menu(app))
            row.b_open.clicked.connect(lambda _c=False, a=app: self.open_requested.emit(a))
            row.b_menu.clicked.connect(
                lambda _c=False, r=row: self.menu_requested.emit(r.app, not r.in_menu))
            self._list.insertWidget(len(self._rows), row)
            self._rows.append(row)
        self._filter()

    def set_in_menu(self, app: WindowsApp, in_menu: bool) -> None:
        for row in self._rows:
            if row.app == app:
                row.set_in_menu(in_menu)

    def visible_names(self) -> list[str]:
        return [r.app.name for r in self._rows if not r.isHidden()]

    def _filter(self) -> None:
        text = self.search.text().strip().lower()
        for row in self._rows:
            tool = row.app.path.lower().startswith("c:\\windows\\")
            # Szukanie po nazwie znajduje też narzędzia, choć zwykle są schowane.
            shown = text in row.app.name.lower() if text else (self.tools.isChecked() or not tool)
            row.setVisible(shown)


class LoginDialog(QDialog):
    """Konto i hasło do Windows."""

    def __init__(self, parent: QWidget | None, body: str, account: str = "",
                 confirm: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle(_tr("Konto w Windows"))
        self.setMinimumWidth(theme.METRICS.card_width - 80)
        col = QVBoxLayout(self)
        col.setContentsMargins(28, 24, 28, 20)
        col.setSpacing(12)
        col.addWidget(QLabel(_tr("Konto w Windows"), objectName="cardTitle"))
        note = QLabel(body, objectName="cardNote")
        note.setWordWrap(True)
        col.addWidget(note)
        self.account = QLineEdit(account)
        self.account.setPlaceholderText(_tr("Nazwa konta"))
        self.account.setAccessibleName(_tr("Nazwa konta"))
        self.password = QLineEdit()
        self.password.setPlaceholderText(_tr("Hasło (nie PIN)"))
        self.password.setAccessibleName(_tr("Hasło"))
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        col.addWidget(self.account)
        col.addWidget(self.password)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = _button(_tr("Anuluj"), "close")
        cancel.clicked.connect(self.reject)
        self.b_ok = _button(confirm or _tr("Połącz"), "check", primary=True)
        self.b_ok.setDefault(True)
        self.b_ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(self.b_ok)
        col.addLayout(row)
        for field in (self.account, self.password):
            field.textChanged.connect(self._check)
        self._check()
        (self.password if account else self.account).setFocus()

    def _check(self) -> None:
        # Windows nie wpuszcza przez RDP konta bez hasła.
        self.b_ok.setEnabled(bool(self.account.text().strip() and self.password.text()))

    def login(self) -> Login:
        return Login(self.account.text().strip(), self.password.text())
