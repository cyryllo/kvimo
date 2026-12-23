"""Motywy: czytelność kolorów, przełączanie w trakcie pracy i zapis ustawienia."""

from __future__ import annotations

from pathlib import Path

import pytest
from PyQt6.QtGui import QColor, QIcon
from PyQt6.QtWidgets import QApplication

from kvimo.core import settings
from kvimo.ui import icons, theme

PALETTES = {"light": theme.LIGHT, "dark": theme.DARK}


def _luminance(color: str) -> float:
    c = QColor(color)
    parts = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
             for v in (c.redF(), c.greenF(), c.blueF())]
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("name", list(PALETTES))
def test_text_is_readable(name: str) -> None:
    p = PALETTES[name]
    pairs = [(text, back) for text in (p.text, p.text_muted, p.accent_text, p.error)
             for back in (p.surface, p.background, p.sidebar)]
    pairs += [(p.on_accent, p.accent), (p.on_accent, p.accent_hover) if name == "light" else
              (p.on_accent, p.accent), (p.on_accent, p.danger), (p.pill_ok_text, p.pill_ok_bg),
              (p.pill_warn_text, p.pill_warn_bg), (p.console_text, p.console_bg),
              (p.text, p.pill_ok_bg)]
    pairs += [(s, p.surface) for s in (p.state_running, p.state_paused, p.state_off, p.state_other)]
    bad = [(a, b, round(contrast(a, b), 2)) for a, b in pairs if contrast(a, b) < 4.5]
    assert not bad


def test_badges_are_readable_with_white_mark() -> None:
    colors = [*theme.SYSTEM_COLORS.values(), *theme.LIGHT.badges]
    assert not [c for c in colors if contrast("#FFFFFF", c) < 4.5]


def _color_of(icon: QIcon) -> set[int]:
    image = icon.pixmap(24, 24).toImage()
    return {QColor(image.pixelColor(x, y)).lightness() for x in range(image.width())
            for y in range(image.height()) if image.pixelColor(x, y).alpha() == 255}


def test_existing_icon_follows_theme(app: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    # Podmiana palety zamiast theme.apply: przeliczanie stylu okien z innych testów trwa.
    icon = icons.icon("plus")   # ta sama ikona, nie nowa
    light = _color_of(icon)
    monkeypatch.setattr(theme, "_current", theme.DARK)
    assert max(light) < 128 < min(_color_of(icon))


def test_stylesheet_has_no_light_colors_in_dark() -> None:
    dark = theme.stylesheet(theme.DARK)
    for name in ("background", "surface", "sidebar", "border", "text", "text_muted"):
        assert getattr(theme.LIGHT, name) not in dark or name == "surface"   # biel: tekst na akcencie
    assert "background: #FFFFFF" not in dark


def test_system_theme(app: QApplication, monkeypatch: pytest.MonkeyPatch) -> None:
    from PyQt6.QtCore import Qt

    class Hints:
        scheme = Qt.ColorScheme.Dark

        def colorScheme(self) -> Qt.ColorScheme:  # noqa: N802
            return self.scheme

    hints = Hints()
    monkeypatch.setattr(theme.QGuiApplication, "styleHints", staticmethod(lambda: hints))
    assert theme.palette_for("") is theme.DARK
    assert theme.palette_for("light") is theme.LIGHT   # wybór użytkownika wygrywa
    hints.scheme = Qt.ColorScheme.Unknown
    assert theme.palette_for("") is theme.LIGHT


@pytest.mark.parametrize("value", ["", "light", "dark"])
def test_theme_setting_is_saved(tmp_path: Path, value: str) -> None:
    file = tmp_path / "settings.toml"
    settings.save(settings.Settings(theme=value), file)
    assert settings.load(file).theme == value


def test_unknown_theme_in_file_is_ignored(tmp_path: Path) -> None:
    file = tmp_path / "settings.toml"
    file.write_text('theme = "różowy"\n', encoding="utf-8")
    assert settings.load(file).theme == ""
