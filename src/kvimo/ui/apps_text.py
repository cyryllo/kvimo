"""Zrozumiałe zdania dla błędów przy programach z Windows (strona "Programy" i skróty)."""

from __future__ import annotations

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QWidget

from kvimo.core.agent import AgentUnavailable, ScriptFailed
from kvimo.core.openapp import NoLogin, NoRdp, WindowsSilent
from kvimo.core.rdp import ClientMissing, SessionProblem
from kvimo.core.wallet import WalletUnavailable
from kvimo.core.winapps import AccountMissing, AccountTaken, DesktopBusy, OtherAppOpen
from kvimo.ui.dialogs import ErrorDialog, show_error


def _tr(text: str) -> str:
    return QCoreApplication.translate("apps", text)


def describe(exc: Exception) -> tuple[str, str] | None:
    """(co się stało, co zrobić) albo None, gdy to zwykły błąd libvirt."""
    name = str(exc.args[0]) if exc.args else ""
    if isinstance(exc, ClientMissing):
        return (_tr("Brakuje programu FreeRDP"),
                _tr("Zainstaluj go poleceniem:\nsudo apt install freerdp3-x11"))
    if isinstance(exc, WalletUnavailable):
        return (_tr("Portfel haseł nie działa"),
                _tr("Kvimo trzyma hasło do Windows w portfelu systemu (KWallet albo GNOME Keyring). "
                    "Odblokuj portfel i sprawdź, czy jest zainstalowany pakiet:\n"
                    "sudo apt install libsecret-tools"))
    if isinstance(exc, (AgentUnavailable, WindowsSilent)):
        return (_tr("Windows nie odpowiada"),
                _tr("Poczekaj, aż system się uruchomi. Jeśli to nie pomaga, zainstaluj w Windows "
                    "agenta QEMU z płyty virtio-win (plik virtio-win-guest-tools.exe)."))
    if isinstance(exc, NoRdp):
        return (_tr("Pulpit zdalny Windows nie odpowiada"),
                _tr("Sprawdź, czy maszyna ma sieć typu „Jak przez router (NAT)”. Potem otwórz zakładkę "
                    "„Programy” i przygotuj Windows ponownie."))
    if isinstance(exc, NoLogin):
        return (_tr("Brakuje konta do Windows"),
                _tr("Otwórz Kvimo, wybierz maszynę i na zakładce „Programy” przygotuj Windows."))
    if isinstance(exc, AccountMissing):
        return (_tr("W Windows nie ma konta „{name}”").format(name=name),
                _tr("Wpisz nazwę konta lokalnego dokładnie tak, jak w Windows. Pokazuje ją polecenie "
                    "whoami, po ukośniku. Konta Microsoft (e-mail) nie są jeszcze obsługiwane."))
    if isinstance(exc, AccountTaken):
        return (_tr("W Windows jest już konto „{name}”").format(name=name),
                _tr("Nie założyło go Kvimo, więc jego hasło zostaje bez zmian. "
                    "Użyj przycisku „Mam już konto w Windows…”."))
    if isinstance(exc, DesktopBusy):
        return (_tr("W Windows jest zalogowane konto „{name}”").format(name=name),
                _tr("Windows wpuszcza jedną osobę naraz. Zapisz tam pracę, wyloguj się i spróbuj "
                    "ponownie."))
    if isinstance(exc, OtherAppOpen):
        return (_tr("W Windows działa już inny program"),
                _tr("Naraz może być otwarty jeden program. Zamknij tamten i spróbuj ponownie."))
    if isinstance(exc, ScriptFailed):
        return (_tr("Windows nie wykonał polecenia"),
                _tr("Szczegóły techniczne są pod przyciskiem poniżej."))
    return None


def describe_end(problem: SessionProblem) -> tuple[str, str]:
    """Dlaczego FreeRDP się zakończył."""
    if problem is SessionProblem.LOGIN:
        return (_tr("Windows nie przyjął konta albo hasła"),
                _tr("Otwórz zakładkę „Programy” w Kvimo i podaj konto ponownie."))
    if problem is SessionProblem.CERTIFICATE:
        return (_tr("Pod adresem maszyny odpowiada inny komputer"),
                _tr("Kvimo przerwało połączenie i nie wysłało hasła. Uruchom maszynę ponownie "
                    "i spróbuj jeszcze raz."))
    if problem is SessionProblem.CONNECTION:
        return (_tr("Nie udało się połączyć z Windows"),
                _tr("Sprawdź, czy maszyna działa i ma sieć, i spróbuj ponownie."))
    return (_tr("Połączenie z Windows zostało przerwane"),
            _tr("Szczegóły techniczne są pod przyciskiem poniżej."))


def show_app_error(parent: QWidget | None, exc: Exception, action: str) -> None:
    text = describe(exc)
    if text is None:
        show_error(parent, exc, action)
        return
    # Zwykła podpowiedź wystarcza; surową treść pokazujemy tylko, gdy coś wnosi.
    details = str(exc) if isinstance(exc, (ScriptFailed, WalletUnavailable, AgentUnavailable)) else ""
    ErrorDialog(parent, f"{action}. {text[0]}", text[1], details).exec()
