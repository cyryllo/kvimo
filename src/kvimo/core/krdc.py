"""Program z Windows w oknie KRDC. Uruchamiane obok: krdc.py <adres> <konto> [katalog], hasło na wejściu.

CO: podaje KRDC hasło przez portfel KDE, otwiera okno, a gdy program w Windows się zakończy,
zamyka je i usuwa hasło z portfela.

DLACZEGO portfel: KRDC przyjmuje hasło tylko z portfela albo w adresie, a adres widać na liście
procesów. Hasło dopisane przez użytkownika w samym KRDC zostaje.

DLACZEGO bwrap: katalog wymiany KRDC bierze ze swoich ustawień. Bwrap podkłada mu ich kopię, więc
ustawienia użytkownika się nie zmieniają.

DLACZEGO osobny proces: trwa tak długo jak okno i ma własne połączenie z portfelem.
"""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PORT = 3389
FAILED = 200                 # kod zakończenia: nie udało się w ogóle otworzyć KRDC
SHORT_S = 20                 # krótsze połączenie to raczej błąd, który KRDC właśnie pokazuje
GONE_S = 3
WALLET_TIMEOUT_MS = 120_000  # portfel może poprosić o odblokowanie
APP_ID = "kvimo"


def config(text: str, url: str, share: str) -> str:
    """Ustawienia KRDC z katalogiem wymiany dla jednego adresu; reszta bez zmian."""
    header = f"[hostpreferences][{url}]"
    ours = [f"shareMedia={share}", "showConfigAgain=false"]
    lines = text.splitlines()
    if header not in lines:
        # 3: rozdzielczość jak okno (RdpHostPreferences::Resolution::MatchWindow).
        return "\n".join([*lines, "", header, *ours, "resolution=3"]) + "\n"
    start = lines.index(header) + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("[")), len(lines))
    kept = [x for x in lines[start:end] if x.split("=")[0] not in ("shareMedia", "showConfigAgain")]
    return "\n".join([*lines[:start], *ours, *kept, *lines[end:]]) + "\n"


def connected(address: str, table: str) -> bool:
    """Czy w /proc/net/tcp jest otwarte połączenie RDP z adresem IPv4."""
    wanted = socket.inet_aton(address)[::-1].hex().upper() + f":{PORT:04X}"
    rows = (r.split() for r in table.splitlines()[1:])
    return any(r[2] == wanted and r[3] == "01" for r in rows)     # 01: ESTABLISHED


class Wallet:
    """Folder KRDC w portfelu KDE, przez D-Bus."""

    def __init__(self) -> None:
        from PyQt6.QtCore import QCoreApplication, QMetaType
        from PyQt6.QtDBus import QDBusArgument, QDBusConnection
        self._app = QCoreApplication.instance() or QCoreApplication([])
        self._bus = QDBusConnection.sessionBus()
        name = self._call("networkWallet")
        self._handle = self._call("open", name, QDBusArgument(0, QMetaType.Type.LongLong.value), APP_ID)
        if self._handle < 0:
            raise OSError("portfel KDE nie został odblokowany")
        if not self._call("hasFolder", self._handle, "KRDC", APP_ID):
            self._call("createFolder", self._handle, "KRDC", APP_ID)

    def _call(self, method: str, *args: object):  # noqa: ANN202 (typ zależy od metody)
        from PyQt6.QtDBus import QDBus, QDBusMessage
        message = QDBusMessage.createMethodCall("org.kde.kwalletd6", "/modules/kwalletd6",
                                                "org.kde.KWallet", method)
        message.setArguments(list(args))
        reply = self._bus.call(message, QDBus.CallMode.Block, WALLET_TIMEOUT_MS)
        if reply.type() != QDBusMessage.MessageType.ReplyMessage:
            raise OSError(f"portfel KDE: {reply.errorMessage()}")
        return reply.arguments()[0] if reply.arguments() else None

    def put(self, key: str, password: str) -> bool:
        """True: wpisu wcześniej nie było, więc po zamknięciu okna trzeba go usunąć."""
        new = not self._call("hasEntry", self._handle, "KRDC", key, APP_ID)
        if self._call("writePassword", self._handle, "KRDC", key, password, APP_ID) != 0:
            raise OSError("portfel KDE nie przyjął hasła")
        return new

    def remove(self, key: str) -> None:
        self._call("removeEntry", self._handle, "KRDC", key, APP_ID)


def _watch(proc: subprocess.Popen, address: str) -> None:
    """Czeka na zamknięcie okna albo zamyka je, gdy Windows zakończy połączenie."""
    since = last = 0.0
    while proc.poll() is None:
        time.sleep(1)
        now = time.monotonic()
        if connected(address, Path("/proc/net/tcp").read_text()):
            since, last = since or now, now
        elif since and now - last > GONE_S:
            if last - since > SHORT_S:
                proc.terminate()
                break
            since = 0.0
    proc.wait()


def main(address: str, account: str, folder: str, password: str) -> int:
    url = f"rdp://{account}@{address}"
    wallet = Wallet()
    added = wallet.put(url, password)
    settings = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "krdcrc"
    try:
        with tempfile.TemporaryDirectory(dir=os.environ.get("XDG_RUNTIME_DIR")) as tmp:
            share = ""
            if folder:
                # KRDC nazywa dysk tak jak katalog, a w Windows ma to być „Linux”.
                share = f"{tmp}/Linux"
                os.symlink(folder, share)
            settings.touch()      # bwrap podkłada kopię tylko na istniejący plik
            copy = Path(tmp) / "krdcrc"
            copy.write_text(config(settings.read_text("utf-8"), url, share), "utf-8")
            # --die-with-parent: bez tego KRDC zostaje, gdy kończymy bwrap.
            proc = subprocess.Popen(["bwrap", "--die-with-parent", "--dev-bind", "/", "/",
                                     "--bind", str(copy), str(settings), "krdc", url],
                                    stdin=subprocess.DEVNULL)
            _watch(proc, address)
    finally:
        if added:
            wallet.remove(url)
    return 0


def supports(account: str) -> bool:
    """KRDC szuka hasła po adresie z kontem; przy innych znakach zapisuje je po swojemu."""
    return re.fullmatch(r"[A-Za-z0-9_.-]+", account) is not None


if __name__ == "__main__":
    import signal
    # Anulowanie w Kvimo: najpierw posprzątaj portfel, potem koniec.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "", sys.stdin.read()))
    except OSError as exc:
        print(exc)
        sys.exit(FAILED)
