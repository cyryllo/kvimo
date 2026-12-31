# Karta graficzna dla maszyny

Maszyna może dostać całą kartę graficzną na wyłączność, np. do gier w Windows albo do
obliczeń (CUDA, modele językowe). Komputer jej wtedy nie używa.

## Kiedy to działa

- Komputer ma **dwie karty**: jedna wyświetla pulpit i zostaje komputerowi, druga idzie do maszyny.
- Druga karta ma **osobną grupę IOMMU** (może w niej być jej dźwięk HDMI i port PCIe).
- IOMMU jest włączone (VT-d u Intela, AMD-Vi u AMD w BIOS/UEFI).
- System: Debian albo Ubuntu (initramfs-tools).
- Do oddawanej karty **nie jest podłączony monitor** w chwili przygotowania. Kabel podłącz
  do niej dopiero po przygotowaniu i restarcie: wtedy pokaże obraz maszyny.

Wszystko to sprawdza okno **„Mój komputer”** (ikona po prawej u góry).

## Krok po kroku

1. „Mój komputer” → **„Przygotuj kartę…”**. Kvimo pokazuje, co zmieni w systemie,
   i pyta o hasło administratora. Najpierw robi kopię zmienianych plików w
   `/var/lib/kvimo/kopie/<data-godzina>/`.
2. **Uruchom komputer ponownie.** Od tej chwili komputer nie używa tej karty.
3. Ustawienia maszyny → **Karta graficzna** → **„Oddaj kartę tej maszynie”** (maszyna wyłączona).
4. Uruchom maszynę i zainstaluj w niej zwykły sterownik karty (NVIDIA, AMD).

## Windows w oknie Kvimo

Bez kabla od karty do monitora obraz maszyny zostaje w oknie Kvimo.

- **Rozdzielczość nie dopasowuje się do okna:** Ustawienia maszyny → Ekran → „Zmień kartę ekranu
  na virtio…”. Okno pokazuje, co najpierw zainstalować w Windows.
- **Program nie używa karty:** w Windows Ustawienia → System → Ekran → Grafika dodaj program
  i wybierz „Wysoka wydajność”. Bez tego np. Edge rysuje bez karty.
- **Program zgłasza OpenGL 1.1 (np. FreeCAD):** zainstaluj ze Sklepu Microsoft darmowy pakiet
  „OpenCL, OpenGL and Vulkan Compatibility Pack”, np. poleceniem
  `winget install --id 9NQPSL29BFFF --source msstore`. Program się uruchomi, ale 3D liczy
  procesor. Żeby liczyła karta, połącz się przez RDP (niżej).
- **Rozdzielczość przestała iść za oknem**, choć karta ekranu to już virtio: uruchom w Windows
  PowerShell jako administrator i wpisz `Restart-Service vgpusrv`.
- **Zwykłe konto Windows (bez praw administratora):** rozdzielczość nie idzie za oknem. To
  ograniczenie sterowników virtio dla Windows, nie Kvimo.
- **Animacje 3D w oknie nie są płynne.** Połącz się przez RDP albo podłącz monitor do oddanej karty.

## Płynny obraz Windows przez RDP

RDP to Pulpit zdalny wbudowany w Windows. Obraz omija wirtualną kartę ekranu, więc jest płynny,
a programy OpenGL i DirectX używają oddanej karty. W naszej próbie ta sama animacja 3D miała
5 klatek na sekundę w oknie Kvimo i 32 przez RDP.

Potrzebujesz **Windows Pro** (Home nie przyjmuje połączeń) i **konta z hasłem**. Sam PIN ani
logowanie w aplikacji Microsoft nie wystarczą. Jeśli tak się logujesz, załóż w Windows
osobne konto lokalne z hasłem. Ma ono własny pulpit i własne pliki.

1. W Windows: Ustawienia → System → **Pulpit zdalny** → włącz. W „Użytkownicy pulpitu
   zdalnego” dodaj konto, którym będziesz się łączyć (administratorzy mają dostęp od razu).
2. Sprawdź adres IP maszyny w Kvimo, w Szczegółach.
3. Na komputerze otwórz klienta RDP, np. KRDC albo Remminę, i połącz się z tym adresem.

Kroki 2 i 3 Kvimo robi samo: menu „Więcej” (⋯) albo prawy przycisk myszy na maszynie →
**„Otwórz przez RDP”**. O konto i hasło pyta klient RDP, Kvimo ich nie widzi.
Przy pierwszym połączeniu klient zapyta o nieznany certyfikat: to normalne, wybierz „Kontynuuj”.

- Windows wpuszcza **jedną osobę naraz**. Jeśli ktoś jest zalogowany w oknie Kvimo, Windows
  zapyta go o zgodę, więc najlepiej najpierw się tam wyloguj.
- Jeszcze płynniej (66 klatek zamiast 32 w tej samej próbie): w PowerShellu jako administrator
  wpisz polecenie i uruchom Windows ponownie:

```
reg add "HKLM\SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations" /v DWMFRAMEINTERVAL /t REG_DWORD /d 15 /f
```

Gier przez RDP nie sprawdzaliśmy. Do nich pewniejszy jest monitor podłączony do oddanej karty.

## Laptop

Karta NVIDIA w laptopie zwykle **nie ma wyjścia na monitor**. Maszyna jej użyje do obliczeń
i 3D, ale obraz maszyny zostaje w oknie Kvimo. Karta jest cały czas włączona, więc laptop
zużywa więcej prądu z baterii.

## Cofnięcie

„Mój komputer” → **„Cofnij przygotowanie karty…”**, potem restart. Kvimo usuwa tylko to,
co samo dodało: plik `/etc/modprobe.d/kvimo-vfio.conf` i linię `vfio_pci  # Kvimo`
w `/etc/initramfs-tools/modules`. Maszyny, które mają kartę, nie wystartują, dopóki nie
zabierzesz im jej w ustawieniach.

## Co zmienia Kvimo (dla dociekliwych)

```
/etc/modprobe.d/kvimo-vfio.conf:
options vfio-pci ids=<identyfikatory karty> disable_idle_d3=1
softdep <sterownik karty> pre: vfio-pci
/etc/initramfs-tools/modules: vfio_pci  # Kvimo
update-initramfs -u
```

`vfio-pci` przejmuje kartę przy starcie systemu, zanim zrobi to jej zwykły sterownik.
`disable_idle_d3=1` nie pozwala karcie zasnąć, gdy nie pracuje (karty w laptopach
potrafią się wtedy nie obudzić). Odpinanie karty w trakcie pracy komputera nie jest
używane, bo przy sterowniku NVIDIA potrafi zawiesić libvirt.

## Karty AMD (np. RX 570)

- W Windows zainstaluj sterownik ze strony [amd.com](https://www.amd.com/en/support), a nie z Windows Update. W próbie z RX 570 starszy sterownik z Windows Update skończył się niebieskim ekranem.
- Wyłączaj system w maszynie normalnie. Po „Wymuś wyłączenie” starsze Radeony mogą się zawiesić i zablokować cały komputer. Pomaga wtedy tylko wyłączenie komputera i włączenie go ponownie.
- Karta oddana w Kvimo 0.9.0 lub starszym siedzi w maszynie w dwóch gniazdach (osobno obraz i dźwięk). Przy wyłączonej maszynie kliknij „Zabierz kartę”, a potem „Oddaj kartę tej maszynie”, żeby trafiła do jednego, jak w prawdziwym komputerze.
