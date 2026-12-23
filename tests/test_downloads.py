"""Pobieranie obrazów systemów: spisy wydań, suma kontrolna i okno wyboru. Bez internetu."""

from __future__ import annotations

import hashlib
import io
import json
from collections.abc import Iterator

import pytest
from PyQt6.QtWidgets import QApplication

from kvimo.core import downloads, storage
from kvimo.core.connection import LibvirtConnection
from kvimo.core.downloads import SystemImage

A, B = "a" * 64, "b" * 64
PAGES = {
    downloads.DEBIAN + "SHA256SUMS":
        f"{B}  debian-edu-13.8.0-amd64-netinst.iso\n{A}  debian-13.8.0-amd64-netinst.iso\n",
    downloads.UBUNTU_LTS: "Dist: noble\nVersion: 24.04.5 LTS\n\nDist: resolute\nVersion: 26.04.1 LTS\n",
    downloads.UBUNTU + "26.04.1/SHA256SUMS":
        f"{B} *ubuntu-26.04-desktop-amd64.iso\n{A} *ubuntu-26.04.1-desktop-amd64.iso\n",
    downloads.FEDORA: json.dumps([
        {"version": v, "arch": "x86_64", "variant": k, "sha256": A.upper(), "size": "10",
         "link": f"https://example.org/Fedora-{k}-{v}.iso"}
        for v in ("46 Beta", "45", "44") for k in ("KDE", "Workstation", "Server")]),
    downloads.MINT: '<a href="22.3/">22.3/</a><a href="27/">27/</a><a href="9/">9/</a>',
    downloads.MINT + "27/sha256sum.txt": f"{A} *linuxmint-27-cinnamon-64bit.iso\n",
}


class Response(io.BytesIO):
    def __init__(self, data: bytes, length: int | None = None) -> None:
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data) if length is None else length)}


@pytest.fixture
def pages(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    known = dict(PAGES)

    def fake_open(url: str, method: str = "GET") -> Response:
        if method == "HEAD":
            return Response(b"", 1000)
        if url not in known:
            raise downloads.DownloadProblem(url)
        return Response(known[url].encode())

    monkeypatch.setattr(downloads, "_open", fake_open)
    return known


def test_newest_stable_releases(pages: dict[str, str]) -> None:
    images = {i.label: i for i in downloads.available()}
    assert list(images) == ["Debian 13.8", "Ubuntu 26.04.1 LTS", "Fedora 45 Workstation",
                            "Fedora 45 KDE", "Linux Mint 27 Cinnamon"]
    assert {i.sha256 for i in images.values()} == {A}
    assert images["Debian 13.8"].size == 1000


def test_one_dead_page_does_not_hide_the_rest(pages: dict[str, str]) -> None:
    del pages[downloads.FEDORA]
    pages[downloads.MINT] = "przebudowa strony"
    assert [i.key for i in downloads.available()] == ["debian", "ubuntu"]


def test_no_network_is_an_error(pages: dict[str, str]) -> None:
    pages.clear()
    with pytest.raises(downloads.DownloadProblem):
        downloads.available()


def test_plain_http_is_refused() -> None:
    with pytest.raises(downloads.DownloadProblem):
        downloads._open("http://example.org/x.iso")


@pytest.fixture
def conn() -> Iterator[LibvirtConnection]:
    with LibvirtConnection.open("test:///default") as c:
        yield c


class Volume:
    deleted = False

    def path(self) -> str:
        return "/pool/x.iso"

    def delete(self, _flags: int) -> None:
        self.deleted = True


@pytest.mark.parametrize("good", [True, False])
def test_checksum_decides(pages: dict[str, str], conn: LibvirtConnection,
                          monkeypatch: pytest.MonkeyPatch, good: bool) -> None:
    # Sterownik testowy nie przyjmuje strumieni, więc zapis w magazynie jest udawany.
    vol = Volume()

    def fake_upload(_conn, _pool, reader, _size, _name, progress, _cancelled):  # noqa: ANN001, ANN202
        while data := reader.read(4):
            progress(len(data), 0)
        return vol

    monkeypatch.setattr(storage, "upload_from", fake_upload)
    pages["https://example.org/x.iso"] = "zawartość"
    digest = hashlib.sha256("zawartość".encode()).hexdigest() if good else A
    image = SystemImage("debian", "Debian", "https://example.org/x.iso", digest)
    if good:
        assert downloads.download(conn, image, lambda d, t: None,
                                  pool_name="default-pool") == "/pool/x.iso"
    else:
        with pytest.raises(downloads.ChecksumMismatch):
            downloads.download(conn, image, lambda d, t: None, pool_name="default-pool")
    assert vol.deleted is not good


def test_dialog_lists_and_returns_choice(app: QApplication) -> None:
    from PyQt6.QtWidgets import QWidget

    from kvimo.ui.download_dialog import DownloadDialog

    class Window(QWidget):
        def run_task(self, _fn, done, error) -> None:  # noqa: ANN001
            self.done, self.error = done, error

    window = Window()
    dialog = DownloadDialog(window, window)
    assert not dialog.b_get.isEnabled()
    window.error(OSError("brak sieci"))
    assert dialog.b_retry.isVisibleTo(dialog)
    dialog.load()
    window.done([SystemImage("debian", "Debian 13.8", "https://x/d.iso", A, 800_000_000),
                 SystemImage("fedora", "Fedora 45", "https://x/f.iso", A)])
    dialog.list.setCurrentRow(1)
    assert dialog.image().key == "fedora" and dialog.b_get.isEnabled()
