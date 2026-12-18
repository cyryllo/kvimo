"""Numer wersji jest w kilku plikach; ten test pilnuje, żeby się nie rozjechały."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import kvimo

ROOT = Path(__file__).resolve().parent.parent


def test_version_is_the_same_everywhere() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert kvimo.__version__ == version
    metainfo = (ROOT / "packaging/linux/io.github.cyryllo.Kvimo.metainfo.xml").read_text()
    # Najnowsze wydanie jest pierwsze na liście <releases>.
    assert re.search(r'<release version="([^"]+)"', metainfo).group(1) == version
    man = (ROOT / "packaging/linux/kvimo.1").read_text().splitlines()[0]
    assert f'"kvimo {version}"' in man
