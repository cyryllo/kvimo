"""Ikony kreskowe przycisków, w jednym stylu (jak w makiecie w docs/).

CO: icon("play") zwraca QIcon narysowany z SVG w kolorze tekstu przycisku.
DLACZEGO SVG w kodzie, a nie pliki: kolor kreski musi pochodzić z motywu
(theme.py), a Qt nie obsługuje "currentColor". Rysujemy więc SVG z kolorem
wstawionym z palety, osobno dla przycisku aktywnego i wyłączonego, w chwili rysowania.
"""

from __future__ import annotations

from functools import lru_cache
from importlib import resources

from PyQt6.QtCore import QByteArray, QRect, QRectF, QSize, Qt
from PyQt6.QtGui import QIcon, QIconEngine, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

from kvimo.ui import theme

# Kształty w siatce 24x24, kreska 2 px, zaokrąglone końce.
_SHAPES: dict[str, str] = {
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "monitor": '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
    "pause": '<path d="M9 5v14M15 5v14"/>',
    "play": '<path d="M8 5.5v13l10.5-6.5z"/>',
    "power": '<path d="M12 3v9"/><path d="M6.3 7.5a8 8 0 1 0 11.4 0"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="1.5"/>',
    "trash": '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
    "camera": ('<path d="M4 8h3l2-3h6l2 3h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9'
               'a1 1 0 0 1 1-1z"/><circle cx="12" cy="13" r="3.5"/>'),
    "restore": '<path d="M4 9h11a5 5 0 0 1 0 10H8"/><path d="M8 5L4 9l4 4"/>',
    "refresh": '<path d="M20 12a8 8 0 1 1-2.3-5.7"/><path d="M20 4v5h-5"/>',
    "download": '<path d="M12 4v11M7 10.5l5 5 5-5M5 20h14"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "back": '<path d="M19 12H5M11 6l-6 6 6 6"/>',
    "next": '<path d="M5 12h14M13 6l6 6-6 6"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    "disc": '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="2.5"/>',
    "drive": '<rect x="3" y="6" width="18" height="12" rx="2"/><path d="M7 14h.01M11 14h6"/>',
    "grow": '<path d="M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7"/>',
    "copy": ('<rect x="8" y="8" width="12" height="12" rx="2"/>'
             '<path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>'),
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "network": ('<rect x="9" y="3" width="6" height="5" rx="1"/><rect x="3" y="16" width="6" '
                'height="5" rx="1"/><rect x="15" y="16" width="6" height="5" rx="1"/>'
                '<path d="M12 8v4M6 16v-2h12v2"/>'),
    "chevron_down": '<path d="M6 9l6 6 6-6"/>',
    "settings": ('<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/>'
                 '<circle cx="8" cy="17" r="2"/>'),
    # Kółko z literą i: "Ogólne" w widoku Szczegóły.
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
    # Wtyczka USB: urządzenia USB.
    "usb": ('<path d="M12 3v14"/><path d="M9 6l3-3 3 3"/><circle cx="12" cy="19" r="2"/>'
            '<path d="M12 13l-4-2V8M12 11l4-2V7"/><rect x="15" y="5" width="2" height="2"/>'
            '<circle cx="8" cy="7" r="1"/>'),
    # Podkładka z kartką: schowek.
    "clipboard": ('<rect x="6" y="4" width="12" height="17" rx="2"/>'
                  '<path d="M9 4V3h6v1M9 10h6M9 14h6"/>'),
    # Trzy kropki: menu "Więcej".
    "more": ('<circle cx="5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/>'
             '<circle cx="19" cy="12" r="1.2"/>'),
    # Układ scalony z nóżkami: "Mój komputer" (sprawdzenie sprzętu).
    "chip": ('<rect x="7" y="7" width="10" height="10" rx="1.5"/>'
             '<path d="M10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4"/>'),
}


def _svg(shape: str, color: str) -> bytes:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        f'{_SHAPES[shape]}</svg>'
    ).encode()


def _render(svg: bytes, size: int) -> QPixmap:
    # Rysujemy w 2x, żeby ikona była ostra na ekranach o dużej gęstości.
    scale = 2
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(svg))
    painter = QPainter(pixmap)
    renderer.render(painter, QRectF(0, 0, size * scale, size * scale))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


class _Engine(QIconEngine):
    """Rysuje ikonę kolorem z bieżącego motywu.

    DLACZEGO nie gotowe obrazki: po zmianie motywu w trakcie pracy ikony na wszystkich
    otwartych oknach musiałyby powstać od nowa. Tak zmieniają się same przy odświeżeniu.
    """

    def __init__(self, shape: str, role: str) -> None:
        super().__init__()
        self._shape, self._role = shape, role

    def paint(self, painter: QPainter, rect: QRect, mode: QIcon.Mode, _state: QIcon.State) -> None:
        p = theme.current()
        color = p.text_disabled if mode is QIcon.Mode.Disabled else getattr(p, self._role)
        QSvgRenderer(QByteArray(_svg(self._shape, color))).render(painter, QRectF(rect))

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        pixmap = QPixmap(size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        self.paint(painter, QRect(0, 0, size.width(), size.height()), mode, state)
        painter.end()
        return pixmap

    def clone(self) -> QIconEngine:
        return _Engine(self._shape, self._role)


def icon(shape: str, on_accent: bool = False, accent: bool = False) -> QIcon:
    """Ikona `shape`: zwykła, biała na przycisku w kolorze akcentu (on_accent)
    albo w kolorze akcentu (accent, np. główna akcja w pasku narzędzi)."""
    if shape not in _SHAPES:
        raise KeyError(shape)
    return QIcon(_Engine(shape, "on_accent" if on_accent else "accent_text" if accent else "text"))


# Znaki systemów na kafle maszyn, wypełnione, w siatce 24x24. Oba narysowane dla Kvimo:
# logo Windows jest zastrzeżone, a pingwin nie jest kopią Tuksa, więc nie ma tu cudzej grafiki.
_SYSTEMS: dict[str, str] = {
    "windows": ('<g fill="{light}"><rect x="4" y="4" width="7.4" height="7.4" rx="1"/>'
                '<rect x="12.6" y="4" width="7.4" height="7.4" rx="1"/>'
                '<rect x="4" y="12.6" width="7.4" height="7.4" rx="1"/>'
                '<rect x="12.6" y="12.6" width="7.4" height="7.4" rx="1"/></g>'),
    "linux": ('<path d="M12 1.6c-3 0-4.6 2.200-4.600 5.200 0 2.600-3.200 5.400-3.200 9.600 0 3.600 3.200 5.800 '
              '7.800 5.800s7.800-2.200 7.800-5.800c0-4.200-3.200-7-3.200-9.600 0-3-1.600-5.200-4.600-5.200z" '
              'fill="{dark}" stroke="{light}" stroke-width="1.2"/>'
              '<path d="M12 9.800c-2.600 0-4.900 3.400-4.900 6.500 0 2.700 2.100 4.200 4.900 4.200s4.900-1.500 4.900-4.200'
              'c0-3.100-2.300-6.500-4.900-6.500z" fill="{light}"/>'
              '<circle cx="10.300" cy="6.200" r="1.150" fill="{light}"/>'
              '<circle cx="13.700" cy="6.200" r="1.150" fill="{light}"/>'
              '<path d="M9.900 8.100h4.200L12 10.600z" fill="{beak}"/>'
              '<ellipse cx="8.400" cy="21.400" rx="3" ry="1.500" fill="{beak}"/>'
              '<ellipse cx="15.600" cy="21.400" rx="3" ry="1.500" fill="{beak}"/>'),
}


@lru_cache(maxsize=None)
def system_pixmap(system: str, size: int) -> QPixmap:
    """Znak systemu na kolorową plakietkę maszyny.

    DLACZEGO logo dystrybucji tylko z motywu ikon: większość z nich jest zastrzeżona,
    więc Kvimo ich nie dołącza, ale wiele motywów (np. Papirus) już je ma. Wyjątkiem
    jest Debian, który pozwala na to licencją. Reszta dostaje pingwina.
    """
    p = theme.LIGHT   # plakietki są takie same w obu motywach
    if system not in _SYSTEMS:
        for name in (f"distributor-logo-{system}", f"distributor-logo-{system}-linux"):
            if QIcon.hasThemeIcon(name):
                return QIcon.fromTheme(name).pixmap(size, size)
        if system == "debian":
            svg = resources.files("kvimo.resources").joinpath("debian.svg").read_bytes()
            return _render(svg, size)
        system = "linux"
    body = _SYSTEMS[system].format(light=p.on_accent, dark=p.ink, beak=p.zone_warn)
    return _render(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
                   .encode(), size)


def names() -> list[str]:
    return sorted(_SHAPES)


def app_icon() -> QIcon:
    """Ikona programu z pliku SVG w pakiecie."""
    path = resources.files("kvimo.resources").joinpath("kvimo.svg")
    return QIcon(str(path))
