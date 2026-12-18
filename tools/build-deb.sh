#!/bin/bash
# Buduje paczkę .deb Kvimo dla Debiana 13: ./tools/build-deb.sh [katalog-wyniku]
#
# CO: kopiuje pliki projektu (śledzone w gicie i nowe, bez ignorowanych) do
# katalogu tymczasowego, dokłada opis paczki z packaging/debian jako debian/
# i uruchamia dpkg-buildpackage. Wynik trafia do dist/.
#
# DLACZEGO opiekun i dziennik zmian powstają tutaj: adres e-mail opiekuna
# bierzemy z DEBFULLNAME/DEBEMAIL albo z konfiguracji gita budującego, więc
# nie jest wpisany na stałe w plikach repozytorium.
#
# Wymaga: debhelper, dh-python, pybuild-plugin-pyproject, python3-all,
# python3-setuptools (opcjonalnie lintian do sprawdzenia paczki).
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=${1:-$ROOT/dist}
VERSION=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$ROOT/pyproject.toml")
NAME=${DEBFULLNAME:-$(git -C "$ROOT" config user.name)}
EMAIL=${DEBEMAIL:-$(git -C "$ROOT" config user.email)}
[ -n "$VERSION" ] && [ -n "$NAME" ] && [ -n "$EMAIL" ] || {
    echo "Brak wersji w pyproject.toml albo opiekuna (DEBFULLNAME/DEBEMAIL lub git config)" >&2
    exit 1
}

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
SRC="$WORK/kvimo-$VERSION"
mkdir -p "$SRC"
# Pliki śledzone i nowe (bez ignorowanych); usunięte z dysku pomijamy.
(cd "$ROOT" && git ls-files -z --cached --others --exclude-standard \
    | while IFS= read -r -d '' f; do [ -e "$f" ] && printf '%s\0' "$f"; done \
    | xargs -0 cp --parents -t "$SRC")
cp -r "$SRC/packaging/debian" "$SRC/debian"
sed -i "s/@MAINTAINER@/$NAME <$EMAIL>/" "$SRC/debian/control"
cat > "$SRC/debian/changelog" <<CHANGELOG
kvimo ($VERSION) unstable; urgency=medium

  * Build from git $(git -C "$ROOT" describe --always --dirty).

 -- $NAME <$EMAIL>  $(LC_ALL=C date -R)
CHANGELOG

(cd "$SRC" && dpkg-buildpackage -us -uc -b)
mkdir -p "$OUT"
mv "$WORK"/kvimo_"$VERSION"_all.deb "$OUT"/
echo "Gotowe: $OUT/kvimo_${VERSION}_all.deb"
if command -v lintian >/dev/null; then
    lintian --info "$OUT/kvimo_${VERSION}_all.deb" || true
fi
