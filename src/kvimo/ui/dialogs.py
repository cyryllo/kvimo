"""Okna dialogowe: błąd ze szczegółami pod przyciskiem i pytanie z potwierdzeniem.

DLACZEGO własne, a nie QMessageBox: plan wymaga prostego zdania dla
użytkownika i szczegółów technicznych dopiero pod przyciskiem, w stylu
programu (przyciski 44 px, kolory z theme.py, teksty przez tłumaczenia Qt).
"""

from __future__ import annotations

from PyQt6.QtCore import QCoreApplication, Qt
from PyQt6.QtGui import QShowEvent
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from kvimo.core.machines import MachineError, MachineProblem
from kvimo.ui import icons, theme


def _tr(text: str) -> str:
    return QCoreApplication.translate("dialogs", text)


def describe_error(exc: Exception) -> tuple[str, str]:
    """Zdanie dla użytkownika i podpowiedź dla błędu z core. Szczegóły idą osobno."""
    if isinstance(exc, MachineError):
        if exc.problem is MachineProblem.NOT_FOUND:
            return (_tr("Tej maszyny już nie ma"),
                    _tr("Mogła zostać usunięta w innym programie. Lista zaraz się odświeży."))
        if exc.problem is MachineProblem.WRONG_STATE:
            return (_tr("Tego nie da się teraz zrobić"),
                    _tr("Stan maszyny właśnie się zmienił. Spróbuj ponownie za chwilę."))
        if exc.problem is MachineProblem.PERMISSION_DENIED:
            return (_tr("Brak uprawnień"),
                    _tr("Twoje konto nie może wykonać tej akcji. Sprawdź, czy należy "
                        "do grupy libvirt."))
        if exc.problem is MachineProblem.NOT_SUPPORTED:
            return (_tr("Ta maszyna tego nie obsługuje"),
                    _tr("Jeśli to snapshot działającej maszyny, wyłącz ją i spróbuj ponownie. "
                        "Szczegóły są pod przyciskiem poniżej."))
        if exc.problem is MachineProblem.ALREADY_EXISTS:
            return (_tr("Ta nazwa jest już zajęta"),
                    _tr("Wybierz inną nazwę."))
        if exc.problem is MachineProblem.NO_SPACE:
            return (_tr("Za mało miejsca na dysku"),
                    _tr("Zwolnij miejsce na dysku komputera albo wybierz mniejszy dysk maszyny."))
        if exc.problem is MachineProblem.KVM_UNAVAILABLE:
            return (_tr("Maszyny nie mogą użyć wirtualizacji (KVM)"),
                    _tr("Otwórz „Mój komputer” (ikona po prawej u góry) i zobacz, co jest nie tak."))
        if exc.problem is MachineProblem.GPU_NOT_READY:
            return (_tr("Karta graficzna nie jest jeszcze gotowa dla maszyny"),
                    _tr("Komputer wciąż jej używa. Otwórz „Mój komputer”, przygotuj kartę "
                        "i uruchom komputer ponownie albo zabierz kartę tej maszynie w ustawieniach."))
    return (_tr("Coś poszło nie tak"),
            _tr("Szczegóły techniczne są pod przyciskiem poniżej."))


def error_details(exc: Exception) -> str:
    return getattr(exc, "details", "") or repr(exc)


class _Dialog(QDialog):
    """Wspólny układ: tytuł, treść, opcjonalne szczegóły, przyciski na dole."""

    def __init__(self, parent: QWidget | None, title: str, body: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(theme.METRICS.card_width - 120)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(28, 24, 28, 20)
        self._layout.setSpacing(12)

        heading = QLabel(title, objectName="cardTitle")
        heading.setWordWrap(True)
        heading.setTextFormat(Qt.TextFormat.PlainText)
        self._layout.addWidget(heading)
        self._heading = heading
        if body:
            text = QLabel(body, objectName="cardBody")
            text.setWordWrap(True)
            text.setTextFormat(Qt.TextFormat.PlainText)
            self._layout.addWidget(text)

        self._buttons = QHBoxLayout()
        self._buttons.setSpacing(12)
        self._buttons.addStretch(1)

    def _finish_layout(self) -> None:
        self._layout.addSpacing(8)
        self._layout.addLayout(self._buttons)

    def _fit_height(self) -> None:
        """Wysokość okna dla zawijanego tekstu przy obecnej szerokości.

        DLACZEGO: Qt liczy najmniejszą wysokość okna tak, jakby tekst był w jednej
        linii, więc długi opis (np. podgląd poleceń) był ucinany u góry i u dołu.
        """
        if self._layout.hasHeightForWidth():
            height = self._layout.totalHeightForWidth(self.width())
            self.setMinimumHeight(height)
            if self.height() < height:
                self.resize(self.width(), height)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 (nazwa z Qt)
        super().showEvent(event)
        self._fit_height()


class ErrorDialog(_Dialog):
    """Błąd: proste zdanie, podpowiedź i szczegóły techniczne pod przyciskiem."""

    def __init__(self, parent: QWidget | None, title: str, hint: str, details: str = "") -> None:
        super().__init__(parent, title, hint)
        self._heading.setProperty("state", "error")

        self._details = QPlainTextEdit(objectName="details")
        self._details.setReadOnly(True)
        self._details.setFont(theme.monospace_font())
        self._details.setPlainText(details)
        self._details.setMaximumHeight(140)
        self._details.hide()
        self._layout.addWidget(self._details)

        self._toggle = QPushButton(self.tr("Pokaż szczegóły"))
        self._toggle.clicked.connect(self._toggle_details)
        self._toggle.setVisible(bool(details))
        close = QPushButton(self.tr("Zamknij"))
        close.setProperty("primary", True)
        close.setDefault(True)
        close.clicked.connect(self.accept)
        self._buttons.addWidget(self._toggle)
        self._buttons.addWidget(close)
        self._finish_layout()

    def _toggle_details(self) -> None:
        visible = not self._details.isVisible()
        self._details.setVisible(visible)
        self._toggle.setText(self.tr("Ukryj szczegóły") if visible else self.tr("Pokaż szczegóły"))
        self.setMinimumHeight(0)
        self.adjustSize()
        self._fit_height()


class InfoDialog(_Dialog):
    """Informacja po udanej akcji, np. co jeszcze zrobić w systemie maszyny.

    `steps`: dłuższa instrukcja (np. polecenia do wpisania) schowana pod przyciskiem
    `steps_button`; w polu tekstowym, żeby dało się ją zaznaczyć i skopiować.
    `confirm`: zamiast "Zamknij" są "Anuluj" i ten przycisk (pytanie z instrukcją).
    """

    def __init__(self, parent: QWidget | None, title: str, body: str,
                 steps: str = "", steps_button: str = "", confirm: str = "") -> None:
        super().__init__(parent, title, body)
        self._steps: QPlainTextEdit | None = None
        if steps:
            self._steps = QPlainTextEdit(objectName="details")
            self._steps.setReadOnly(True)
            self._steps.setFont(theme.monospace_font())
            self._steps.setPlainText(steps)
            self._steps.setMinimumHeight(theme.METRICS.steps_height)
            self._steps.hide()
            self._layout.addWidget(self._steps)
            toggle = QPushButton(steps_button)
            toggle.clicked.connect(self._show_steps)
            self._toggle = toggle
            self._buttons.addWidget(toggle)
        if confirm:
            cancel = QPushButton(icons.icon("close"), self.tr("Anuluj"))
            cancel.clicked.connect(self.reject)
            self._buttons.addWidget(cancel)
        close = QPushButton(confirm or self.tr("Zamknij"))
        close.setProperty("primary", True)
        close.setDefault(True)
        close.clicked.connect(self.accept)
        self._buttons.addWidget(close)
        self._finish_layout()

    def _show_steps(self) -> None:
        if self._steps is None:
            return
        self._steps.show()
        self._toggle.hide()
        # Szerzej, żeby polecenia mieściły się w jednej linii i nie trzeba było przewijać.
        self.setMinimumWidth(max(self.width(), theme.METRICS.steps_width))
        self.setMinimumHeight(0)
        self.adjustSize()
        self._fit_height()


def show_error(parent: QWidget | None, exc: Exception, action: str = "") -> None:
    """Pokazuje błąd z core jako zrozumiałe zdanie. `action` to np. "Nie udało się uruchomić"."""
    title, hint = describe_error(exc)
    if action:
        title = f"{action}. {title}"
    ErrorDialog(parent, title, hint, error_details(exc)).exec()


class ConfirmDialog(_Dialog):
    """Pytanie przed nieodwracalną akcją. Opcjonalne pole wyboru (np. "usuń też dyski")."""

    def __init__(self, parent: QWidget | None, title: str, body: str, confirm_text: str,
                 *, danger: bool = False, checkbox: str = "", checkbox_note: str = "") -> None:
        super().__init__(parent, title, body)
        self.checkbox: QCheckBox | None = None
        if checkbox:
            self.checkbox = QCheckBox(checkbox)
            self._layout.addWidget(self.checkbox)
            if checkbox_note:
                note = QLabel(checkbox_note, objectName="cardNote")
                note.setWordWrap(True)
                note.setTextFormat(Qt.TextFormat.PlainText)
                self._layout.addWidget(note)

        cancel = QPushButton(icons.icon("close"), self.tr("Anuluj"))
        cancel.setDefault(True)  # DLACZEGO: Enter nie może przypadkiem usunąć maszyny
        cancel.clicked.connect(self.reject)
        confirm = QPushButton(confirm_text)
        confirm.setProperty("danger" if danger else "primary", True)
        confirm.clicked.connect(self.accept)
        self._buttons.addWidget(cancel)
        self._buttons.addWidget(confirm)
        self._finish_layout()

    def checked(self) -> bool:
        return self.checkbox is not None and self.checkbox.isChecked()
