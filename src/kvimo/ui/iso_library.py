"""Okno "Obrazy płyt": biblioteka ISO programu (dodawanie, usuwanie, wybór).

Dodanie obrazu wgrywa plik do magazynu maszyn (z paskiem postępu i przerwaniem),
dzięki czemu maszyny mają do niego dostęp bez zmiany uprawnień w katalogu
domowym. Z tego samego okna wybiera się płytę do napędu maszyny (tryb wyboru).
"""

from __future__ import annotations

import os
import threading
from typing import Any

from PyQt6.QtCore import QCoreApplication, QObject, QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QProgressBar,
    QPushButton, QVBoxLayout, QWidget,
)

from kvimo.core import downloads, isos, storage
from kvimo.core.downloads import SystemImage
from kvimo.core.isos import IsoImage
from kvimo.ui import icons, theme
from kvimo.ui.dialogs import ConfirmDialog, ErrorDialog, show_error
from kvimo.ui.vm_details import size_text


def _tr(text: str) -> str:
    return QCoreApplication.translate("isos", text)


def _button(text: str, shape: str, primary: bool = False) -> QPushButton:
    b = QPushButton(icons.icon(shape, on_accent=primary), text)
    b.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
    if primary:
        b.setProperty("primary", True)
    return b


def pick_iso_file(parent: QWidget) -> str:
    start = os.path.expanduser("~/Pobrane")
    if not os.path.isdir(start):
        start = os.path.expanduser("~")
    path, _ = QFileDialog.getOpenFileName(
        parent, _tr("Wybierz obraz płyty"), start,
        _tr("Obrazy płyt (*.iso *.ISO);;Wszystkie pliki (*)"))
    return path


def show_image_error(parent: QWidget, exc: Exception) -> None:
    """Okno błędu przy dodawaniu albo pobieraniu obrazu."""
    if isinstance(exc, downloads.ChecksumMismatch):
        ErrorDialog(parent, _tr("Pobrany plik jest uszkodzony"),
                    _tr("Jego suma kontrolna nie zgadza się z podaną przez twórców systemu, więc "
                        "Kvimo go usunęło. Spróbuj pobrać obraz jeszcze raz."), str(exc)).exec()
    elif isinstance(exc, downloads.DownloadProblem):
        ErrorDialog(parent, _tr("Nie udało się pobrać obrazu"),
                    _tr("Sprawdź połączenie z internetem i spróbuj ponownie."), str(exc)).exec()
    else:
        show_error(parent, exc, _tr("Nie udało się dodać obrazu"))


class _Progress(QObject):
    changed = pyqtSignal("qint64", "qint64")   # bajty: ponad 2 GB nie mieszczą się w int


class ImageUploader(QObject):
    """Wgrywa obraz do biblioteki w tle. Sygnały w wątku okna."""

    # qint64, nie int: pyqtSignal(int) to liczba 32-bitowa i obraz 5 GB pokazywał się
    # jako "1 GB" (sprawdzone na PyQt6). Rozmiary plików zawsze jako qint64.
    progress = pyqtSignal("qint64", "qint64")
    finished = pyqtSignal(str)        # ścieżka obrazu w bibliotece
    failed = pyqtSignal(object)       # wyjątek (InterruptedError: przerwane)

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self._window = window
        self._cancel = threading.Event()
        self.busy = False
        self.downloading = False

    def start(self, source: str) -> None:
        """Wgrywa plik z dysku."""
        self._run(lambda conn, **kw: isos.add_image(conn, source, **kw), downloading=False)

    def download(self, image: SystemImage) -> None:
        """Pobiera obraz systemu z internetu."""
        self._run(lambda conn, **kw: downloads.download(conn, image, **kw), downloading=True)

    def progress_text(self, done: int, total: int) -> str:
        text = (_tr("Pobieram obraz: {done} z {total}") if self.downloading
                else _tr("Wgrywam obraz: {done} z {total}"))
        return text.format(done=size_text(done), total=size_text(total))

    def _run(self, job: Any, downloading: bool) -> None:
        conn = self._window.connection
        if conn is None or self.busy:
            return
        self.busy = True
        self.downloading = downloading
        self._cancel.clear()
        bridge = _Progress(self)
        bridge.changed.connect(self.progress)

        def done(path: str) -> None:
            self.busy = False
            self.finished.emit(path)

        def error(exc: Exception) -> None:
            self.busy = False
            self.failed.emit(exc)

        self._window.run_task(
            lambda: job(conn, progress=bridge.changed.emit, cancelled=self._cancel.is_set),
            done, error)

    def cancel(self) -> None:
        self._cancel.set()


class IsoLibraryDialog(QDialog):
    """Biblioteka obrazów. `pick=True`: przycisk "Włóż do napędu", wynik w `selected`."""

    def __init__(self, window: Any, pick: bool = False) -> None:
        super().__init__(window)
        self._window = window
        self._pick = pick
        self.selected = ""
        self.setWindowTitle(_tr("Obrazy płyt"))
        self.setMinimumSize(theme.METRICS.card_width + 80, 480)
        col = QVBoxLayout(self)
        col.setContentsMargins(28, 24, 28, 20)
        col.setSpacing(12)
        col.addWidget(QLabel(_tr("Obrazy płyt"), objectName="cardTitle"))
        intro = QLabel(_tr("Obrazy ISO dostępne dla wszystkich maszyn. Dodany obraz jest "
                           "wgrywany do magazynu maszyn (/var/lib/libvirt/images), bo maszyny nie "
                           "mają dostępu do Twojego katalogu domowego."), objectName="cardBody")
        intro.setWordWrap(True)
        col.addWidget(intro)

        self.list = QListWidget()
        self.list.itemSelectionChanged.connect(self._update)
        self.list.itemDoubleClicked.connect(lambda _i: self._choose() if pick else None)
        col.addWidget(self.list, 1)
        self.status = QLabel(objectName="muted")
        self.status.setWordWrap(True)
        col.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.hide()
        col.addWidget(self.bar)

        row = QHBoxLayout()
        row.setSpacing(12)
        self.b_add = _button(_tr("Dodaj obraz…"), "plus")
        self.b_add.clicked.connect(self._add)
        self.b_download = _button(_tr("Pobierz system…"), "download")
        self.b_download.clicked.connect(self._download)
        self.b_pool = _button(_tr("Załóż magazyn maszyn"), "plus")
        self.b_pool.clicked.connect(self._make_pool)
        self.b_delete = _button(_tr("Usuń"), "trash")
        self.b_delete.clicked.connect(self._delete)
        self.b_stop = _button(_tr("Przerwij"), "close")
        self.b_stop.clicked.connect(self._stop_upload)
        row.addWidget(self.b_add)
        row.addWidget(self.b_download)
        row.addWidget(self.b_pool)
        row.addWidget(self.b_delete)
        row.addWidget(self.b_stop)
        row.addStretch(1)
        # W trybie wyboru płyty "Anuluj"; zwykłe okno zamyka krzyżyk na pasku tytułu.
        if pick:
            cancel = _button(_tr("Anuluj"), "close")
            cancel.clicked.connect(self.reject)
            row.addWidget(cancel)
            self.b_choose = _button(_tr("Włóż do napędu"), "disc", primary=True)
            self.b_choose.clicked.connect(self._choose)
            row.addWidget(self.b_choose)
        col.addLayout(row)

        self.uploader = ImageUploader(window)
        self.uploader.progress.connect(self._on_progress)
        self.uploader.finished.connect(self._on_uploaded)
        self.uploader.failed.connect(self._on_upload_failed)
        self._pool_ready = True
        self._images: list[IsoImage] = []
        self.reload()

    # --- dane ------------------------------------------------------------------------

    def reload(self, select: str = "") -> None:
        conn = self._window.connection
        if conn is None:
            return

        def work() -> tuple[bool, list[IsoImage]]:
            ready = storage.pool_info(conn).status is storage.PoolStatus.READY
            return ready, isos.list_images(conn) if ready else []

        def done(result: tuple[bool, list[IsoImage]]) -> None:
            self._pool_ready, self._images = result
            self.list.clear()
            for img in self._images:
                used = (_tr("używa: {names}").format(names=", ".join(img.used_by))
                        if img.used_by else _tr("nieużywany"))
                item = QListWidgetItem(f"{img.name}\n{size_text(img.size)}  ·  {used}")
                item.setData(Qt.ItemDataRole.UserRole, img.path)
                self.list.addItem(item)
                if img.path == select:
                    item.setSelected(True)
            if not self._pool_ready:
                self.status.setText(_tr("Nie ma jeszcze magazynu maszyn. Kvimo założy go w "
                                        "/var/lib/libvirt/images (tam trafią też dyski maszyn)."))
            elif not self._images:
                self.status.setText(_tr("Biblioteka jest pusta. Kliknij „Dodaj obraz…”."))
            else:
                self.status.setText("")
            self._update()

        self._window.run_task(work, done, lambda exc: show_error(
            self, exc, _tr("Nie udało się odczytać biblioteki obrazów")))

    def selected_path(self) -> str:
        items = self.list.selectedItems()
        return items[0].data(Qt.ItemDataRole.UserRole) if items else ""

    def _update(self) -> None:
        busy = self.uploader.busy
        has = bool(self.selected_path())
        self.b_add.setVisible(self._pool_ready)
        self.b_add.setEnabled(not busy)
        self.b_download.setVisible(self._pool_ready)
        self.b_download.setEnabled(not busy)
        self.b_pool.setVisible(not self._pool_ready)
        self.b_delete.setEnabled(has and not busy)
        self.b_stop.setVisible(busy)
        self.bar.setVisible(busy)
        if self._pick:
            self.b_choose.setEnabled(has and not busy)

    # --- akcje ----------------------------------------------------------------------

    def _make_pool(self) -> None:
        conn = self._window.connection
        if conn is None:
            return
        self._window.run_task(lambda: storage.prepare_pool(conn), lambda _r: self.reload(),
                              lambda exc: show_error(self, exc, _tr("Nie udało się założyć magazynu")))

    def _add(self) -> None:
        path = pick_iso_file(self)
        if not path:
            return
        self.status.setText(_tr("Wgrywam {name}…").format(name=os.path.basename(path)))
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.uploader.start(path)
        self._update()

    def _download(self) -> None:
        from kvimo.ui.download_dialog import pick_system

        image = pick_system(self._window, self)
        if image is None:
            return
        self.status.setText(_tr("Pobieram {name}…").format(name=image.label))
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.uploader.download(image)
        self._update()

    def _stop_upload(self) -> None:
        self.uploader.cancel()
        self.status.setText(_tr("Przerywam…"))

    def _on_progress(self, done: int, total: int) -> None:
        self.bar.setValue(int(done * 1000 / total) if total else 0)
        self.status.setText(self.uploader.progress_text(done, total))

    def _on_uploaded(self, path: str) -> None:
        self.status.setText(_tr("Obraz dodany."))
        self.reload(select=path)

    def _on_upload_failed(self, exc: Exception) -> None:
        self._update()
        if isinstance(exc, InterruptedError):
            self.status.setText(_tr("Przerwane. Niepełny plik został usunięty."))
            return
        self.status.setText("")
        show_image_error(self, exc)

    def _delete(self) -> None:
        conn = self._window.connection
        path = self.selected_path()
        if conn is None or not path:
            return
        name = os.path.basename(path)
        dialog = ConfirmDialog(self, _tr("Usunąć obraz „{name}”?").format(name=name),
                               _tr("Plik zniknie z biblioteki. Oryginał, z którego go dodałeś, "
                                   "zostaje na swoim miejscu."), _tr("Usuń obraz"), danger=True)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return

        def error(exc: Exception) -> None:
            if isinstance(exc, isos.ImageInUse):
                ErrorDialog(self, _tr("Ten obraz jest w napędzie maszyny"),
                            _tr("Najpierw wysuń płytę w maszynach: {names}.").format(
                                names=", ".join(exc.machines))).exec()
            else:
                show_error(self, exc, _tr("Nie udało się usunąć obrazu"))

        self._window.run_task(lambda: isos.delete_image(conn, path), lambda _r: self.reload(), error)

    def _choose(self) -> None:
        self.selected = self.selected_path()
        if self.selected:
            self.accept()

    def reject(self) -> None:
        if self.uploader.busy:
            self._stop_upload()   # najpierw przerwij wgrywanie, okno zamknie się po nim
            return
        super().reject()


class CdDrivesCard(QWidget):
    """Karta "Napędy CD/DVD" w Przeglądzie maszyny."""

    change_requested = pyqtSignal(str)    # napęd: wybierz płytę z biblioteki
    eject_requested = pyqtSignal(str)
    remove_requested = pyqtSignal(str)
    add_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        from kvimo.ui.vm_details import card   # tu, bo vm_details ładuje ten moduł w __init__

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        frame, col = card(_tr("Napędy CD/DVD"))
        outer.addWidget(frame)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(10)
        col.addLayout(self._rows)
        col.addStretch(1)
        add = _button(_tr("Dodaj napęd"), "plus")
        add.clicked.connect(self.add_requested)
        col.addWidget(add, 0, Qt.AlignmentFlag.AlignLeft)

    def set_drives(self, drives: list[isos.CdDrive]) -> None:
        while self._rows.count():
            widget = self._rows.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        if not drives:
            self._rows.addWidget(QLabel(_tr("Ta maszyna nie ma napędu CD/DVD."), objectName="muted"))
        for drive in drives:
            row_widget = QWidget()
            row = QHBoxLayout(row_widget)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            name = QLabel(os.path.basename(drive.path) if drive.path else _tr("pusty napęd"))
            name.setTextFormat(Qt.TextFormat.PlainText)
            name.setToolTip(drive.path or "")
            name.setWordWrap(True)
            row.addWidget(name, 1)
            change = _button(_tr("Zmień płytę…") if drive.path else _tr("Włóż płytę…"), "disc")
            change.clicked.connect(lambda _=False, t=drive.target: self.change_requested.emit(t))
            row.addWidget(change)
            if drive.path:
                eject = _button(_tr("Wysuń"), "close")
                eject.clicked.connect(lambda _=False, t=drive.target: self.eject_requested.emit(t))
                row.addWidget(eject)
            remove = QPushButton(icons.icon("trash"), "")
            remove.setToolTip(_tr("Usuń napęd"))
            remove.setAccessibleName(_tr("Usuń napęd"))
            remove.clicked.connect(lambda _=False, t=drive.target: self.remove_requested.emit(t))
            row.addWidget(remove)
            self._rows.addWidget(row_widget)
