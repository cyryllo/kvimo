"""Motyw interfejsu: wszystkie kolory, rozmiary i czcionki w jednym miejscu.

DLACZEGO: później dojdzie ciemny motyw jako drugi zestaw wartości. Okienka
nie mogą mieć kolorów wpisanych na sztywno, tylko nazwy obiektów (objectName)
i właściwości, do których odwołuje się arkusz stylów poniżej.
Wartości pochodzą z mockupu okna głównego (docs/).
"""

from __future__ import annotations

from dataclasses import dataclass

from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtWidgets import QApplication


@dataclass(frozen=True)
class Palette:
    background: str = "#EEF1F5"     # tło okna
    surface: str = "#FFFFFF"        # karty, górny pasek
    sidebar: str = "#F7F8FA"        # lewa kolumna (etap 1)
    border: str = "#D9DEE7"         # ramki kart
    control_border: str = "#C5CCD8" # ramki przycisków drugorzędnych
    text: str = "#1B2230"
    text_muted: str = "#4A5464"
    accent: str = "#2456D6"
    accent_hover: str = "#173C9C"
    on_accent: str = "#FFFFFF"
    ok: str = "#1B7F4B"             # kropka "Połączono"
    error: str = "#B42318"
    pending: str = "#8A94A6"        # kropka "Łączenie..."
    console_bg: str = "#111827"     # tło pola ze szczegółami technicznymi
    console_text: str = "#E5E7EB"


@dataclass(frozen=True)
class Metrics:
    radius_button: int = 8
    radius_card: int = 12
    button_min_height: int = 44
    font_size: int = 14
    font_size_small: int = 13
    font_size_title: int = 20
    font_size_brand: int = 16
    icon_brand: int = 28
    card_width: int = 600
    status_dot: int = 10


LIGHT = Palette()
METRICS = Metrics()

# Inter jak w projekcie; jeśli nie ma jej w systemie, Qt weźmie kolejną z listy.
FONT_FAMILIES = ["Inter", "Noto Sans", "Cantarell", "Segoe UI", "sans-serif"]


def stylesheet(p: Palette = LIGHT, m: Metrics = METRICS) -> str:
    """Arkusz stylów Qt dla całego programu."""
    return f"""
    QWidget {{
        color: {p.text};
        font-size: {m.font_size}px;
    }}
    QMainWindow, #central {{
        background: {p.background};
    }}
    #header {{
        background: {p.surface};
        border-bottom: 1px solid {p.border};
    }}
    #brand {{
        font-size: {m.font_size_brand}px;
        font-weight: 700;
    }}
    #statusText {{
        color: {p.text_muted};
        font-size: {m.font_size_small}px;
    }}
    #statusDot {{
        border-radius: {m.status_dot // 2}px;
        min-width: {m.status_dot}px; max-width: {m.status_dot}px;
        min-height: {m.status_dot}px; max-height: {m.status_dot}px;
        background: {p.pending};
    }}
    #statusDot[state="ok"] {{ background: {p.ok}; }}
    #statusDot[state="error"] {{ background: {p.error}; }}
    #card {{
        background: {p.surface};
        border: 1px solid {p.border};
        border-radius: {m.radius_card}px;
    }}
    #cardTitle {{
        font-size: {m.font_size_title}px;
        font-weight: 600;
    }}
    #cardTitle[state="error"] {{ color: {p.error}; }}
    #cardBody, #cardHint {{
        color: {p.text_muted};
    }}
    #details {{
        background: {p.console_bg};
        color: {p.console_text};
        border-radius: {m.radius_button}px;
        font-size: {m.font_size_small}px;
        padding: 8px;
    }}
    QPushButton {{
        min-height: {m.button_min_height}px;
        padding: 0 18px;
        border: 1px solid {p.control_border};
        border-radius: {m.radius_button}px;
        background: {p.surface};
        font-weight: 500;
    }}
    QPushButton:hover {{ border-color: {p.accent}; }}
    QPushButton[primary="true"] {{
        background: {p.accent};
        color: {p.on_accent};
        border: 0;
        font-weight: 600;
    }}
    QPushButton[primary="true"]:hover {{ background: {p.accent_hover}; }}
    """


def monospace_font() -> QFont:
    """Czcionka o stałej szerokości dla szczegółów technicznych i (później) terminala."""
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    font.setPixelSize(METRICS.font_size_small)
    return font


def apply(app: QApplication) -> None:
    """Ustawia czcionkę i arkusz stylów dla całej aplikacji."""
    font = QFont()
    font.setFamilies(FONT_FAMILIES)
    font.setPixelSize(METRICS.font_size)
    app.setFont(font)
    app.setStyleSheet(stylesheet())
