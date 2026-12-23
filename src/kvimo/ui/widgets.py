"""Własne widżety z makiety: suwak ze strefami i przełącznik.

ZoneSlider: suwak ze skokiem (wartości z podziałki), pod nim pasek stref
(zielona: bezpiecznie, żółta: host może zwolnić, ciemnoczerwona: zablokowane)
i podziałka z liczbami. Zablokowane wartości są szare i przekreślone, a suwak
nie wchodzi w strefę zablokowaną (plan, etap 1).
Kolory i rozmiary pochodzą z theme.py.
"""

from __future__ import annotations

import math
from collections.abc import Callable

from PyQt6.QtCore import QEvent, QObject, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPaintEvent
from PyQt6.QtWidgets import (
    QAbstractButton, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)

from kvimo.core.builder import SliderLimits, Zone
from kvimo.ui import theme

# Połowa szerokości uchwytu suwaka (arkusz stylów: 20 px). Pasek i podziałka
# zaczynają się i kończą w środku uchwytu w skrajnych położeniach.
HANDLE_HALF = 10
MIN_LABEL_SPACING = 26   # px; przy gęstszej podziałce pokazujemy co n-tą liczbę


class _WheelFilter(QObject):
    def eventFilter(self, _obj: QObject | None, event: QEvent | None) -> bool:  # noqa: N802
        if event is not None and event.type() == QEvent.Type.Wheel:
            event.ignore()   # nieprzyjęte zdarzenie dostaje rodzic, więc strona się przewija
            return True
        return False


def ignore_wheel(widget: QWidget) -> None:
    """Kółko myszy nad `widget` przewija stronę, a nie zmienia wartości.

    DLACZEGO: Qt zmienia kółkiem suwaki, listy i pola liczbowe pod kursorem, więc przy
    przewijaniu ustawień łatwo było niechcący zmienić np. pamięć maszyny.
    """
    widget.installEventFilter(_WheelFilter(widget))


def zone_color(zone: Zone) -> QColor:
    p = theme.current()
    return QColor({Zone.SAFE: p.zone_safe, Zone.WARN: p.zone_warn,
                   Zone.BLOCKED: p.zone_blocked}[zone])


class ZoneScale(QWidget):
    """Pasek stref i podziałka pod suwakiem (tylko rysowanie)."""

    def __init__(self) -> None:
        super().__init__()
        self.limits: SliderLimits | None = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(theme.METRICS.zone_bar_height + 32)

    def set_limits(self, limits: SliderLimits) -> None:
        self.limits = limits
        self.update()

    def _x(self, i: int) -> float:
        n = len(self.limits.values) if self.limits else 1
        if n <= 1:
            return self.width() / 2
        return HANDLE_HALF + i * (self.width() - 2 * HANDLE_HALF) / (n - 1)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        if self.limits is None:
            return
        lim = self.limits
        values = lim.values
        p = theme.current()
        bar_h = theme.METRICS.zone_bar_height
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Pasek stref: odcinek kończący się na wartości v ma kolor strefy v.
        left, right = self._x(0), self._x(len(values) - 1)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(left, 0, max(right - left, 1), bar_h), bar_h / 2, bar_h / 2)
        painter.setClipPath(clip)
        if len(values) == 1:
            painter.fillRect(QRectF(left - HANDLE_HALF, 0, 2 * HANDLE_HALF, bar_h),
                             zone_color(lim.zone(values[0])))
        for i in range(len(values) - 1):
            x0, x1 = self._x(i), self._x(i + 1)
            painter.fillRect(QRectF(x0, 0, x1 - x0 + 0.5, bar_h), zone_color(lim.zone(values[i + 1])))
        painter.setClipping(False)

        # Podziałka z liczbami
        spacing = (right - left) / max(len(values) - 1, 1)
        every = max(1, math.ceil(MIN_LABEL_SPACING / spacing)) if spacing > 0 else 1
        font = QFont(self.font())
        font.setPixelSize(theme.METRICS.font_size_tiny)
        for i, v in enumerate(values):
            x = self._x(i)
            painter.fillRect(QRectF(x - 1, bar_h + 4, 2, 6), QColor(p.tick))
            last = i == len(values) - 1
            if i % every and not last:
                continue
            blocked = lim.zone(v) is Zone.BLOCKED
            font.setStrikeOut(blocked)
            painter.setFont(font)
            painter.setPen(QColor(p.tick_blocked if blocked else p.text))
            rect = QRectF(x - 30, bar_h + 12, 60, 18)
            painter.drawText(rect, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, str(v))
        painter.end()


class ZoneSlider(QWidget):
    """Tytuł z wartością, suwak, pasek stref, podziałka i podpowiedź pod spodem."""

    changed = pyqtSignal(int)   # nowa wartość (z podziałki, np. GB)

    def __init__(self, title: str, value_text: Callable[[int], str]) -> None:
        super().__init__()
        self._value_text = value_text
        self.limits: SliderLimits | None = None
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(6)

        head = QHBoxLayout()
        self.title = QLabel(title, objectName="sliderTitle")
        self.value_label = QLabel(objectName="sliderValue")
        head.addWidget(self.title)
        head.addStretch(1)
        head.addWidget(self.value_label)
        col.addLayout(head)

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setAccessibleName(title)
        self.slider.setPageStep(1)
        ignore_wheel(self.slider)
        self.slider.valueChanged.connect(self._on_moved)
        col.addWidget(self.slider)
        self.scale = ZoneScale()
        col.addWidget(self.scale)
        self.hint = QLabel(objectName="cardNote")
        self.hint.setWordWrap(True)
        col.addWidget(self.hint)

    def set_limits(self, limits: SliderLimits, value: int | None = None) -> None:
        self.limits = limits
        self.slider.blockSignals(True)
        self.slider.setRange(0, len(limits.values) - 1)
        self.slider.blockSignals(False)
        self.scale.set_limits(limits)
        self.slider.setEnabled(limits.possible)
        self.set_value(limits.default if value is None else value)

    def set_value(self, value: int) -> None:
        if self.limits is None:
            return
        value = self.limits.clamp(value)
        self.slider.setValue(self.limits.values.index(value))
        self._show(value)

    def value(self) -> int:
        if self.limits is None:
            return 0
        return self.limits.values[self.slider.value()]

    def _on_moved(self, index: int) -> None:
        if self.limits is None:
            return
        wanted = self.limits.values[index]
        allowed = self.limits.clamp(wanted)
        if allowed != wanted:
            # Suwak nie wchodzi w strefę zablokowaną: cofamy go do granicy.
            self.slider.setValue(self.limits.values.index(allowed))
            return
        self._show(allowed)
        self.changed.emit(allowed)

    def _show(self, value: int) -> None:
        self.value_label.setText(self._value_text(value))
        self.slider.setAccessibleDescription(self._value_text(value))


class IconLabel(QWidget):
    """Sama ikona. Rysuje ją od nowa przy każdym odświeżeniu, więc zmienia się z motywem."""

    def __init__(self, icon: QIcon, size: int) -> None:
        super().__init__()
        self._icon = icon
        self.setFixedSize(size, size)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        self._icon.paint(painter, self.rect())
        painter.end()


class ToggleSwitch(QAbstractButton):
    """Przełącznik włącz/wyłącz (52x28 px w polu 44 px wysokości, jak w makiecie)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        m = theme.METRICS
        self.setFixedSize(m.toggle_width, m.button_min_height)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def sizeHint(self) -> QSize:  # noqa: N802
        m = theme.METRICS
        return QSize(m.toggle_width, m.button_min_height)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        m, p = theme.METRICS, theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(0.45)   # nieaktywny przełącznik ma wyglądać na nieaktywny
        top = (self.height() - m.toggle_height) / 2
        track = QRectF(0, top, m.toggle_width, m.toggle_height)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p.accent if self.isChecked() else p.toggle_off))
        painter.drawRoundedRect(track, m.toggle_height / 2, m.toggle_height / 2)
        knob = m.toggle_height - 6
        x = m.toggle_width - knob - 3 if self.isChecked() else 3
        painter.setBrush(QColor(p.on_accent))
        painter.drawEllipse(QRectF(x, top + 3, knob, knob))
        if self.hasFocus():
            pen = painter.pen()
            painter.setPen(QColor(p.accent_hover))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(track.adjusted(-2, -2, 2, 2), m.toggle_height / 2 + 2,
                                    m.toggle_height / 2 + 2)
            painter.setPen(pen)
        painter.end()


class ChoiceButton(QPushButton):
    """Kafelek wyboru z tytułem i opisem (jak "Zwykła" / "Karta dedykowana" w makiecie)."""

    def __init__(self, title: str, description: str) -> None:
        super().__init__(objectName="choice")
        self.setCheckable(True)
        col = QVBoxLayout(self)
        col.setContentsMargins(16, 14, 16, 14)
        col.setSpacing(6)
        t = QLabel(title, objectName="cardHeading")
        d = QLabel(description, objectName="cardNote")
        d.setWordWrap(True)
        for label in (t, d):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            col.addWidget(label)
        self._column = col
        self.setAccessibleName(f"{title}. {description}")
        # Wysokość zależy od szerokości (zawijany opis). Qt pyta o nią przycisk,
        # nie układ w środku, więc przekazujemy pytanie do układu.
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def hasHeightForWidth(self) -> bool:  # noqa: N802 (nazwa z Qt)
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._column.totalHeightForWidth(width)

    def sizeHint(self) -> QSize:  # noqa: N802
        # Ta sama podstawowa szerokość dla każdego kafelka: siatka dzieli resztę
        # miejsca po równo, niezależnie od długości opisu.
        return QSize(200, self.heightForWidth(200))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(160, self.heightForWidth(160))
