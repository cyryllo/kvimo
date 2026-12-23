"""Okno "Pobierz system": lista aktualnych obrazów ze stron dystrybucji."""

from __future__ import annotations

from typing import Any

from PyQt6.QtCore import QCoreApplication, QSize, Qt
from PyQt6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)

from kvimo.core import downloads
from kvimo.core.downloads import SystemImage
from kvimo.ui import icons, theme
from kvimo.ui.vm_details import size_text


def _tr(text: str) -> str:
    return QCoreApplication.translate("downloads", text)


def pick_system(window: Any, parent: QWidget) -> SystemImage | None:
    """Pyta, który system pobrać. None: użytkownik zrezygnował."""
    dialog = DownloadDialog(window, parent)
    return dialog.image() if dialog.exec() == dialog.DialogCode.Accepted else None


class DownloadDialog(QDialog):
    def __init__(self, window: Any, parent: QWidget) -> None:
        super().__init__(parent)
        self._window = window
        self._images: list[SystemImage] = []
        self.setWindowTitle(_tr("Pobierz system"))
        self.setMinimumSize(theme.METRICS.card_width, 480)
        col = QVBoxLayout(self)
        col.setContentsMargins(28, 24, 28, 20)
        col.setSpacing(12)
        col.addWidget(QLabel(_tr("Pobierz system"), objectName="cardTitle"))
        intro = QLabel(_tr("Najnowsze wydania prosto od twórców systemów. Po pobraniu Kvimo "
                           "sprawdza sumę kontrolną, a obraz zostaje w bibliotece dla kolejnych "
                           "maszyn."), objectName="cardBody")
        intro.setWordWrap(True)
        col.addWidget(intro)
        self.list = QListWidget()
        self.list.itemSelectionChanged.connect(self._update)
        self.list.itemDoubleClicked.connect(lambda _i: self.accept())
        col.addWidget(self.list, 1)
        self.status = QLabel(objectName="muted")
        self.status.setWordWrap(True)
        col.addWidget(self.status)
        row = QHBoxLayout()
        row.setSpacing(12)
        self.b_retry = QPushButton(icons.icon("refresh"), _tr("Spróbuj ponownie"))
        self.b_retry.clicked.connect(self.load)
        row.addWidget(self.b_retry)
        row.addStretch(1)
        cancel = QPushButton(icons.icon("close"), _tr("Anuluj"))
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self.b_get = QPushButton(icons.icon("download", on_accent=True), _tr("Pobierz"))
        self.b_get.setProperty("primary", True)
        self.b_get.setDefault(True)
        self.b_get.clicked.connect(self.accept)
        row.addWidget(self.b_get)
        for b in (self.b_retry, cancel, self.b_get):
            b.setIconSize(QSize(theme.METRICS.icon_size, theme.METRICS.icon_size))
        col.addLayout(row)
        self.load()

    def load(self) -> None:
        self.b_retry.hide()
        self.status.setText(_tr("Sprawdzam aktualne wydania…"))
        self._update()

        def error(exc: Exception) -> None:
            self.status.setText(_tr("Nie udało się pobrać listy. Sprawdź połączenie "
                                    "z internetem."))
            self.status.setToolTip(str(exc))
            self.b_retry.show()

        self._window.run_task(downloads.available, self.show_images, error)

    def show_images(self, images: list[SystemImage]) -> None:
        self._images = images
        self.status.setText("")
        self.list.clear()
        for image in images:
            size = f"  ·  {size_text(image.size)}" if image.size else ""
            item = QListWidgetItem(f"{image.label}{size}")
            item.setData(Qt.ItemDataRole.ToolTipRole, image.url)
            self.list.addItem(item)
        self.list.setCurrentRow(0)
        self._update()

    def image(self) -> SystemImage | None:
        row = self.list.currentRow()
        return self._images[row] if 0 <= row < len(self._images) else None

    def _update(self) -> None:
        self.b_get.setEnabled(self.image() is not None)

    def accept(self) -> None:
        if self.image() is not None:
            super().accept()
