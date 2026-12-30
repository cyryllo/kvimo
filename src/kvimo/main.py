"""Start programu: argumenty, log, tłumaczenia, motyw i okno główne."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from importlib import resources

from PyQt6.QtCore import QLocale, QTranslator
from PyQt6.QtWidgets import QApplication

from kvimo import __version__
from kvimo.core.connection import DEFAULT_URI

APP_ID = "io.github.cyryllo.Kvimo"


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="kvimo", description="Menedżer maszyn wirtualnych")
    parser.add_argument(
        "--uri", default=DEFAULT_URI,
        help="adres libvirt, np. test:///default do próby bez prawdziwych maszyn "
             f"(domyślnie {DEFAULT_URI})",
    )
    parser.add_argument("--debug", action="store_true", help="szczegółowy log na stderr")
    # Używane przez skróty w menu i przyciski w oknie, stąd bez opisu w --help.
    parser.add_argument("--open-app", metavar="ID", help=argparse.SUPPRESS)
    parser.add_argument("--open-desktop", metavar="UUID", help=argparse.SUPPRESS)
    parser.add_argument("--version", action="version", version=f"Kvimo {__version__}")
    return parser.parse_args(argv)


def _install_translator(app: QApplication, language: str = "") -> None:
    """Ładuje tłumaczenie kvimo_<język>.qm z pakietu i18n, jeśli istnieje.

    language: "pl", "en" albo pusty napis (jak w systemie, wg LANG/LANGUAGE).
    DLACZEGO tak: teksty w kodzie są po polsku i idą przez tr(), więc polski
    działa bez plików .qm, a pozostałe języki to pliki kvimo_<język>.qm.
    """
    locale = QLocale(language) if language else QLocale()
    if language:
        # Ten sam język także dla dat i liczb w okienkach Qt.
        QLocale.setDefault(locale)
    if locale.language() == QLocale.Language.Polish:
        return
    translator = QTranslator(app)
    i18n_dir = str(resources.files("kvimo.i18n"))
    if translator.load(locale, "kvimo", "_", i18n_dir):
        app.installTranslator(translator)


def prepare_qt_environment() -> None:
    """Ustawienia środowiska, które Qt czyta przy tworzeniu QApplication.

    DLACZEGO QT_NO_GLIB: pętla zdarzeń libvirt (virEventRunDefaultImpl) kręci
    domyślną pętlę GLib w swoim wątku. Qt na Linuksie domyślnie używa TEJ SAMEJ
    pętli w wątku okna. Dwa wątki walczą wtedy o jedną pętlę: zdarzenia
    libvirt nie przychodzą albo zdarzenia okna trafiają do wątku libvirt.
    Z QT_NO_GLIB Qt używa własnej pętli i pętla GLib należy tylko do libvirt.
    Ustawiamy na sztywno, nie setdefault: inna wartość psuje zdarzenia maszyn.
    """
    os.environ["QT_NO_GLIB"] = "1"


def _open_from_windows(app: QApplication, args: argparse.Namespace) -> int:
    """Program albo pulpit z Windows w osobnym oknie, bez okna głównego Kvimo."""
    from kvimo.core import shortcuts
    from kvimo.ui.app_launcher import AppLauncher, show_missing

    app.setQuitOnLastWindowClosed(False)
    saved = (shortcuts.load(args.open_app) if args.open_app
             else shortcuts.desktop_session(args.open_desktop))
    if saved is None:
        show_missing()
        return 1
    launcher = AppLauncher(saved, args.uri)
    launcher.start()
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    # Import okna dopiero tutaj, żeby --help i --version działały bez Qt w pamięci.
    from kvimo.core import settings
    from kvimo.ui import theme
    from kvimo.ui.main_window import MainWindow

    prepare_qt_environment()
    app = QApplication(sys.argv[:1])
    app.setApplicationName("kvimo")  # małe litery: z tego Qt składa ścieżki katalogów
    app.setApplicationDisplayName("Kvimo")
    app.setApplicationVersion(__version__)
    # Identyfikator jak nazwa pliku .desktop (packaging/linux): po nim pulpit (Wayland)
    # znajduje ikonę i nazwę programu. Ten sam przyda się w paczce Flatpak.
    app.setDesktopFileName(APP_ID)
    saved = settings.load()
    _install_translator(app, saved.language)
    theme.apply(app, saved.theme)

    if args.open_app or args.open_desktop:
        return _open_from_windows(app, args)

    # Okno może być schowane do zasobnika; program kończy MainWindow (quit_app/closeEvent).
    app.setQuitOnLastWindowClosed(False)
    window = MainWindow(uri=args.uri)
    window.setProperty("main_window", True)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
