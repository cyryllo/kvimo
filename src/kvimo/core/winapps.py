"""Programy z Windows otwierane w Linuksie: lista, przygotowanie Windows i wybór programu.

CO:
- list_apps: programy z menu Start razem z ikonami.
- prepare / undo: włącza Pulpit zdalny i ustawia konto, na którym otwierają się programy.
- choose: mówi Windows, który program otworzyć przy najbliższym logowaniu.

JAK program otwiera się zamiast pulpitu: konto ma własny skrypt startowy (wartość Shell
w swoich ustawieniach Winlogon). Gdy Kvimo przed chwilą zapisało plik program.txt, skrypt
uruchamia ten program i wylogowuje po jego zamknięciu. W każdym innym przypadku uruchamia
zwykły pulpit, więc własne konto użytkownika działa dalej jak dawniej.

DLACZEGO nie RemoteApp: osobne okna RemoteApp mają błąd w FreeRDP, okienka same
odjeżdżają na bok (docs/do-przetestowania.md, 30.12.2026).
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import secrets
import string
from dataclasses import dataclass

from kvimo.core import agent
from kvimo.core.connection import LibvirtConnection

log = logging.getLogger(__name__)

ACCOUNT = "kvimo"            # konto zakładane przez Kvimo
FRESH_S = 120                # tyle sekund prośba o program jest ważna
_DIR = r"C:\ProgramData\Kvimo"

START_SCRIPT = rf"""' Kvimo: otwiera program wybrany w Linuksie, a bez prosby od Kvimo zwykly pulpit.
Set s = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
p = "{_DIR}\program.txt"
cmd = ""
On Error Resume Next
If fso.FileExists(p) Then
  If Abs(DateDiff("s", fso.GetFile(p).DateLastModified, Now)) < {FRESH_S} Then
    Set f = fso.OpenTextFile(p, 1, False, -1)
    cmd = f.ReadLine
    f.Close
  End If
  fso.DeleteFile p, True
End If
If cmd = "" Then
  s.Run "explorer.exe", 1, False
Else
  s.Run cmd, 3, True
  s.Run "logoff.exe", 0, False
End If
"""


@dataclass(frozen=True)
class WindowsApp:
    """Program z menu Start."""

    name: str
    path: str
    args: str = ""
    folder: str = ""        # podfolder menu Start, np. "Accessories"
    icon: bytes = b""       # PNG albo puste

    @property
    def command(self) -> str:
        return f'"{self.path}" {self.args}'.rstrip()


@dataclass(frozen=True)
class WindowsState:
    """Co Windows ma już ustawione."""

    edition: str            # np. "Professional"; Home ("Core…") nie przyjmuje RDP
    rdp_enabled: bool
    account: str            # konto przygotowane przez Kvimo; puste: nie przygotowano
    own_account: bool       # True: konto użytkownika, False: założone przez Kvimo

    @property
    def supports_rdp(self) -> bool:
        return not self.edition.lower().startswith("core")


class AccountMissing(Exception):
    """W Windows nie ma konta o podanej nazwie."""


class AccountTaken(Exception):
    """W Windows jest już konto o tej nazwie i nie założyło go Kvimo."""


class DesktopBusy(Exception):
    """Ktoś jest zalogowany w Windows. W args[0] jest nazwa konta."""


class OtherAppOpen(Exception):
    """W Windows działa już inny program otwarty przez Kvimo."""


# --- skrypty PowerShell ---------------------------------------------------------------

# Wspólne funkcje: gałąź rejestru konta. Zalogowane konto ma ją już w HKEY_USERS,
# niezalogowanemu trzeba ją wczytać z pliku NTUSER.DAT.
_HIVE = r"""
function With-Hive($sid,$action){
  $loaded=Test-Path "Registry::HKEY_USERS\$sid"
  if(-not $loaded){
    $prof=(Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\$sid").ProfileImagePath
    & reg.exe load "HKU\$sid" "$prof\NTUSER.DAT" | Out-Null
    if($LASTEXITCODE){throw "reg load: $LASTEXITCODE"}
  }
  try{ & $action "Registry::HKEY_USERS\$sid\Software\Microsoft\Windows NT\CurrentVersion\Winlogon" }
  finally{ if(-not $loaded){ [GC]::Collect();[GC]::WaitForPendingFinalizers(); & reg.exe unload "HKU\$sid" | Out-Null } }
}
$dir="$env:ProgramData\Kvimo"; $state="$dir\kvimo.json"
$ts='HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server'
$fw='@FirewallAPI.dll,-28752'
"""

_STATE = _HIVE + r"""
$s=$null; if(Test-Path $state){$s=Get-Content $state -Raw|ConvertFrom-Json}
[pscustomobject]@{
  edition=(Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').EditionID
  rdp=((Get-ItemProperty $ts).fDenyTSConnections -eq 0)
  account=$(if($s){$s.account}else{''}); own=$(if($s){[bool]$s.own}else{$false})
}|ConvertTo-Json -Compress
"""

_LIST = r"""
Add-Type -AssemblyName System.Drawing
Add-Type -Namespace Kvimo -Name Icons -MemberDefinition '[DllImport("user32.dll",CharSet=CharSet.Unicode)] public static extern uint PrivateExtractIcons(string f,int i,int cx,int cy,IntPtr[] h,uint[] id,uint n,uint fl);'
$sh=New-Object -ComObject WScript.Shell
$roots=@("$env:ProgramData\Microsoft\Windows\Start Menu\Programs")
if($in.account){
  $sid=(Get-LocalUser -Name $in.account -EA SilentlyContinue).SID.Value
  if($sid){
    $prof=(Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\$sid" -EA SilentlyContinue).ProfileImagePath
    if($prof){$roots+="$prof\AppData\Roaming\Microsoft\Windows\Start Menu\Programs"}
  }
}
$out=foreach($root in $roots){ foreach($l in Get-ChildItem -LiteralPath $root -Recurse -Filter *.lnk -EA SilentlyContinue){
  try{
    $s=$sh.CreateShortcut($l.FullName)
    if($s.TargetPath -notlike '*.exe' -or -not (Test-Path -LiteralPath $s.TargetPath)){continue}
    $f,$i=$s.IconLocation -split ',(?=-?\d+$)'
    if(-not $f){$f=$s.TargetPath}
    $f=[Environment]::ExpandEnvironmentVariables($f); $png=''
    $h=New-Object IntPtr[] 1; $d=New-Object uint32[] 1
    if([Kvimo.Icons]::PrivateExtractIcons($f,[int]$i,64,64,$h,$d,1,0) -gt 0 -and $h[0] -ne [IntPtr]::Zero){
      $m=New-Object IO.MemoryStream
      [Drawing.Icon]::FromHandle($h[0]).ToBitmap().Save($m,[Drawing.Imaging.ImageFormat]::Png)
      $png=[Convert]::ToBase64String($m.ToArray())
    }
    [pscustomobject]@{name=$l.BaseName;folder=$l.DirectoryName.Substring($root.Length).Trim('\');path=$s.TargetPath;args=$s.Arguments;icon=$png}
  }catch{}
}}
ConvertTo-Json @($out) -Compress
"""

_PREPARE = _HIVE + r"""
$u=Get-LocalUser -Name $in.account -EA SilentlyContinue
if($in.own -and -not $u){'NO_ACCOUNT';exit 0}
$old=$null; if(Test-Path $state){$old=Get-Content $state -Raw|ConvertFrom-Json}
$created=$false
if(-not $in.own){
  # Opis "Kvimo" to znak, ze konto zalozylo Kvimo. Cudzemu kontu nie wolno zmienic hasla.
  if($u -and $u.Description -ne 'Kvimo'){'TAKEN';exit 0}
  $pw=ConvertTo-SecureString $in.password -AsPlainText -Force
  $created=$true
  if($u){Set-LocalUser -SID $u.SID -Password $pw; Enable-LocalUser -SID $u.SID}
  else{$u=New-LocalUser -Name $in.account -Password $pw -PasswordNeverExpires -Description 'Kvimo'}
}
$sid=$u.SID.Value
# Folder tylko do odczytu dla zwyklych kont: inaczej jedno konto mogloby podsunac program innemu.
New-Item -ItemType Directory -Force $dir|Out-Null
& icacls.exe $dir /inheritance:r /grant '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null
[IO.File]::WriteAllText("$dir\start.vbs",$in.script,[Text.Encoding]::Unicode)
# Nowe konto nie ma jeszcze profilu, a wiec i ustawien, w ktorych zapisujemy skrypt startowy.
if(-not (Test-Path "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\$sid")){
  Add-Type -Namespace Kvimo -Name Profile -MemberDefinition '[DllImport("userenv.dll",CharSet=CharSet.Unicode)] public static extern int CreateProfile(string sid,string name,System.Text.StringBuilder path,uint size);'
  $r=[Kvimo.Profile]::CreateProfile($sid,$in.account,(New-Object Text.StringBuilder 260),260)
  if($r){throw "CreateProfile: $r"}
}
$member=@(Get-LocalGroupMember -SID S-1-5-32-555 -EA SilentlyContinue|%{$_.SID.Value}) -contains $sid
$script:shell=''
With-Hive $sid {param($k)
  if(-not (Test-Path $k)){New-Item -Path $k -Force|Out-Null}
  $script:shell=[string](Get-ItemProperty $k).Shell
  Set-ItemProperty $k Shell "wscript.exe //B $dir\start.vbs"
}
if($script:shell -like '*Kvimo*'){$script:shell=''}
# Stan sprzed zmian, do cofniecia. Przy powtornym przygotowaniu zostaje ten pierwszy.
if($old -and $old.sid -eq $sid){$s=$old}else{
  $s=[pscustomobject]@{account=$in.account;sid=$sid;own=[bool]$in.own;created=$created;shell=$script:shell;member=$member
    deny=[int](Get-ItemProperty $ts).fDenyTSConnections
    firewall=[bool](Get-NetFirewallRule -Group $fw|? Enabled -eq 'False')}
}
$s|ConvertTo-Json|Set-Content $state -Encoding UTF8
if(-not $member){Add-LocalGroupMember -SID S-1-5-32-555 -Member $sid -EA SilentlyContinue}
Set-ItemProperty $ts fDenyTSConnections 0
Enable-NetFirewallRule -Group $fw
'OK'
"""

_UNDO = _HIVE + r"""
if(-not (Test-Path $state)){'OK';exit 0}
$s=Get-Content $state -Raw|ConvertFrom-Json
if(Get-LocalUser -SID $s.sid -EA SilentlyContinue){
  With-Hive $s.sid {param($k)
    if($s.shell){Set-ItemProperty $k Shell $s.shell}else{Remove-ItemProperty $k Shell -EA SilentlyContinue}
  }
  if(-not $s.member){Remove-LocalGroupMember -SID S-1-5-32-555 -Member $s.sid -EA SilentlyContinue}
  # Konto zostaje wylaczone, nie usuniete: moga na nim byc pliki uzytkownika.
  if($s.created){Disable-LocalUser -SID $s.sid}
}
Set-ItemProperty $ts fDenyTSConnections $s.deny
if($s.firewall){Disable-NetFirewallRule -Group $fw}
Remove-Item "$dir\start.vbs","$dir\program.txt","$dir\last.txt",$state -Force -EA SilentlyContinue
'OK'
"""

_CHOOSE = _HIVE + r"""
$s=Get-Content $state -Raw|ConvertFrom-Json
$last="$dir\last.txt"
# Sesje ludzi: explorer to pulpit, wscript to program otwarty przez Kvimo, sihost ma kazda sesja.
$procs=@(Get-CimInstance Win32_Process -Filter "Name='explorer.exe' or Name='wscript.exe' or Name='sihost.exe'"|%{
  $o=Invoke-CimMethod -InputObject $_ -MethodName GetOwner; if($o.User){[pscustomobject]@{name=$_.Name;session=$_.SessionId;user=$o.User}}})
foreach($g in $procs|Group-Object session){
  $user=$g.Group[0].user; $names=@($g.Group|% name)
  if($user -ne $s.account -or $names -contains 'explorer.exe'){"BUSY $user";exit 0}
  if($names -contains 'wscript.exe'){
    # Program dziala dalej po zerwaniu polaczenia: ten sam otwieramy ponownie, inny musi poczekac.
    if((Test-Path $last) -and (Get-Content $last -Raw).Trim() -eq $in.command){$resume=$true}else{"OTHER $user";exit 0}
  }else{
    # Pusta sesja: Windows wrocilby do niej zamiast zalogowac od nowa i uruchomic program.
    & logoff.exe $g.Name; Start-Sleep 2
  }
}
if(-not $resume){
[IO.File]::WriteAllText($last,$in.command,[Text.Encoding]::Unicode)
$p="$dir\program.txt"
[IO.File]::WriteAllText($p,$in.command+"`r`n",[Text.Encoding]::Unicode)
& icacls.exe $p /grant ("*"+$s.sid+":M") | Out-Null
}
"""

# Odcisk certyfikatu, którym przedstawia się Pulpit zdalny.
_FINGERPRINT = r"""
$h=(Get-CimInstance -Namespace root\cimv2\TerminalServices Win32_TSGeneralSetting).SSLCertificateSHA1Hash
$c=Get-ChildItem Cert:\LocalMachine -Recurse|? Thumbprint -eq $h|select -First 1
'OK '+([BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($c.RawData))).Replace('-',':').ToLower()
"""


# --- wywołania (wszystkie czekają na Windows, więc tylko w tle) --------------------------

def new_password() -> str:
    """Losowe hasło konta Kvimo. Końcówka spełnia wymogi złożoności haseł Windows."""
    letters = string.ascii_letters + string.digits
    return "".join(secrets.choice(letters) for _ in range(24)) + "aA1!"


def state(conn: LibvirtConnection, uuid: str) -> WindowsState:
    data = json.loads(agent.powershell(conn, uuid, _STATE))
    return WindowsState(str(data["edition"]), bool(data["rdp"]), data["account"] or "",
                        bool(data["own"]))


def parse_apps(text: str) -> list[WindowsApp]:
    """Lista z JSON: bez powtórzeń, po nazwie; narzędzia administracyjne na końcu."""
    apps: dict[tuple[str, str], WindowsApp] = {}
    for item in json.loads(text or "[]"):
        try:
            icon = base64.b64decode(item.get("icon") or "", validate=True)
        except binascii.Error:
            icon = b""
        app = WindowsApp(item["name"], item["path"], item.get("args") or "",
                         item.get("folder") or "", icon)
        apps.setdefault((app.name.lower(), app.command.lower()), app)
    return sorted(apps.values(), key=lambda a: (a.path.lower().startswith("c:\\windows\\"),
                                                a.name.lower()))


def list_apps(conn: LibvirtConnection, uuid: str, account: str = "") -> list[WindowsApp]:
    """Programy z menu Start: wspólne i te zainstalowane tylko dla `account`."""
    return parse_apps(agent.powershell(conn, uuid, _LIST, {"account": account}))


def prepare(conn: LibvirtConnection, uuid: str, account: str = ACCOUNT, password: str = "",
            own: bool = False) -> None:
    """Przygotowuje Windows. own=True: istniejące konto użytkownika, bez zmiany hasła."""
    before = state(conn, uuid)
    if before.account and before.account.lower() != account.lower():
        # Poprzednie konto odzyskuje zwykły start; inaczej wskazywałoby na skrypt,
        # który późniejsze cofnięcie usuwa, i zostałoby bez pulpitu.
        undo(conn, uuid)
    data = {"account": account, "own": own, "script": START_SCRIPT}
    if not own:
        data["password"] = password
    answer = agent.powershell(conn, uuid, _PREPARE, data)
    if answer == "NO_ACCOUNT":
        raise AccountMissing(account)
    if answer == "TAKEN":
        raise AccountTaken(account)
    log.info("Windows %s przygotowany do otwierania programów (konto %s)", uuid, account)


def undo(conn: LibvirtConnection, uuid: str) -> None:
    """Przywraca ustawienia Windows sprzed prepare()."""
    agent.powershell(conn, uuid, _UNDO)
    log.info("Windows %s: cofnięto przygotowanie do otwierania programów", uuid)


def choose(conn: LibvirtConnection, uuid: str, command: str) -> str:
    """Wybiera program na najbliższe logowanie. Zwraca odcisk SHA-256 certyfikatu RDP."""
    word, _, rest = agent.powershell(conn, uuid, _CHOOSE + _FINGERPRINT,
                                        {"command": command}).partition(" ")
    if word == "BUSY":
        raise DesktopBusy(rest)
    if word == "OTHER":
        raise OtherAppOpen(rest)
    return rest


def fingerprint(conn: LibvirtConnection, uuid: str) -> str:
    """Odcisk SHA-256 certyfikatu RDP, do sprawdzenia, że odpowiada na pewno ta maszyna."""
    return agent.powershell(conn, uuid, _FINGERPRINT).partition(" ")[2]
