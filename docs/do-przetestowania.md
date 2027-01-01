# Do przetestowania ręcznie

Rzeczy, które działają w testach automatycznych i na maszynach próbnych, ale
nie zostały jeszcze sprawdzone na prawdziwym systemie w maszynie. Sprawdzone
punkty usuwamy z listy (historia jest w gicie).

## Maszyna i ustawienia

- [x] Zmiana nazwy: Ustawienia → Ogólne przy wyłączonej maszynie; nowa nazwa
      na liście i w panelu, snapshoty zostają.
      Sprawdzone 01.01.2027 na klonie Windows 11 (przez core, bez okien): nazwa zmieniona, maszyna startuje.
- [x] Zmiana procesora i pamięci: Ustawienia → System przy wyłączonej maszynie;
      po starcie system w maszynie widzi nowe wartości.
      Sprawdzone 01.01.2027: Windows 11 widzi 6 procesorów i 10 GB.
- [x] „Restart” (prośba do systemu w maszynie) i „Więcej → Wymuś ponowne
      uruchomienie” na działającej maszynie z Linuksem i z Windows.
      Windows 11 sprawdzony 01.01.2027 (41 s i 31 s do odpowiedzi agenta), restart Debiana 13 też. „Wymuś” na Linuksie nie.
- [x] „Klonuj” na wyłączonym Windows 11: kopia startuje (nowy TPM, więc przy
      BitLockerze poprosi o klucz odzyskiwania). Linux sprawdzony.
      Windows 11 sprawdzony 01.01.2027: kopia 47 GB w 61 s, startuje, nowy TPM gotowy. Kopia maszyny
      z kartą z komputera też ma tę kartę i wspólne foldery: przed startem obu naraz trzeba ją zabrać.
- [ ] Szablon z Windows 11: przygotowanie przez sysprep (polecenia w „Jak przygotować
      system”), potem „Utwórz maszynę”: nowy Windows pyta o konto i startuje.
      01.01.2027 na klonie: BitLocker wyłączony (270 s), ale sysprep odmówił też przez aplikacje ze Sklepu
      zainstalowane tylko dla jednego konta (0x80073cf2, `C:\Windows\System32\Sysprep\Panther\setuperr.log`).
      Pomogło `Get-AppxPackage -AllUsers 'nazwa' | Remove-AppxPackage -AllUsers` dla: Microsoft.MicrosoftOfficeHub,
      Microsoft.OneDrive.Photos, Microsoft.D3DMappingLayers. Szablon `kvimo-test-tpl` gotowy, sam się nie uruchamia.
      Zostało: nowa maszyna z szablonu i jej start; dopisać ten krok do `template_steps()` w ui/clone_dialog.py.
- [ ] Ustawienia → Ogólne → „Uruchamiaj maszynę razem z komputerem”: po restarcie
      komputera maszyna działa bez otwierania Kvimo.
- [ ] Menu ikony w zasobniku: start, wyłączenie i ekran maszyny; stany maszyn
      w menu zmieniają się na bieżąco.
- [ ] Pierwsze uruchomienie po instalacji paczki na koncie spoza grupy `libvirt`:
      „Dodaj mnie do grupy libvirt…” (okno hasła polkit), potem „Uruchom Kvimo
      ponownie” łączy się bez wylogowania.

- [x] Instalacja Linuksa z włączonym TPM i Secure Boot (kreator, krok 1): instalator
      startuje, a `mokutil --sb-state` pokazuje „SecureBoot enabled”. Gotowy Debian
      na takiej maszynie sprawdzony.
      Sprawdzone 01.01.2027: instalator Debiana 13.8 startuje, po instalacji „SecureBoot enabled”.
- [x] Zaszyfrowany dysk (LUKS) odblokowywany przez TPM w maszynie z Linuksem.
      Sprawdzone 01.01.2027: Debian 13, `clevis luks bind … tpm2 '{"pcr_bank":"sha256","pcr_ids":"7"}'`
      (bez `pcr_bank` odmawia, moduł TPM nie ma banku sha1); restart bez wpisywania hasła, 17 s.

## Ekran

- [ ] Windows 11: Ustawienia → Ekran → „Zwiększ pamięć obrazu do 64 MB”; potem
      w Windows rozdzielczość monitora (np. 3440×1440) jest do wyboru, a pełny
      ekran ją ustawia.
- [ ] Pełny ekran (Shift+F11) maszyny bez 3D na pulpicie Wayland ze skalowaniem
      ułamkowym: maszyna dostaje rozdzielczość monitora.

## Wspólne foldery

- [x] **Windows 11**: folder z Kvimo widoczny jako dysk w Eksploratorze
  1. W Windows zainstaluj WinFsp (https://winfsp.dev).
  2. W Kvimo: Ustawienia → Foldery wspólne → „Dodaj folder”. Jeśli Kvimo napisze,
     że zadziała po ponownym uruchomieniu, wyłącz i włącz maszynę.
  3. W Windows: z płyty virtio-win zainstaluj virtio-win-guest-tools, potem
     `services.msc` → „VirtIO-FS Service” → Typ uruchomienia: Automatyczny →
     Uruchom. Sprawdzenie: `sc query VirtioFsSvc`.
  4. Folder powinien pojawić się jako nowy dysk (zwykle Z:). Sprawdź zapis
     w obie strony i tryb „tylko do odczytu”.
  Sprawdzone 01.01.2027 (WinFsp 2.2): dysk Z: po restarcie, odczyt i zapis w obie strony, polskie znaki.
  Dodanie folderu na działającej maszynie przyjęte od razu. Tryb „tylko do odczytu” niesprawdzony.

## USB

- [ ] Kamera: Ustawienia → USB na działającej maszynie; obraz w programie
      (np. guvcview), po odpięciu kamera wraca na komputer. Maszyna wykrywa
      kamerę (sprawdzone 18.12.2026), obraz jeszcze nie.
- [ ] Pendrive: przełącznik na stronie USB na działającej maszynie, pendrive
      widoczny w maszynie, po odpięciu wraca na komputer.
- [ ] Reguła „Zawsze do tej maszyny”: pendrive podpina się sam przy starcie
      maszyny i po włożeniu do komputera.

## Pliki

- [ ] Przeciągnięcie pliku z menedżera plików na okno ekranu maszyny (virt-viewer,
      agent SPICE): plik pojawia się w Windows.

## Sieć

- [ ] Tryb „Jak zwykła karta”, wariant szybki: maszyna dostaje adres z domowego
      routera.
- [ ] Pełny most (zmienia połączenie komputera na kilka sekund): utworzenie,
      maszyna widoczna w sieci domowej i z tego komputera, „Usuń most…”
      przywraca poprzednie połączenie. Kopia ustawień w `~/.config/kvimo/kopie/`.

## Obrazy płyt i napędy CD/DVD

- [x] Zmiana płyty w działającym Windows (np. włożenie virtio-win po instalacji).
      Sprawdzone 01.01.2027: wysunięcie, virtio-win i z powrotem płyta Windows, zmiana widoczna w 3–6 s.

## Grafika 3D (OpenGL)

- [ ] Okno ekranu przy OpenGL (od 0.5.0 przez egl-headless): pełny ekran
      (Shift+F11), dopasowanie rozdzielczości do okna, schowek.
- [ ] Po powrocie do trybu „Zwykła” wraca podgląd ekranu i snapshot działającej
      maszyny.

## Snapshoty

- [x] Snapshot działającego Windows 11 (UEFI + TPM), przywrócenie, usunięcie.
      Sprawdzone 01.01.2027: zapis 4 s, przywrócenie 10 s, TPM i wspólny folder działają, usunięcie czyste.
      Snapshot wyłączonej maszyny też.

## Nowe w 0.7.0

- [ ] Ciemny motyw na prawdziwym pulpicie (Ustawienia programu → Motyw): jasny, ciemny
      i „jak w systemie” przy zmianie motywu w KDE.
- [ ] „Pobierz system…” w kreatorze: pasek postępu, przerwanie, instalacja z pobranego obrazu.
- [ ] „Importuj” z plikiem dysku z innego programu, najlepiej z Windows. Na Debianie
      sprawdzone 23.12.2026 (dysk VMDK, start w UEFI).
- [ ] „Eksportuj do plików…” i „Importuj” na innym komputerze (np. laptop), z zaznaczonym
      „To ta sama maszyna”. Na tym samym komputerze Debian sprawdzony 23.12.2026.
- [ ] Maszyna z szablonu z `qemu-guest-agent`: po pierwszym starcie pasek z informacją
      o nowej nazwie i kluczach SSH.

## Dostęp maszyn do KVM (0.7.1)

- [ ] Naprawa na prawdziwym komputerze. Zepsucie praw: `sudo chgrp clock /dev/kvm`
      (działającym maszynom nie szkodzi). „Mój komputer” ma pokazać przycisk „Napraw dostęp do
      KVM…”, a start maszyny okno z tą samą naprawą; po podaniu hasła maszyna startuje.
      Powrót ręcznie: `sudo udevadm trigger --action=add /dev/kvm`.

## Karta graficzna dla maszyny (etap 4B)

Na laptopie z GTX 1650: najpierw cofnąć ręczne zmiany z 29.12.2026
(`sudo rm /etc/modprobe.d/kvimo-test-vfio.conf`, `sudo cp ~/Pobrane/kvimo-test-gpu/modules.oryginal
/etc/initramfs-tools/modules`, `sudo update-initramfs -u`, restart), żeby karta wróciła do nvidia.

- [x] „Mój komputer”: punkt „Przygotowanie karty” mówi „Komputer jeszcze jej używa” i jest
      przycisk „Przygotuj kartę…”. Okno pytania pokazuje ostrzeżenia i pod „Pokaż zmiany
      w systemie” treść `/etc/modprobe.d/kvimo-vfio.conf`.
- [x] Po zgodzie jedno okno hasła polkit z opisem Kvimo; potem informacja o restarcie
      i katalog kopii w `/var/lib/kvimo/kopie/`. Po restarcie: karta przy `vfio-pci`
      (`lspci -nnk -s 01:00.0`), w „Mój komputer” „Gotowa” i przycisk „Cofnij przygotowanie karty…”.
- [x] Ustawienia maszyny → Karta graficzna: przy wyłączonej maszynie „Oddaj kartę tej maszynie”;
      maszyna startuje, w środku `nvidia-smi` pokazuje kartę. „Zabierz kartę” usuwa ją.
- [ ] Maszyna z kartą po cofnięciu przygotowania i restarcie: start kończy się oknem „Karta
      graficzna nie jest jeszcze gotowa”, libvirt się nie wiesza.
- [x] „Cofnij przygotowanie karty…”: po restarcie karta wraca do nvidia, w
      `/etc/initramfs-tools/modules` nie ma linii `vfio_pci  # Kvimo`.
      Sprawdzone 29.12.2026 na laptopie (GTX 1650): przygotowanie, oddanie, `nvidia-smi`
      w maszynie (P0, 4096 MiB), zabranie i cofnięcie; po cofnięciu plik modułów równy
      oryginałowi, karta przy nvidia. Kopie w osobnych katalogach z datą.
- [-] (pominięte, bez monitora w tej karcie) Desktop: z monitorem w RX 570 „Mój komputer” i strona „Karta graficzna” każą go
      przepiąć; po przepięciu i „Sprawdź ponownie” pojawia się „Przygotuj kartę…”.
- [x] Desktop z RX 570 (amdgpu na obu kartach): przygotowanie bierze też dźwięk HDMI
      (`1002:aaf0`), Radeon 780M zostaje przy amdgpu.
      Sprawdzone 31.12.2026 (RX 570 Pulse 8 GB, reset `bus`, jądro 6.12.123).
- [x] RX 570 w Debianie (`kvimo-test-gpu`), 31.12.2026: karta działa (`clpeak` ok. 5 TFLOPS, gość potrzebuje
      `firmware-amd-graphics`), ale PO TWARDYM WYŁĄCZENIU POTRAFI ZAWIESIĆ CAŁY KOMPUTER. Siedem startów
      było dobrych (restart od środka, zwykłe wyłączenia, jedno twarde bez obciążenia). Drugie twarde
      wyłączenie (`destroy`) było przy 100% zajętości: karta wstała i policzyła test, ale przy następnym
      zwykłym wyłączaniu gość stanął na amdgpu („last message was failed”), a host co chwilę zamierał
      (`AMD-Vi: Completion-Wait loop timed out`, `IOTLB_INV_TIMEOUT device=0000:01:00.0`). Pomogło dopiero
      wyłączenie i włączenie komputera. Przyczyna nieudowodniona; podejrzenie: karty Polaris mają tylko
      reset `bus`, który nie czyści całej karty.
- [ ] „Wymuś wyłączenie” i „Wymuś ponowne uruchomienie” maszyny z kartą z komputera pokazują ostrzeżenie.
- [x] RX 570 w Windows 11, 31.12.2026: DZIAŁA za drugim razem. Pierwsza próba: przy instalacji sterownika
      z Windows Update (31.0.12027.9001, 2023) niebieski ekran, potem Windows stawał przy starcie. Druga:
      sterownik AMD 26.12.1 dla Polaris/Vega (31.0.21927.6001), karta i jej dźwięk w JEDNYM gnieździe
      (funkcje 0 i 1, `multifunction='on'`), bez `<vmport state='off'/>`. Obliczenia OpenCL ok. 3,9 TFLOPS
      bez złych wyników, dwa zwykłe wyłączenia i starty bez błędów w gościu i na hoście. Resizable BAR
      został włączony (BAR 8 GB). Nie wiadomo, która z trzech zmian pomogła.
      W Windows wyłączono sterowniki z Windows Update (polityka ExcludeWUDriversInQualityUpdate).
- [ ] RX 570 w Windows 11: 3D w prawdziwym programie przez RDP.
      Monitora do tej karty nie podłączamy (decyzja użytkownika, 01.01.2027), obraz idzie przez RDP.
- [ ] „Oddaj kartę” wkłada kartę i jej dźwięk do jednego gniazda (zapis przyjęty przez libvirt 31.12.2026).
      Do sprawdzenia: „Zabierz kartę” i „Oddaj kartę” w Kvimo na Windows 11 z RX 570, potem start.
- [x] Desktop z GTX 950 (pulpit na Radeonie 780M), 29.12.2026: przygotowanie w Kvimo i restart;
      Windows 11 ze sterownikiem NVIDIA 582.78 widzi kartę (`nvidia-smi`, 2048 MiB), obraz
      zostaje w oknie Kvimo bez kabla. Debian: cztery starty i wyłączenia, karta za każdym
      razem wraca do `vfio-pci`.
- [x] Windows 11 z kartą, program 3D w oknie Kvimo (29.12.2026): NIEPŁYNNIE. Edge domyślnie rysuje
      programowo (Microsoft Basic Render Driver); po wybraniu GTX 950 w Ustawienia → Ekran →
      Grafika używa karty, ale akwarium WebGL ma ok. 7 kl./s w 1280x768 (QXL) i 5 w 1600x900
      (virtio), a karta jest obciążona w 5-9%. Prawdopodobnie ogranicza kopiowanie obrazu
      na wirtualną kartę (nieudowodnione). Do sprawdzenia: Looking Glass.
- [x] Windows 11 Pro z kartą przez RDP zamiast okna SPICE (29.12.2026): PŁYNNIE. To samo akwarium
      WebGL w 1600x900: 32 kl./s, a z `DWMFRAMEINTERVAL=15` (HKLM\SYSTEM\CurrentControlSet\Control\
      Terminal Server\WinStations, restart) 66 kl./s; do klienta (FreeRDP) dociera co najmniej 43.
      RDP nie rysuje przez wirtualną kartę, więc to ona ograniczała okno SPICE. Windows Home
      nie przyjmuje połączeń RDP.
- [x] „Otwórz przez RDP” w Kvimo 0.8.1.1 otwiera KRDC z adresem maszyny (sprawdzone przez użytkownika,
      30.12.2026). KRDC w kontenerze: konto lokalne z hasłem wchodzi na pulpit. KRDC pyta o certyfikat,
      a Enter wybiera tam „Anuluj”.
- [ ] „Otwórz przez RDP” przy wyłączonym Pulpicie zdalnym: pojawia się instrukcja.
- [x] Samo okno programu z Windows (RemoteApp), Windows 11 Pro, 30.12.2026, `xfreerdp3` w kontenerze (X11):
      FreeCAD działa jako osobne okno z własnym tytułem i ikoną, OpenGL na GTX 950, ok. 50 zmian obrazu
      na sekundę przy obracaniu modelu, okno po 7-8 s, zmiana rozmiaru i pytanie o zapis działają.
      Wystarczy wpis programu w `TSAppAllowList\Applications\<alias>` (Name, Path, CommandLineSetting=1),
      bez zezwalania na wszystkie programy. FreeRDP 3.15 z Debiana 13 pokazuje czarne okno albo
      zatrzymany ekran powitalny; 3.34.1 (sid, ta sama wersja jest w trixie-backports) działa.
      Po zamknięciu programu klient kończy się po ok. 20 s, a sesja w Windows zostaje rozłączona.
- [x] RemoteApp na prawdziwym pulpicie (KDE, Wayland przez Xwayland, FreeRDP 3.34.1 z kontenera), 30.12.2026:
      okno FreeCADa się otwiera i da się w nim projektować (sprawdzone przez użytkownika). Przerwane
      logowanie (`+auth-only`) blokuje następne połączenie na ok. minutę.
- [x] RemoteApp: BŁĄD FreeRDP 3.34.1, okienko „Zapisać?” samo jedzie w prawo po ok. 7 px (szerokość
      niewidocznej ramki okien Windows 11), aż do brzegu ekranu. Zauważone przez użytkownika, odtworzone
      pod kwin_x11. Nie pomaga `-decorations`, `hidef:off` ani `-gfx`. Dlatego nie używamy RemoteApp.
- [x] Program zamiast pulpitu (30.12.2026): osobne konto Windows z wartością `Shell` w jego
      HKCU\Software\Microsoft\Windows NT\CurrentVersion\Winlogon = `wscript.exe //B start.vbs`; skrypt uruchamia
      program zmaksymalizowany, czeka i wylogowuje. Zwykłe RDP, wystarcza FreeRDP 3.15 z Debiana 13: OpenGL na
      GTX 950, zmiana rozmiaru okna, okienka stoją w miejscu, po zamknięciu programu klient kończy się
      po 3 s. `xfreerdp3 /shell:` Windows 11 Pro pomija (pokazuje pulpit).
- [x] To samo na prawdziwym pulpicie (FreeRDP 3.15 z kontenera, 30.12.2026): działa, płynniej niż RemoteApp
      (użytkownik). Widać dwie ramki, z Linuksa i z Windows.
- [x] Bez ramki linuksowej (`-decorations`, kontener, kwin_x11): zostaje belka Windows, ale jej przycisk
      minimalizacji zwija program do paska w rogu pustego okna. Zalecenie: ramka linuksowa zostaje.
- [x] To samo przyciskiem „Otwórz przez RDP” w Kvimo (30.12.2026): po zalogowaniu na konto `kvimo` otwiera się
      od razu FreeCAD (sprawdzone przez użytkownika).
- [x] Kod „Programy z Windows” na prawdziwym Windows 11 (30.12.2026, portfel zastępczy, FreeRDP 3.15 w kontenerze):
      skrót przy wyłączonej maszynie otworzył FreeCADa po ok. 40 s; konto od Kvimo i własne konto, folder
      z Linuksa z polskimi znakami, zajęty pulpit, inny program, powrót do otwartego, cofnięcie.
- [x] Paczka próbna 0.8.2.1 na pulpicie: użytkownik potwierdził, że działa (30.12.2026), bez wyliczania szczegółów.
- [ ] Szczegółowo na pulpicie: skrót w menu KDE przy wyłączonej maszynie,
      ikona na pasku zadań, ostrość przy skalowaniu 115%, polska klawiatura, dźwięk, schowek.
- [x] Czarne prostokąty w oknie FreeRDP (01.01.2027, Windows 11, FreeRDP 3.15 i 3.34.1): rysowanie ginie, gdy akurat
      przychodzi obraz (4 z 20 i 3 z 20 prób, Xvfb bez pamięci okien). Z `core/repaint.py` czarne pole znika po
      powrocie do okna (5 z 5, FreeRDP 3.15).
- [ ] To samo na pulpicie (KDE, Wayland): program z Windows, kilka minut w innym oknie, powrót.
- [ ] Programy przez KRDC (Ustawienia → „Programy z Windows otwiera” → KRDC): program z „Windows 11” się otwiera,
      pytanie o certyfikat i portfel najwyżej raz, zapis na dysku „Linux”, po zamknięciu programu okno KRDC znika.
      Podawanie hasła i sprzątanie portfela sprawdzone 01.01.2027 z zastępczym KRDC, bez prawdziwej maszyny.
- [x] Kilka programów w jednym oknie, programy ze Sklepu i programy uruchamiające inny (01.01.2027, klon Windows 11,
      FreeRDP w kontenerze): drugi program na wierzchu, ponowne otwarcie wyciąga okno bez drugiej kopii, Notatnik
      na całe okno, powrót do rozłączonej sesji, 10 s przerwy między programami nie wylogowuje, po zamknięciu
      ostatniego okna wylogowanie po 2 s. Kalkulator (aplikacja UWP) nie otwiera się bez explorer.exe.
- [ ] To samo na pulpicie: dwa skróty z menu KDE, z KRDC i z FreeRDP.
- [ ] Katalog wymiany plików: program z Windows zapisuje plik na dysku „Linux”, plik jest w `~/Kvimo`
      („Otwórz katalog” w zakładce „Programy”). Potem „Zmień…” na inny katalog i „Wyłącz” (dysku nie ma).
- [ ] „Mam już konto w Windows” na koncie użytkownika; potem zwykłe zalogowanie pokazuje pulpit.
- [ ] Ustawienia → „Pulpit Windows (RDP) otwiera” → FreeRDP, przycisk „Otwórz przez RDP” pyta o konto.
- [x] Windows 11 z kartą, dopasowanie rozdzielczości do okna: z QXL nie działa (agent SPICE,
      `consistent_displays`, nie zmienia rozdzielczości, gdy obok QXL jest inna karta).
      Z kartą virtio i usługą `vgpusrv -i` (płyta virtio-win, folder viogpudo) działa do 3440x1440.
      Zmiana karty w Kvimo: Ustawienia → Ekran → „Zmień kartę ekranu na virtio…”; polecenia
      z tego okna i zmiana sprawdzone na Windows 11 (klient testowy, 1500x900 i 1920x1080).
- [x] To samo w zwykłym oknie ekranu Kvimo (29.12.2026): działa, pełny ekran daje 3440x1440, ale
      dopiero po ponownym uruchomieniu usługi `vgpusrv` w Windows. Przedtem rozmiar docierał
      do sterownika, a program `viogpuap` go nie ustawiał. Przyczyna nieznana.
- [x] Po restarcie Windows i zalogowaniu (30.12.2026, `virt-viewer` z opcjami Kvimo w kontenerze):
      na koncie administratora rozdzielczość idzie za oknem, także po blokadzie ekranu i gdy
      wcześniej ktoś logował się przez RDP. Awaria z 29.12 (program działał, nie reagował)
      nie powtórzyła się, przyczyna nieznana; pomaga `Restart-Service vgpusrv`.
- [ ] Zwykłe konto Windows (bez praw administratora): rozdzielczość NIE idzie za oknem. `viogpuap`
      kończy się zaraz po starcie, prawdopodobnie bo nie może pisać do potoku usługi (domyślne
      prawa potoku, `viogpu/shared/pipe.cpp`). Błąd virtio-win, do zgłoszenia. Opisane w pomocy.
- [x] Windows 11 z kartą, OpenGL w oknie Kvimo (29.12.2026): FreeCAD zgłasza OpenGL 1.1
      (GDI Generic), bo okno jest na karcie virtio, która nie ma sterownika OpenGL. Pakiet
      Microsoftu „OpenCL, OpenGL and Vulkan Compatibility Pack” (Sklep, 9NQPSL29BFFF) daje
      OpenGL 4.6, ale liczy procesor (Microsoft Basic Render Driver). `GpuPreference=2`
      i `MESA_D3D12_DEFAULT_ADAPTER_NAME=NVIDIA` tego nie zmieniają.
- [x] FreeCAD z tym pakietem uruchamia się w oknie Kvimo bez ostrzeżenia (sprawdzone przez użytkownika).
- [x] OpenGL przez RDP (29.12.2026): NVIDIA GeForce GTX 950, 4.6.0, także bez pakietu; FreeCAD
      działa na karcie (`nvidia-smi`). Windows wpuszcza jedną osobę naraz: przy zalogowanym
      użytkowniku pyta go na ekranie o zgodę.
- [x] Windows używał najwyżej 2 rdzeni (każdy rdzeń był osobnym procesorem). Start naprawia układ,
      zmiana liczby rdzeni zmienia go razem z nią. Sprawdzone 29.12.2026: Windows 11 widzi 4, potem 6.
- [x] Maszyna z 3D po dołożeniu karty (adres karty pulpitu przesunął się z 0c na 0d): start
      wpisuje jej aktualną kartę. Sprawdzone 29.12.2026 na `kvimo-test-gpu`.
