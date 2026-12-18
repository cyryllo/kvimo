#!/bin/bash
# Builds the project website (GitHub Pages) into build/site/.
# CO: kopiuje site/, dokłada zrzuty ekranu z docs/screenshots i ikonę programu,
#     a w miejsce @VERSION@ wstawia wersję z pyproject.toml.
# DLACZEGO zrzuty nie leżą w site/: README i strona pokazują te same obrazki,
#     więc trzymamy jedną kopię w docs/screenshots.
set -euo pipefail
cd "$(dirname "$0")/.."

out=build/site
version=$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -n1)
[ -n "$version" ] || { echo "Nie znaleziono wersji w pyproject.toml" >&2; exit 1; }

rm -rf "$out"
mkdir -p "$out/img"
cp -r site/. "$out/"
cp -r docs/screenshots/. "$out/img/"
cp src/kvimo/resources/kvimo.svg "$out/img/kvimo.svg"
find "$out" -name '*.html' -exec sed -i "s/@VERSION@/$version/g" {} +
echo "Strona gotowa: $out (wersja $version)"
