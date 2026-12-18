"""Wspólne foldery w oknie: zakładka "Foldery" i karta w "Przeglądzie".

Widżety nie wołają core: wysyłają sygnały add_requested() i
remove_requested(tag); resztę robi okno główne.
"""

from __future__ import annotations

import os

from PyQt6.QtCore import QCoreApplication, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from kvimo.core.shares import ShareStatus
from kvimo.ui import icons, theme
from kvimo.ui.vm_details import card


def _tr(text: str) -> str:
    return QCoreApplication.translate("shares", text)


def short_path(path: str) -> str:
    """"/home/jan/Pobrane" -> "~/Pobrane", jak w makiecie."""
    home = os.path.expanduser("~")
    if path == home:
        return "~"
    if path.startswith(home + os.sep):
        return "~" + path[len(home):]
    return path


def mount_hint(tag: str, windows: bool) -> str:
    if windows:
        return _tr("W Windows (jednorazowo):\n"
                   "1. Zainstaluj WinFsp ze strony winfsp.dev.\n"
                   "2. Z płyty virtio-win zainstaluj virtio-win-guest-tools (jest w nim "
                   "sterownik VirtIO-FS).\n"
                   "3. Otwórz „Usługi” (services.msc), znajdź „VirtIO-FS Service”, ustaw typ "
                   "uruchomienia na „Automatyczny” i kliknij „Uruchom”.\n"
                   "4. Folder „{tag}” pojawi się w Eksploratorze jako nowy dysk (zwykle Z:).").format(tag=tag)
    return _tr("W maszynie z Linuksem zamontuj folder poleceniem:\n"
               "sudo mkdir -p /mnt/{tag} && sudo mount -t virtiofs {tag} /mnt/{tag}\n"
               "Żeby montował się sam, dopisz do /etc/fstab:\n"
               "{tag} /mnt/{tag} virtiofs defaults 0 0").format(tag=tag)


def _button(text: str, shape: str) -> QPushButton:
    b = QPushButton(icons.icon(shape), text)
    b.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
    return b


class ShareList(QWidget):
    remove_requested = pyqtSignal(str)

    def __init__(self, *, with_remove: bool) -> None:
        super().__init__()
        self._with_remove = with_remove
        self._col = QVBoxLayout(self)
        self._col.setContentsMargins(0, 0, 0, 0)
        self._col.setSpacing(8)
        self.items: list[ShareStatus] = []

    def set_shares(self, items: list[ShareStatus]) -> None:
        while self._col.count():
            widget = self._col.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        self.items = items
        if not items:
            self._col.addWidget(QLabel(_tr("Brak wspólnych folderów."), objectName="muted"))
            return
        for st in items:
            row_widget = QWidget()
            row = QHBoxLayout(row_widget)
            row.setContentsMargins(0, 0, 0, 0)
            text = QVBoxLayout()
            text.setSpacing(2)
            path = QLabel(short_path(st.share.source))
            path.setTextFormat(Qt.TextFormat.PlainText)
            path.setToolTip(st.share.source)
            text.addWidget(path)
            notes = [_tr("nazwa w maszynie: {tag}").format(tag=st.share.tag)]
            if st.share.readonly:
                notes.append(_tr("tylko do odczytu"))
            if st.pending:
                notes.append(_tr("zadziała po ponownym uruchomieniu maszyny"))
            if self._with_remove:
                note = QLabel(", ".join(notes), objectName="cardNote")
                note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                text.addWidget(note)
            row.addLayout(text, 1)
            if self._with_remove:
                remove = _button(_tr("Usuń"), "trash")
                remove.clicked.connect(lambda _=False, t=st.share.tag: self.remove_requested.emit(t))
                row.addWidget(remove)
            self._col.addWidget(row_widget)


class SharesTab(QWidget):
    add_requested = pyqtSignal()
    remove_requested = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        col = QVBoxLayout(self)
        col.setContentsMargins(0, theme.METRICS.gap, 0, 0)
        col.setSpacing(12)
        intro = QLabel(_tr("Wspólny folder to katalog z tego komputera widoczny w maszynie. "
                           "Plik zapisany po jednej stronie od razu widać po drugiej."),
                       objectName="muted")
        intro.setWordWrap(True)
        col.addWidget(intro)
        self.list = ShareList(with_remove=True)
        self.list.remove_requested.connect(self.remove_requested)
        col.addWidget(self.list)
        add = _button(_tr("Dodaj folder"), "folder")
        add.clicked.connect(self.add_requested)
        col.addWidget(add, 0, Qt.AlignmentFlag.AlignLeft)
        self._items: list[ShareStatus] = []
        self.hint = QLabel(objectName="cardNote")
        self.hint.setWordWrap(True)
        self.hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        col.addWidget(self.hint)
        col.addStretch(1)

    def set_shares(self, items: list[ShareStatus], windows: bool) -> None:
        self.list.set_shares(items)
        self._items = items
        self.set_windows(windows)

    def set_windows(self, windows: bool) -> None:
        """Podpowiedź dla systemu w maszynie. Osobno, bo lista folderów bywa wczytana,
        zanim Kvimo zna szczegóły maszyny (wtedy podpowiedź była dla Linuksa)."""
        items = self._items
        self.hint.setText(mount_hint(items[0].share.tag if items else _tr("nazwa"), windows))


class SharesCard(QWidget):
    """Karta "Wspólne foldery" w Przeglądzie: lista ścieżek i "Dodaj folder", jak w makiecie."""

    add_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame, col = card(_tr("Wspólne foldery"))
        outer.addWidget(frame)
        self.list = ShareList(with_remove=False)
        col.addWidget(self.list)
        col.addStretch(1)
        add = _button(_tr("Dodaj folder"), "folder")
        add.clicked.connect(self.add_requested)
        col.addWidget(add, 0, Qt.AlignmentFlag.AlignLeft)
