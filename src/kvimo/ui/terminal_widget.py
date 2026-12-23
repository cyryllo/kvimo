"""Prosty widżet terminala: emulacja VT100/xterm przez bibliotekę pyte, rysowanie w Qt.

DLACZEGO własny: QTermWidget (biblioteka terminala z LXQt) jest w Debianie
tylko dla C++, bez dowiązań do PyQt6 (sprawdzone: libqtermwidget6, brak
modułu Pythona). Plan przewidywał wtedy własny prosty widżet. pyte robi całą
emulację (kody sterujące, kolory, kursor), a tu tylko rysujemy siatkę znaków
i zamieniamy klawisze na bajty.

Obsługa: kolory 16/256/pełne, przewijanie historii kółkiem, zaznaczanie myszą,
Ctrl+Shift+C kopiuje, Ctrl+Shift+V wkleja.
"""

from __future__ import annotations

import pyte
from PyQt6.QtCore import QPoint, QRect, QSize, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor, QFont, QFontMetrics, QGuiApplication, QKeyEvent, QMouseEvent, QPainter, QPaintEvent,
    QResizeEvent, QWheelEvent,
)
from PyQt6.QtWidgets import QWidget

from kvimo.ui import theme

HISTORY = 3000   # linii w historii przewijania

# Klawisze specjalne -> sekwencje xterm.
_KEYS = {
    Qt.Key.Key_Return: b"\r", Qt.Key.Key_Enter: b"\r", Qt.Key.Key_Backspace: b"\x7f",
    Qt.Key.Key_Tab: b"\t", Qt.Key.Key_Escape: b"\x1b",
    Qt.Key.Key_Up: b"\x1b[A", Qt.Key.Key_Down: b"\x1b[B",
    Qt.Key.Key_Right: b"\x1b[C", Qt.Key.Key_Left: b"\x1b[D",
    Qt.Key.Key_Home: b"\x1b[H", Qt.Key.Key_End: b"\x1b[F",
    Qt.Key.Key_PageUp: b"\x1b[5~", Qt.Key.Key_PageDown: b"\x1b[6~",
    Qt.Key.Key_Insert: b"\x1b[2~", Qt.Key.Key_Delete: b"\x1b[3~",
    **{getattr(Qt.Key, f"Key_F{n}"): code for n, code in (
        (1, b"\x1bOP"), (2, b"\x1bOQ"), (3, b"\x1bOR"), (4, b"\x1bOS"),
        (5, b"\x1b[15~"), (6, b"\x1b[17~"), (7, b"\x1b[18~"), (8, b"\x1b[19~"),
        (9, b"\x1b[20~"), (10, b"\x1b[21~"), (11, b"\x1b[23~"), (12, b"\x1b[24~"))},
}
_NAMED = ("black", "red", "green", "brown", "blue", "magenta", "cyan", "white")


def key_bytes(key: int, text: str, modifiers: Qt.KeyboardModifier) -> bytes:
    """Bajty dla wciśniętego klawisza (pusty ciąg: nic nie wysyłać)."""
    ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
    alt = bool(modifiers & Qt.KeyboardModifier.AltModifier)
    if key in _KEYS:
        return _KEYS[key]
    if ctrl and Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
        return bytes([key - Qt.Key.Key_A + 1])          # Ctrl+A..Z -> 0x01..0x1a
    if ctrl and key == Qt.Key.Key_Space:
        return b"\x00"
    if text:
        data = text.encode("utf-8")
        return b"\x1b" + data if alt else data
    return b""


class TerminalWidget(QWidget):
    """Ekran terminala. `send(bytes)`: dane od użytkownika; `resized(kolumny, wiersze)`."""

    send = pyqtSignal(bytes)
    resized = pyqtSignal(int, int)

    def __init__(self) -> None:
        super().__init__(objectName="terminal")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        font = theme.monospace_font()
        font.setPixelSize(theme.METRICS.font_size)
        self.setFont(font)
        metrics = QFontMetrics(font)
        self._cw = max(1, metrics.horizontalAdvance("M"))
        self._ch = max(1, metrics.height())
        self._ascent = metrics.ascent()
        self.screen = pyte.HistoryScreen(80, 24, history=HISTORY, ratio=0.5)
        self.screen.set_mode(pyte.modes.LNM)   # \n jak \r\n: konsola szeregowa wysyła same \n
        self.stream = pyte.ByteStream(self.screen)
        self._sel_start: QPoint | None = None
        self._sel_end: QPoint | None = None
        self.setMinimumSize(QSize(self._cw * 20, self._ch * 5))

    # --- dane ----------------------------------------------------------------

    def feed(self, data: bytes) -> None:
        self.stream.feed(data)
        self.update()

    def reset(self) -> None:
        self.screen.reset()
        self._sel_start = self._sel_end = None
        self.update()

    def size_in_cells(self) -> tuple[int, int]:
        return max(20, self.width() // self._cw), max(5, self.height() // self._ch)

    # --- rysowanie --------------------------------------------------------------

    @staticmethod
    def color(name: str, default: str) -> QColor:
        p = theme.current()
        if name == "default":
            return QColor(default)
        if name in _NAMED:
            return QColor(p.terminal_colors[_NAMED.index(name)])
        if name.startswith("bright") and name[6:] in _NAMED:
            return QColor(p.terminal_colors[8 + _NAMED.index(name[6:])])
        if len(name) == 6:
            return QColor("#" + name)
        return QColor(default)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        p = theme.current()
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(p.console_bg))
        painter.setFont(self.font())
        bold = QFont(self.font())
        bold.setBold(True)
        selected = self._selection()
        for y in range(self.screen.lines):
            row = self.screen.buffer[y]
            for x in range(self.screen.columns):
                char = row[x]
                fg = self.color(char.fg, p.console_text)
                bg = self.color(char.bg, p.console_bg)
                if char.reverse:
                    fg, bg = bg, fg
                if selected and self._in_selection(x, y, selected):
                    fg, bg = QColor(p.console_bg), QColor(p.console_text)
                rect = QRect(x * self._cw, y * self._ch, self._cw, self._ch)
                if bg != QColor(p.console_bg):
                    painter.fillRect(rect, bg)
                if char.data and char.data != " ":
                    painter.setFont(bold if char.bold else self.font())
                    painter.setPen(fg)
                    painter.drawText(rect.x(), rect.y() + self._ascent, char.data)
        # Kursor (gdy nie przewijamy historii i program go nie ukrył)
        cur = self.screen.cursor
        if not cur.hidden and not self.screen.history.position < self.screen.history.size:
            rect = QRect(cur.x * self._cw, cur.y * self._ch, self._cw, self._ch)
            painter.setPen(QColor(p.console_text))
            if self.hasFocus():
                painter.fillRect(rect, QColor(p.console_text))
                ch = self.screen.buffer[cur.y][cur.x].data
                if ch and ch != " ":
                    painter.setPen(QColor(p.console_bg))
                    painter.drawText(rect.x(), rect.y() + self._ascent, ch)
            else:
                painter.drawRect(rect.adjusted(0, 0, -1, -1))
        painter.end()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        cols, rows = self.size_in_cells()
        if (cols, rows) != (self.screen.columns, self.screen.lines):
            self.screen.resize(rows, cols)
            self.resized.emit(cols, rows)

    # --- klawiatura i schowek ----------------------------------------------------

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        mods = event.modifiers()
        ctrl_shift = (mods & Qt.KeyboardModifier.ControlModifier
                      and mods & Qt.KeyboardModifier.ShiftModifier)
        if ctrl_shift and event.key() == Qt.Key.Key_C:
            self.copy()
            return
        if ctrl_shift and event.key() == Qt.Key.Key_V:
            self.paste()
            return
        data = key_bytes(event.key(), event.text(), mods)
        if data:
            # Pisanie przewija widok na dół, jak w zwykłym terminalu.
            while self.screen.history.position < self.screen.history.size:
                self.screen.next_page()
            self._sel_start = self._sel_end = None
            self.send.emit(data)
            self.update()

    def focusNextPrevChild(self, _next: bool) -> bool:  # noqa: N802
        return False   # Tab ma trafić do terminala, nie przenosić fokusu

    def paste(self) -> None:
        text = QGuiApplication.clipboard().text()
        if text:
            self.send.emit(text.replace("\r\n", "\r").replace("\n", "\r").encode("utf-8"))

    def copy(self) -> None:
        text = self.selected_text()
        if text:
            QGuiApplication.clipboard().setText(text)

    # --- zaznaczanie i przewijanie --------------------------------------------------

    def _cell(self, pos: QPoint) -> QPoint:
        return QPoint(min(max(0, pos.x() // self._cw), self.screen.columns - 1),
                      min(max(0, pos.y() // self._ch), self.screen.lines - 1))

    def _selection(self) -> tuple[tuple[int, int], tuple[int, int]] | None:
        if self._sel_start is None or self._sel_end is None or self._sel_start == self._sel_end:
            return None
        a = (self._sel_start.y(), self._sel_start.x())
        b = (self._sel_end.y(), self._sel_end.x())
        return (a, b) if a <= b else (b, a)

    @staticmethod
    def _in_selection(x: int, y: int, sel: tuple[tuple[int, int], tuple[int, int]]) -> bool:
        return sel[0] <= (y, x) <= sel[1]

    def selected_text(self) -> str:
        sel = self._selection()
        if sel is None:
            return ""
        (y0, x0), (y1, x1) = sel
        lines = []
        for y in range(y0, y1 + 1):
            row = self.screen.buffer[y]
            start = x0 if y == y0 else 0
            end = x1 if y == y1 else self.screen.columns - 1
            lines.append("".join(row[x].data for x in range(start, end + 1)).rstrip())
        return "\n".join(lines)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self.setFocus()
        if event.button() == Qt.MouseButton.LeftButton:
            self._sel_start = self._sel_end = self._cell(event.position().toPoint())
            self.update()
        elif event.button() == Qt.MouseButton.MiddleButton:
            self.paste()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._sel_start is not None:
            self._sel_end = self._cell(event.position().toPoint())
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        # Jak w terminalach Linuksa: zaznaczenie trafia do schowka zaznaczenia.
        text = self.selected_text()
        if text:
            QGuiApplication.clipboard().setText(text, QGuiApplication.clipboard().Mode.Selection)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        if event.angleDelta().y() > 0:
            self.screen.prev_page()
        else:
            self.screen.next_page()
        self.update()
