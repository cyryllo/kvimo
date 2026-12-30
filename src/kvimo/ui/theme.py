"""Motyw interfejsu: wszystkie kolory, rozmiary i czcionki w jednym miejscu.

DLACZEGO: jasny i ciemny motyw to dwa zestawy tych samych nazw. Okienka nie mogą
mieć kolorów wpisanych na sztywno, tylko nazwy obiektów (objectName) i właściwości,
do których odwołuje się arkusz stylów poniżej. Kto rysuje sam, bierze current().
Wartości pochodzą z makiety w docs/mockup.html.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from importlib import resources

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QPalette
from PyQt6.QtWidgets import QApplication


@dataclass(frozen=True)
class Palette:
    background: str = "#EEF1F5"     # tło okna
    surface: str = "#FFFFFF"        # karty, górny pasek
    sidebar: str = "#F7F8FA"        # lewa kolumna, ramki informacyjne
    border: str = "#D9DEE7"         # ramki kart
    control_border: str = "#C5CCD8" # ramki przycisków drugorzędnych
    text: str = "#1B2230"
    text_muted: str = "#4A5464"
    text_disabled: str = "#9AA3B2"
    accent: str = "#2456D6"         # tło przycisku głównego, zaznaczenia, suwaki
    accent_text: str = "#2456D6"    # akcent jako tekst albo ikona na karcie
    accent_text_hover: str = "#173C9C"
    accent_hover: str = "#173C9C"
    on_accent: str = "#FFFFFF"
    ok: str = "#1B7F4B"             # kropka "Połączono"
    error: str = "#B42318"          # tekst błędu, kropka "Brak połączenia"
    danger: str = "#B42318"         # tło przycisku, który coś usuwa
    danger_hover: str = "#8E1B13"
    arrow: str = "arrow-light.svg"  # strzałka listy rozwijanej (plik w kvimo/resources)
    ink: str = "#1B2230"            # ciemne części rysunków, w obu motywach takie same
    pending: str = "#8A94A6"        # kropka "Łączenie..."
    console_bg: str = "#111827"     # tło pola ze szczegółami technicznymi
    console_text: str = "#E5E7EB"
    # Stany maszyn (tekst pod nazwą)
    state_running: str = "#17683E"
    state_paused: str = "#8A5A00"
    state_off: str = "#4A5464"
    state_other: str = "#B42318"
    # Plakietki (pigułki) i ramki informacyjne
    pill_ok_bg: str = "#E3F3EA"
    pill_ok_text: str = "#17683E"
    pill_warn_bg: str = "#FDF3D8"
    pill_warn_text: str = "#7A4E00"
    step_todo_bg: str = "#EEF1F5"
    # Suwaki zasobów w kreatorze: strefy i podziałka
    zone_safe: str = "#2E9E63"
    zone_warn: str = "#F0C45A"
    zone_blocked: str = "#8E1F1C"
    tick: str = "#8A93A3"
    tick_blocked: str = "#6B7280"
    toggle_off: str = "#8A93A3"
    # Ekran maszyny, gdy nie ma jeszcze zrzutu
    screen_bg: str = "#1E2A44"
    screen_text: str = "#C5CCD8"
    # 16 kolorów terminala (czarny, czerwony, zielony, żółty, niebieski, fioletowy,
    # turkusowy, biały; potem jasne odmiany). Tło i tekst: console_bg/console_text.
    terminal_colors: tuple[str, ...] = field(default=(
        "#1F2937", "#E5534B", "#57AB5A", "#C69026", "#539BF5", "#B083F0", "#39C5CF", "#D1D5DB",
        "#4B5563", "#FF938A", "#8DDB8C", "#DAAA3F", "#6CB6FF", "#DCBDFB", "#56D4DD", "#F9FAFB",
    ))
    # Kolory plakietek z inicjałami maszyn (wybierane po nazwie)
    badges: tuple[str, ...] = field(default=(
        "#C9302C", "#1F5FBF", "#2B4A8B", "#B5471B", "#0F766E", "#7C3AED", "#9D174D", "#3F6212",
    ))


# Tło plakietki dla znanych dystrybucji (klucze z core/systems.py), dobrane tak, żeby
# biały znak był na nim czytelny. W ciemnym motywie te same.
SYSTEM_COLORS: dict[str, str] = {
    "debian": "#A80030", "ubuntu": "#C34113", "fedora": "#2A5B9C", "linuxmint": "#3E7D22",
    "arch": "#1173A8", "manjaro": "#1E8267", "endeavouros": "#6A3FA8", "opensuse": "#4C8014",
    "rocky": "#0B7A55", "almalinux": "#0B4F8A", "centos": "#7A2A7E", "rhel": "#B3000C",
    "kali": "#2B5FC2", "nixos": "#4465A8", "alpine": "#0D597F", "gentoo": "#54487A",
    "pop": "#2E7C83", "zorin": "#0E73B9", "elementary": "#3A6FB0",
}


def system_color(key: str) -> str:
    return SYSTEM_COLORS.get(key, "")


@dataclass(frozen=True)
class Metrics:
    radius_button: int = 8
    radius_card: int = 12
    radius_item: int = 10
    button_min_height: int = 44
    font_size: int = 14
    font_size_small: int = 13
    font_size_tiny: int = 12
    font_size_title: int = 20
    font_size_page_title: int = 26
    font_size_dialog_title: int = 24
    font_size_card_title: int = 15
    font_size_brand: int = 16
    icon_brand: int = 28
    icon_size: int = 18
    card_width: int = 600
    status_dot: int = 10
    sidebar_width: int = 300
    item_min_height: int = 60
    thumb_width: int = 56
    thumb_height: int = 36
    system_icon: int = 28          # znak systemu na plakietce maszyny
    system_icon_small: int = 14    # ten sam znak w rogu miniatury ekranu
    app_icon: int = 32             # ikona programu z Windows na liście
    launcher_width: int = 420      # małe okno "Otwieram program"
    page_padding: int = 24
    card_padding: int = 20
    gap: int = 16
    toggle_width: int = 52
    toggle_height: int = 28
    zone_bar_height: int = 8
    wizard_width: int = 860
    scrollbar_width: int = 10
    scroll_gap: int = 14             # odstęp treści od paska przewijania
    preview_width: int = 360         # mały podgląd ekranu w widoku Szczegóły
    tool_icon_size: int = 22         # ikony w pasku akcji maszyny (podpis pod ikoną)
    summary_max_width: int = 760     # lista parametrów w widoku Szczegóły
    summary_two_columns_width: int = 900   # od tej szerokości Szczegóły w dwóch kolumnach
    steps_width: int = 720                 # okno z instrukcją krok po kroku (np. dysk w Windows)
    note_height: int = 110                 # pole notatki przy maszynie (ok. 4 linie)
    steps_height: int = 400                # pole z tą instrukcją
    settings_nav_width: int = 240    # lista stron w oknie ustawień maszyny


LIGHT = Palette()
# Ciemny motyw. Kontrast tekstu do tła pilnuje test (tests/test_theme.py): co najmniej 4,5:1.
DARK = Palette(
    arrow="arrow-dark.svg",
    background="#12161D", surface="#1C222C", sidebar="#171C24", border="#2E3643",
    control_border="#465064", text="#E6EAF1", text_muted="#A9B3C3", text_disabled="#6B7587",
    accent="#3565DC", accent_hover="#4A78EA", accent_text="#8FB0FF", accent_text_hover="#B5CBFF",
    ok="#45B97C", error="#FF8A7E", danger="#C03226", danger_hover="#D5463A", pending="#8A94A6",
    console_bg="#0B0F15", console_text="#E5E7EB",
    state_running="#5CCB8F", state_paused="#E3B25A", state_off="#A9B3C3", state_other="#FF8A7E",
    pill_ok_bg="#1C3A2B", pill_ok_text="#7EDCA8", pill_warn_bg="#3D3115", pill_warn_text="#F2CC78",
    step_todo_bg="#262D39",
    zone_blocked="#B0403A", tick="#7C879A", tick_blocked="#8E98A9", toggle_off="#5B6678",
    screen_bg="#0E1420", screen_text="#A9B3C3",
)
METRICS = Metrics()

THEMES = ("light", "dark")   # w ustawieniach jest jeszcze "": tak jak w systemie
_current = LIGHT


def current() -> Palette:
    """Paleta używana teraz. Widżety, które rysują same, pytają o nią przy każdym rysowaniu."""
    return _current

# Inter jak w projekcie; jeśli nie ma jej w systemie, Qt weźmie kolejną z listy.
FONT_FAMILIES = ["Inter", "Noto Sans", "Cantarell", "Segoe UI", "sans-serif"]


def badge_color(name: str) -> str:
    """Kolor plakietki maszyny. Stały dla danej nazwy (suma znaków, bez losowania)."""
    badges = LIGHT.badges   # biały znak na ciemnym kolorze pasuje do obu motywów
    return badges[sum(map(ord, name)) % len(badges)]


def _file(name: str) -> str:
    """Ścieżka rysunku z pakietu: arkusz stylów Qt przyjmuje tylko pliki."""
    return str(resources.files("kvimo.resources").joinpath(name))


def stylesheet(p: Palette, m: Metrics = METRICS) -> str:
    """Arkusz stylów Qt dla całego programu."""
    return f"""
    QWidget {{
        color: {p.text};
        font-size: {m.font_size}px;
    }}
    QMainWindow, #central, #page {{
        background: {p.background};
    }}
    QDialog {{
        background: {p.surface};
    }}
    QScrollArea, #scrollBody {{
        background: transparent;
        border: 0;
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
    #card, #summarySection {{
        background: {p.surface};
        border: 1px solid {p.border};
        border-radius: {m.radius_card}px;
    }}
    #cardTitle {{
        font-size: {m.font_size_title}px;
        font-weight: 600;
    }}
    #cardTitle[state="error"] {{ color: {p.error}; }}
    #cardBody, #cardHint, #cardNote, #rowLabel, #muted {{
        color: {p.text_muted};
    }}
    #cardNote, #muted {{
        font-size: {m.font_size_small}px;
    }}
    #cardNote[state="error"] {{ color: {p.error}; }}
    #key {{
        background: {p.sidebar};
        border: 1px solid {p.control_border};
        border-bottom: 3px solid {p.control_border};
        border-radius: 6px;
        padding: 3px 9px;
        font-weight: 600;
        font-size: {m.font_size_small}px;
    }}
    #cardHeading {{
        font-size: {m.font_size_card_title}px;
        font-weight: 600;
    }}
    #rowValue {{
        font-weight: 500;
    }}
    /* Przycisk w formie odnośnika: "Zmień…" przy sekcjach widoku Szczegóły. */
    QPushButton#linkButton {{
        border: none;
        background: transparent;
        color: {p.accent_text};
        padding: 2px 6px;
        min-height: 0;
    }}
    QPushButton#linkButton:hover {{ color: {p.accent_text_hover}; text-decoration: underline; }}
    /* Lista stron w oknie ustawień maszyny. */
    QListWidget#settingsNav {{
        border: none;
        background: {p.sidebar};
        padding: 8px 0;
        outline: 0;   /* bez ramki fokusu wokół zaznaczonej strony */
    }}
    QListWidget#settingsNav::item {{
        padding: 10px 16px;
        border-radius: {m.radius_item}px;
        margin: 0 8px;
    }}
    QListWidget#settingsNav::item:selected {{
        background: {p.surface};
        color: {p.text};
        font-weight: 600;
    }}
    #details {{
        background: {p.console_bg};
        color: {p.console_text};
        border-radius: {m.radius_button}px;
        font-size: {m.font_size_small}px;
        padding: 8px;
    }}

    /* --- przyciski --- */
    QPushButton, QToolButton#action {{
        min-height: {m.button_min_height}px;
        padding: 0 18px;
        border: 1px solid {p.control_border};
        border-radius: {m.radius_button}px;
        background: {p.surface};
        font-weight: 500;
    }}
    QPushButton:hover, QToolButton#action:hover {{ border-color: {p.accent}; }}
    QPushButton:disabled {{ color: {p.text_disabled}; border-color: {p.border}; }}
    QPushButton[primary="true"] {{
        background: {p.accent};
        color: {p.on_accent};
        border: 0;
        font-weight: 600;
    }}
    QPushButton[primary="true"]:hover {{ background: {p.accent_hover}; }}
    QPushButton[primary="true"]:disabled {{ background: {p.control_border}; color: {p.surface}; }}
    QPushButton[danger="true"] {{
        background: {p.danger};
        color: {p.on_accent};
        border: 0;
        font-weight: 600;
    }}
    QPushButton[danger="true"]:hover {{ background: {p.danger_hover}; }}
    QToolButton#action::menu-indicator {{ image: none; width: 0; }}
    /* Przycisk z samą ikoną w górnym pasku (np. "Mój komputer"). */
    QToolButton#iconButton {{
        border: 1px solid transparent;
        border-radius: {m.radius_button}px;
        background: transparent;
        padding: 6px;
    }}
    QToolButton#iconButton:hover {{ border-color: {p.border}; background: {p.sidebar}; }}
    /* Pasek akcji maszyny: ikona nad podpisem. */
    QToolButton#tool {{
        border: 1px solid transparent;
        border-radius: {m.radius_button}px;
        background: transparent;
        padding: 4px 8px;
        min-width: 64px;
        font-size: {m.font_size_small}px;
        color: {p.text};
    }}
    QToolButton#tool:hover {{ background: {p.surface}; border-color: {p.border}; }}
    QToolButton#tool:pressed {{ background: {p.sidebar}; }}
    QToolButton#tool[primary="true"] {{ color: {p.accent_text}; font-weight: 600; }}
    QToolButton#tool::menu-indicator {{ image: none; width: 0; }}

    /* --- paski przewijania: cienkie, zaokrąglone, bez strzałek --- */
    QScrollBar:vertical {{
        background: transparent;
        width: {m.scrollbar_width}px;
        margin: 2px 0;
    }}
    QScrollBar:horizontal {{
        background: transparent;
        height: {m.scrollbar_width}px;
        margin: 0 2px;
    }}
    QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
        background: {p.control_border};
        border-radius: {m.scrollbar_width // 2 - 1}px;
        margin: 1px;
    }}
    QScrollBar::handle:vertical {{ min-height: 32px; }}
    QScrollBar::handle:horizontal {{ min-width: 32px; }}
    QScrollBar::handle:hover {{ background: {p.tick}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; border: 0; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

    /* --- lista maszyn --- */
    #sidebar {{
        background: {p.sidebar};
        border-right: 1px solid {p.border};
    }}
    #sectionLabel {{
        font-size: {m.font_size_tiny}px;
        font-weight: 600;
        color: {p.text_muted};
        padding: 4px 8px;
    }}
    QPushButton#machineItem {{
        min-height: {m.item_min_height}px;
        padding: 8px 12px;
        border: 1px solid {p.border};
        border-radius: {m.radius_item}px;
        background: {p.surface};
        text-align: left;
    }}
    QPushButton#machineItem:checked {{
        border: 2px solid {p.accent};
        padding: 7px 11px;
    }}
    #machineName {{
        font-size: {m.font_size}px;
        font-weight: 600;
    }}
    #machineState {{
        font-size: {m.font_size_tiny}px;
    }}
    #badge {{
        border-radius: 6px;
        color: {p.on_accent};
        font-weight: 700;
        font-size: {m.font_size}px;
    }}
    #thumb {{
        border-radius: 6px;
        background: {p.screen_bg};
    }}

    /* --- stany maszyn (lista i nagłówek szczegółów) --- */
    #machineState[state="running"], #vmState[state="running"] {{ color: {p.state_running}; }}
    #machineState[state="paused"], #vmState[state="paused"] {{ color: {p.state_paused}; }}
    #machineState[state="shutoff"], #vmState[state="shutoff"] {{ color: {p.state_off}; }}
    #machineState[state="other"], #vmState[state="other"] {{ color: {p.state_other}; }}
    #vmTitle {{
        font-size: {m.font_size_page_title}px;
        font-weight: 700;
    }}
    #vmState {{
        font-weight: 500;
    }}
    #emptyTitle {{
        font-size: {m.font_size_title}px;
        font-weight: 600;
    }}

    /* --- zakładki --- */
    QTabWidget::pane {{
        border: 0;
        border-top: 1px solid {p.border};
        top: -1px;
    }}
    QTabBar {{ qproperty-drawBase: 0; }}
    QTabBar::tab {{
        min-height: {m.button_min_height}px;
        padding: 0 16px;
        border: 0;
        border-bottom: 3px solid transparent;
        background: transparent;
        color: {p.text_muted};
    }}
    QTabBar::tab:selected {{
        border-bottom: 3px solid {p.accent};
        color: {p.text};
        font-weight: 600;
    }}

    /* --- ekran maszyny --- */
    #screen {{
        background: {p.screen_bg};
        border-radius: {m.radius_button}px;
        color: {p.screen_text};
        font-size: {m.font_size_small}px;
    }}

    /* --- ramki informacyjne i pigułki --- */
    #banner, #infoBox {{
        background: {p.sidebar};
        border: 1px solid {p.border};
        border-radius: {m.radius_item}px;
    }}
    #infoBanner {{
        background: {p.pill_warn_bg};
        color: {p.pill_warn_text};
        border-radius: {m.radius_item}px;
        padding: 10px 16px;
    }}
    #topBanner {{
        background: {p.pill_warn_bg};
        border-bottom: 1px solid {p.border};
    }}
    #topBannerText {{
        color: {p.pill_warn_text};
    }}
    #pill[kind="ok"] {{
        background: {p.pill_ok_bg};
        color: {p.pill_ok_text};
        border-radius: 12px;
        padding: 4px 10px;
        font-size: {m.font_size_small}px;
        font-weight: 600;
    }}
    #pill[kind="warn"] {{
        background: {p.pill_warn_bg};
        color: {p.pill_warn_text};
        border-radius: 12px;
        padding: 4px 10px;
        font-size: {m.font_size_small}px;
        font-weight: 600;
    }}
    /* Neutralny znaczek: "NIE", "Niedostępne" (np. ekran "Co potrafi mój komputer"). */
    #pill[kind="off"] {{
        background: {p.step_todo_bg};
        color: {p.text_muted};
        border-radius: 12px;
        padding: 4px 10px;
        font-size: {m.font_size_small}px;
        font-weight: 600;
    }}

    /* --- listy w kartach (snapshoty, dyski) --- */
    QListWidget {{
        outline: 0;
        border: 1px solid {p.border};
        border-radius: {m.radius_button}px;
        background: {p.surface};
        padding: 4px;
    }}
    QListWidget::item {{
        min-height: 40px;
        padding: 4px 8px;
        border-radius: 6px;
    }}
    QListWidget::item:selected {{
        background: {p.pill_ok_bg};
        color: {p.text};
    }}

    /* --- pola formularzy --- */
    QLineEdit, QComboBox {{
        min-height: 40px;
        padding: 0 10px;
        border: 1px solid {p.control_border};
        border-radius: {m.radius_button}px;
        background: {p.surface};
    }}
    QPlainTextEdit#note {{
        padding: 6px;
        border: 1px solid {p.control_border};
        border-radius: {m.radius_button}px;
        background: {p.surface};
    }}
    QLineEdit:focus, QComboBox:focus, QPlainTextEdit#note:focus {{ border-color: {p.accent}; }}
    QComboBox::drop-down {{ border: 0; width: 28px; }}
    QComboBox::down-arrow {{ image: url("{_file(p.arrow)}"); width: 14px; height: 14px; }}
    QCheckBox {{ spacing: 8px; }}
    QCheckBox::indicator {{
        width: 16px;
        height: 16px;
        border: 1px solid {p.tick};
        border-radius: 4px;
        background: {p.surface};
    }}
    QCheckBox::indicator:hover {{ border-color: {p.accent}; }}
    QCheckBox::indicator:checked {{
        background: {p.accent};
        border-color: {p.accent};
        image: url("{_file("check.svg")}");
    }}
    QCheckBox::indicator:disabled {{ border-color: {p.border}; background: {p.sidebar}; }}
    QCheckBox::indicator:checked:disabled {{ background: {p.control_border}; }}
    QCheckBox:disabled {{ color: {p.text_disabled}; }}
    QProgressBar {{
        border: 1px solid {p.border};
        border-radius: 6px;
        background: {p.sidebar};
        min-height: 12px;
        max-height: 12px;
        text-align: center;
        font-size: {m.font_size_tiny}px;
    }}
    QProgressBar::chunk {{ background: {p.accent}; border-radius: 5px; }}

    /* --- suwaki zasobów --- */
    QSlider {{ min-height: {m.button_min_height}px; }}
    QSlider::groove:horizontal {{
        height: 6px;
        background: {p.border};
        border-radius: 3px;
    }}
    QSlider::sub-page:horizontal {{
        background: {p.accent};
        border-radius: 3px;
    }}
    QSlider::handle:horizontal {{
        width: 20px;
        height: 20px;
        margin: -8px 0;
        border-radius: 10px;
        background: {p.accent};
        border: 2px solid {p.surface};
    }}
    /* Menu, podpowiedzi i rozwinięte listy: bez tego biorą kolory z motywu pulpitu. */
    QMenu {{
        background: {p.surface};
        border: 1px solid {p.border};
        padding: 4px;
    }}
    QMenu::item {{ padding: 6px 24px 6px 10px; border-radius: 6px; }}
    QMenu::item:selected {{ background: {p.accent}; color: {p.on_accent}; }}
    QMenu::item:disabled {{ color: {p.text_disabled}; background: transparent; }}
    QMenu::separator {{ height: 1px; background: {p.border}; margin: 4px 8px; }}
    QToolTip {{
        background: {p.surface};
        color: {p.text};
        border: 1px solid {p.control_border};
        padding: 4px 6px;
    }}
    QComboBox QAbstractItemView {{
        background: {p.surface};
        color: {p.text};
        selection-background-color: {p.accent};
        selection-color: {p.on_accent};
    }}
    QSlider::handle:horizontal:disabled {{ background: {p.control_border}; }}

    /* --- kreator --- */
    #wizardTitle {{
        font-size: {m.font_size_dialog_title}px;
        font-weight: 700;
    }}
    #step {{
        padding: 6px 12px;
        border-radius: 13px;
        font-size: {m.font_size_small}px;
        background: {p.step_todo_bg};
        color: {p.text_muted};
        font-weight: 500;
    }}
    #step[status="done"] {{ background: {p.pill_ok_bg}; color: {p.pill_ok_text}; font-weight: 600; }}
    #step[status="current"] {{ background: {p.accent}; color: {p.on_accent}; font-weight: 600; }}
    #wizardFooter {{ border-top: 1px solid {p.border}; }}
    #sliderTitle, #sliderValue {{
        font-size: {m.font_size_card_title}px;
        font-weight: 600;
    }}
    QPushButton#choice {{
        text-align: left;
        padding: 14px 16px;
        border: 1px solid {p.control_border};
        border-radius: {m.radius_item}px;
        background: {p.surface};
    }}
    QPushButton#choice:checked {{
        border: 2px solid {p.accent};
        padding: 13px 15px;
    }}
    QPushButton#choice:disabled {{ color: {p.text_disabled}; }}
    /* Wyłączony kafelek (np. tryb grafiki niedostępny na tym komputerze): tytuł
       i opis to osobne etykiety, więc szarzejemy je wprost. */
    QPushButton#choice:disabled {{ background: {p.background}; }}
    QLabel#cardHeading:disabled, QLabel#cardNote:disabled {{ color: {p.text_disabled}; }}
    """


def monospace_font() -> QFont:
    """Czcionka o stałej szerokości dla szczegółów technicznych i (później) terminala."""
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    font.setPixelSize(METRICS.font_size_small)
    return font


def _qt_palette(p: Palette) -> QPalette:
    """Kolory dla tego, czego nie obejmuje arkusz stylów: pola, odnośniki, tekst zastępczy."""
    role = QPalette.ColorRole
    result = QPalette()
    for target, color in (
            (role.Window, p.surface), (role.WindowText, p.text), (role.Base, p.surface),
            (role.AlternateBase, p.sidebar), (role.Text, p.text), (role.Button, p.surface),
            (role.ButtonText, p.text), (role.BrightText, p.on_accent), (role.Link, p.accent_text),
            (role.LinkVisited, p.accent_text), (role.Highlight, p.accent),
            (role.HighlightedText, p.on_accent), (role.ToolTipBase, p.surface),
            (role.ToolTipText, p.text), (role.PlaceholderText, p.text_muted)):
        result.setColor(target, QColor(color))
    for target in (role.WindowText, role.Text, role.ButtonText):
        result.setColor(QPalette.ColorGroup.Disabled, target, QColor(p.text_disabled))
    return result


def palette_for(theme: str) -> Palette:
    """Paleta dla ustawienia "light", "dark" albo "" (tak jak w systemie)."""
    if theme in THEMES:
        return DARK if theme == "dark" else LIGHT
    dark = QGuiApplication.styleHints().colorScheme() is Qt.ColorScheme.Dark
    return DARK if dark else LIGHT


def apply(app: QApplication, theme: str = "light") -> None:
    """Ustawia czcionkę, kolory i arkusz stylów całej aplikacji. Działa też w trakcie pracy."""
    global _current
    hints = app.styleHints()
    # Od Qt 6.8 program może poprosić o ciemne ramki okien i okna wyboru plików.
    if hasattr(hints, "setColorScheme"):
        hints.setColorScheme({"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}.get(
            theme, Qt.ColorScheme.Unknown))
    _current = palette_for(theme)
    font = QFont()
    font.setFamilies(FONT_FAMILIES)
    font.setPixelSize(METRICS.font_size)
    app.setFont(font)
    app.setPalette(_qt_palette(_current))
    app.setStyleSheet(stylesheet(_current))
