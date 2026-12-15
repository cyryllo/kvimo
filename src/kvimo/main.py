"""Start programu: argumenty, log, tłumaczenia, motyw i okno główne."""

from __future__ import annotations

import argparse
import logging
import sys
from importlib import resources

from PyQt6.QtCore import QLocale, QTranslator
from PyQt6.QtWidgets import QApplication

from kvimo import __version__
from kvimo.core.connection import DEFAULT_URI


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="kvimo", description="Menedżer maszyn wirtualnych")
    parser.add_argument(
        "--uri", default=DEFAULT_URI,
        help="adres libvirt, np. test:///default do próby bez prawdziwych maszyn "
             f"(domyślnie {DEFAULT_URI})",
    )
    parser.add_argument("--debug", action="store_true", help="szczegółowy log na stderr")
    parser.add_argument("--version", action="version", version=f"Kvimo {__version__}")
    return parser.parse_args(argv)


def _install_translator(app: QApplication) -> None:
    """Ładuje tłumaczenie kvimo_<język>.qm z pakietu i18n, jeśli istnieje.

    DLACZEGO tak: teksty w kodzie są po polsku i idą przez tr(), więc polski
    działa bez plików .qm. Angielski dojdzie jako kvimo_en.qm.
    """
    translator = QTranslator(app)
    i18n_dir = str(resources.files("kvimo.i18n"))
    if translator.load(QLocale(), "kvimo", "_", i18n_dir):
        app.installTranslator(translator)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    # Import okna dopiero tutaj, żeby --help i --version działały bez Qt w pamięci.
    from kvimo.ui import theme
    from kvimo.ui.main_window import MainWindow

    app = QApplication(sys.argv[:1])
    app.setApplicationName("kvimo")  # małe litery: z tego Qt składa ścieżki katalogów
    app.setApplicationDisplayName("Kvimo")
    app.setApplicationVersion(__version__)
    app.setDesktopFileName("kvimo")
    _install_translator(app)
    theme.apply(app)

    window = MainWindow(uri=args.uri)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
