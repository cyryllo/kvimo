#!/usr/bin/env python3
"""Tłumaczenia Kvimo: wyciąganie tekstów z kodu do .ts i kompilacja do .qm.

Użycie (z katalogu repozytorium):
    python tools/i18n.py update    # dopisuje nowe teksty do src/kvimo/i18n/kvimo_en.ts
    python tools/i18n.py release   # kompiluje .ts do .qm (lrelease z qt6-l10n-tools)
    python tools/i18n.py check     # kończy się błędem, gdy brakuje tłumaczeń

DLACZEGO własne narzędzie: moduły używają skrótu _tr("tekst"), który woła
QCoreApplication.translate("kontekst", tekst). Narzędzia Qt (pylupdate6,
lupdate) nie wiedzą, jaki kontekst kryje się za _tr, więc teksty z takich
wywołań by zgubiły. Tutaj czytamy kod modułem ast:
- self.tr("…")                       -> kontekst: nazwa klasy, w której stoi wywołanie
                                        (PyQt6 bierze nazwę klasy obiektu; klasy
                                        okien nie mają podklas, więc to się zgadza)
- _tr("…")                           -> kontekst z definicji _tr w tym module
- QCoreApplication.translate("k", "…") i tr("k", "…") -> kontekst podany wprost

Plik .ts to standardowy format Qt: można go też edytować w Qt Linguist.
"""

from __future__ import annotations

import argparse
import ast
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "kvimo"
I18N = SRC / "i18n"
LANGUAGES = ("en",)
LRELEASE_CANDIDATES = ("lrelease", "lrelease-qt6", "/usr/lib/qt6/bin/lrelease")

Key = tuple[str, str]   # (kontekst, tekst źródłowy)


def _module_tr_context(tree: ast.Module) -> str | None:
    """Kontekst z `def _tr(text): return QCoreApplication.translate("kontekst", text)`."""
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "_tr":
            for call in ast.walk(node):
                if (isinstance(call, ast.Call) and call.args
                        and isinstance(call.args[0], ast.Constant)
                        and isinstance(call.args[0].value, str)):
                    return call.args[0].value
    return None


def _literal(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


class _Visitor(ast.NodeVisitor):
    def __init__(self, path: Path, tr_context: str | None,
                 found: dict[Key, list[str]]) -> None:
        self.path = path
        self.tr_context = tr_context
        self.found = found
        self.classes: list[str] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:  # noqa: N802
        self.classes.append(node.name)
        self.generic_visit(node)
        self.classes.pop()

    def _add(self, context: str, text: str, node: ast.AST) -> None:
        where = f"{self.path.relative_to(ROOT)}:{node.lineno}"
        self.found[(context, text)].append(where)

    def visit_Call(self, node: ast.Call) -> None:  # noqa: N802
        func = node.func
        # self.tr("…")
        if (isinstance(func, ast.Attribute) and func.attr == "tr"
                and isinstance(func.value, ast.Name) and func.value.id == "self"
                and node.args and self.classes):
            text = _literal(node.args[0])
            if text is not None:
                self._add(self.classes[-1], text, node)
        # _tr("…")
        elif isinstance(func, ast.Name) and func.id == "_tr" and node.args and self.tr_context:
            text = _literal(node.args[0])
            if text is not None:
                self._add(self.tr_context, text, node)
        # QCoreApplication.translate("k", "…") albo tr = QCoreApplication.translate; tr("k", "…")
        elif ((isinstance(func, ast.Attribute) and func.attr == "translate")
              or (isinstance(func, ast.Name) and func.id == "tr")) and len(node.args) >= 2:
            context, text = _literal(node.args[0]), _literal(node.args[1])
            if context is not None and text is not None:
                self._add(context, text, node)
        self.generic_visit(node)


def extract(src: Path = SRC) -> dict[Key, list[str]]:
    """Wszystkie teksty do tłumaczenia: (kontekst, tekst) -> miejsca w kodzie."""
    found: dict[Key, list[str]] = defaultdict(list)
    for path in sorted(src.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        _Visitor(path, _module_tr_context(tree), found).visit(tree)
    return dict(found)


def read_ts(path: Path) -> dict[Key, str]:
    """Istniejące tłumaczenia z pliku .ts (puste i niedokończone pomijamy)."""
    if not path.exists():
        return {}
    result: dict[Key, str] = {}
    for context in ET.parse(path).getroot().iter("context"):
        name = context.findtext("name") or ""
        for message in context.iter("message"):
            source = message.findtext("source") or ""
            translation = message.find("translation")
            if translation is None or translation.get("type") in ("unfinished", "obsolete"):
                continue
            if translation.text:
                result[(name, source)] = translation.text
    return result


def write_ts(path: Path, language: str, messages: dict[Key, list[str]],
             translations: dict[Key, str]) -> None:
    root = ET.Element("TS", version="2.1", language=language, sourcelanguage="pl")
    by_context: dict[str, list[str]] = defaultdict(list)
    for context, text in messages:
        by_context[context].append(text)
    for context in sorted(by_context):
        ctx = ET.SubElement(root, "context")
        ET.SubElement(ctx, "name").text = context
        for text in sorted(set(by_context[context])):
            message = ET.SubElement(ctx, "message")
            for where in messages[(context, text)]:
                file, line = where.rsplit(":", 1)
                # Ścieżka względem pliku .ts, jak w narzędziach Qt.
                rel = Path("../../..") / file
                ET.SubElement(message, "location", filename=rel.as_posix(), line=line)
            ET.SubElement(message, "source").text = text
            tr = ET.SubElement(message, "translation")
            if (context, text) in translations:
                tr.text = translations[(context, text)]
            else:
                tr.set("type", "unfinished")
    ET.indent(root)
    body = ET.tostring(root, encoding="unicode")
    path.write_text('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE TS>\n' + body + "\n",
                    encoding="utf-8")


def missing(language: str) -> list[Key]:
    """Teksty z kodu bez tłumaczenia w pliku .ts danego języka."""
    have = read_ts(I18N / f"kvimo_{language}.ts")
    return sorted(key for key in extract() if key not in have)


def find_lrelease() -> str | None:
    for candidate in LRELEASE_CANDIDATES:
        path = shutil.which(candidate) or (candidate if Path(candidate).is_file() else None)
        if path:
            return path
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tłumaczenia Kvimo")
    parser.add_argument("command", choices=("update", "release", "check"))
    args = parser.parse_args(argv)

    if args.command == "update":
        messages = extract()
        for language in LANGUAGES:
            path = I18N / f"kvimo_{language}.ts"
            old = read_ts(path)
            write_ts(path, language, messages, old)
            todo = [k for k in messages if k not in old]
            print(f"{path.relative_to(ROOT)}: {len(messages)} tekstów, do przetłumaczenia {len(todo)}")
        return 0

    if args.command == "check":
        bad = False
        for language in LANGUAGES:
            for context, text in missing(language):
                print(f"[{language}] brak tłumaczenia: {context}: {text!r}")
                bad = True
        return 1 if bad else 0

    lrelease = find_lrelease()
    if lrelease is None:
        print("Brak lrelease. Zainstaluj: sudo apt install qt6-l10n-tools", file=sys.stderr)
        return 1
    for language in LANGUAGES:
        ts = I18N / f"kvimo_{language}.ts"
        subprocess.run([lrelease, str(ts), "-qm", str(ts.with_suffix(".qm"))], check=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
