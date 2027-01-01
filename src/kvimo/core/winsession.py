"""Skrypty, które działają w Windows w sesji konta z programami.

CO:
- START_SCRIPT (start.vbs): startuje zamiast pulpitu, otwiera wybrany program.
- SESSION_SCRIPT (session.ps1): pilnuje otwartej sesji. Dokłada kolejne programy,
  wyciąga na wierzch te już otwarte i wylogowuje, gdy nie ma już żadnego okna.

DLACZEGO koniec rozpoznajemy po oknach, a nie po pierwszym programie: niektóre programy
tylko uruchamiają inny i same się kończą, a w jednej sesji może działać kilka naraz.

DLACZEGO w skryptach nie ma polskich liter: VBScript czyta je według strony kodowej Windows.
"""

from __future__ import annotations

FRESH_S = 120                # tyle sekund prośba o program jest ważna
DIR = r"C:\ProgramData\Kvimo"
PACKAGED = "shell:AppsFolder\\"   # tak zaczyna się polecenie programu ze Sklepu Microsoft

START_SCRIPT = rf"""' Kvimo: otwiera program wybrany w Linuksie, a bez prosby od Kvimo zwykly pulpit.
Set s = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
p = "{DIR}\program.txt"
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
  ' Zwykly program od razu stad: PowerShell wstaje dluzej. Program ze Sklepu otwiera session.ps1.
  If Left(cmd, {len(PACKAGED)}) <> "{PACKAGED}" Then s.Run cmd, 3, False
  s.Environment("Process")("KVIMO_APP") = cmd
  code = 0
  ' Kropka na poczatku: zmienne skryptu maja byc wspolne dla jego funkcji.
  ' Tresc zamiast -File: zasady firmowe moga blokowac pliki skryptow.
  q = Chr(34)
  code = s.Run("powershell.exe -NoProfile -WindowStyle Hidden -Command " & q & ". ([scriptblock]::Create([IO.File]::ReadAllText('{DIR}\session.ps1')))" & q, 0, True)
  ' Bez tego wylogowanie zamkneloby program, ktory dopiero co sie otworzyl.
  If code <> 7 Then s.Popup "Close this window when you finish working.", 0, "Kvimo"
  s.Run "logoff.exe", 0, False
End If
"""

SESSION_SCRIPT = rf"""# Kvimo: pilnuje programow otwartych z Linuksa. Kod 7: wszystkie okna zamkniete.
$ErrorActionPreference='SilentlyContinue'
$request='{DIR}\program.txt'; $packaged='{PACKAGED}'; $fresh={FRESH_S}
""" + r"""
$session=(Get-Process -Id $PID).SessionId
Add-Type -TypeDefinition @'
using System; using System.Runtime.InteropServices;
namespace Kvimo {
[ComImport,Guid("2e941141-7f97-4756-ba1d-9decde894a3d"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IActivation { [PreserveSig] int ActivateApplication([MarshalAs(UnmanagedType.LPWStr)]string id,[MarshalAs(UnmanagedType.LPWStr)]string args,int options,out uint pid); }
public static class Win {
  [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] static extern bool BringWindowToTop(IntPtr h);
  [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h,int how);
  [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h,IntPtr pid);
  [DllImport("user32.dll")] static extern bool AttachThreadInput(uint a,uint b,bool on);
  [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
  [DllImport("wtsapi32.dll")] static extern bool WTSQuerySessionInformation(IntPtr s,int id,int what,out IntPtr data,out int size);
  [DllImport("wtsapi32.dll")] static extern void WTSFreeMemory(IntPtr p);
  public static void Activate(string id){ uint pid; var m=(IActivation)Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid("45BA127D-10A8-46EA-8AB7-56EA9078943C"))); m.ActivateApplication(id,null,0,out pid); }
  // Windows pozwala zmienic okno na wierzchu tylko temu, kto ma klawiature: laczymy sie z nim na chwile.
  public static void Front(IntPtr h,bool max){
    uint me=GetCurrentThreadId(), other=GetWindowThreadProcessId(GetForegroundWindow(),IntPtr.Zero);
    bool on=other!=0 && other!=me && AttachThreadInput(me,other,true);
    if(IsIconic(h)) ShowWindow(h,9); else if(max) ShowWindow(h,3);
    BringWindowToTop(h); SetForegroundWindow(h);
    if(on) AttachThreadInput(me,other,false); }
  // Czy ktos patrzy na te sesje (0 = polaczona). Rozlaczona nie ma karty 3D, programy by sie nie otworzyly.
  public static bool Connected(){ IntPtr d; int n; if(!WTSQuerySessionInformation(IntPtr.Zero,-1,8,out d,out n)) return true; int v=Marshal.ReadInt32(d); WTSFreeMemory(d); return v==0; }
}}
'@
$shell=New-Object -ComObject WScript.Shell
# Okna samego Windows, ktore nie sa programami.
$system='TextInputHost','ShellExperienceHost','StartMenuExperienceHost','SearchHost','LockApp'
function Get-Mine { Get-Process|?{$_.SessionId -eq $session -and $_.Id -ne $PID} }
function Get-Open { Get-Mine|?{$_.MainWindowHandle -ne 0 -and $system -notcontains $_.Name} }
function Get-Exe($c){ if($c -match '^"([^"]+)"'){$matches[1]}else{($c -split ' ')[0]} }

$known=@{}       # polecenie -> proces z jego oknem
$had=@{}         # procesy, ktore mialy okno
$wait=$null      # polecenie, na ktorego okno czekamy
$first=$env:KVIMO_APP
function Start-App($c,$run){
  if($known[$c]){
    $p=Get-Open|?{$_.Id -eq $known[$c]}|select -First 1
    if($p){[Kvimo.Win]::Front($p.MainWindowHandle,$false);return}
  }
  $script:wait=@{command=$c;exe=(Get-Exe $c);until=(Get-Date).AddSeconds(120)
    before=@(if($c -ne $first -or $known.Count){Get-Open|%{"$($_.Id) $($_.MainWindowHandle)"}})}
  $script:began=Get-Date; $script:seen=$false
  if($c.StartsWith($packaged)){[Kvimo.Win]::Activate($c.Substring($packaged.Length))}
  elseif($run){[void]$shell.Run($c,3,$false)}
}
Start-App $first $false
$empty=0
while($true){
  if((Test-Path $request) -and [Kvimo.Win]::Connected()){
    $file=Get-Item $request
    $c=@(Get-Content $request -Encoding Unicode)[0]
    $old=((Get-Date)-$file.LastWriteTime).TotalSeconds -gt $fresh
    Remove-Item $request -Force
    if($c -and -not $old){Start-App $c $true}
  }
  $open=@(Get-Open)
  foreach($p in $open){$had[$p.Id]=1}
  if($wait){
    $new=$open|?{$wait.before -notcontains "$($_.Id) $($_.MainWindowHandle)"}|select -First 1
    if($new){
      $known[$wait.command]=$new.Id
      if($wait.before.Count -or $wait.command.StartsWith($packaged)){[Kvimo.Win]::Front($new.MainWindowHandle,$true)}
      $wait=$null
    }elseif((Get-Date) -gt $wait.until){$wait=$null}
  }
  if($open.Count){$empty=0;$seen=$true}
  else{
    $empty++
    $now=Get-Date; $age=($now-$began).TotalSeconds
    $programs=@(Get-Mine|?{$_.Path -and $_.Path -notlike "$env:windir\*"})
    if($seen){
      # Program bez okna moze jeszcze zapisywac, a swiezo uruchomiony dopiero pokaze okno.
      $hold=($empty -lt 30 -and @($programs|?{$had[$_.Id]}).Count) -or @($programs|?{($now-$_.StartTime).TotalSeconds -lt 30}).Count
    }else{$hold=$age -lt 20 -or ($programs.Count -and $age -lt 180)}
    if($empty -ge 2 -and -not $hold -and -not (Test-Path $request)){break}
  }
  Start-Sleep -Milliseconds 800
}
exit 7
"""
