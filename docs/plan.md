# Plan budowy: okienkowy menedżer maszyn wirtualnych na KVM/QEMU/libvirt

Dec 15, 2026 @Cyryl

## Cel i założenia

Program to okienkowy menedżer maszyn wirtualnych dla zwykłego użytkownika Linuksa, wygodny jak VirtualBox, ale oparty na KVM/QEMU i libvirt. Najpierw Debian 13, potem inne dystrybucje.

**Co ma robić**

- tworzyć i uruchamiać maszyny bez znajomości XML i terminala
- podpinać urządzenia USB jednym kliknięciem
- dawać maszynom akcelerację grafiki: dzielenie karty albo oddanie jej w całości
- sprawdzać sprzęt i mówić wprost, co ten komputer potrafi

**Czego nie robi**

- nie zarządza serwerami, klastrami ani zdalnymi hostami (od tego jest Proxmox i virt-manager)
- nie pisze własnego silnika wirtualizacji, korzysta z gotowego libvirt

**Zasady projektu**

- Każdy etap kończy się działającym programem, który da się pokazać.
- Program nigdy nie zmienia ustawień systemu po cichu. Pokazuje, co zrobi, i pyta o zgodę.
- Nazwa własna, bez słów "VirtualBox" i "Proxmox" (zastrzeżone znaki). W tym planie używam nazwy roboczej `vmapp`.

## Stos technologiczny i wymagania

Python 3 z PyQt6 dla okienek i oficjalną biblioteką libvirt-python do sterowania maszynami. To ten sam zestaw, w którym powstał Ollama-manager, więc nie ma nauki od zera.

| Warstwa | Wybór | Uwagi |
| --- | --- | --- |
| Interfejs | PyQt6 | Licencja GPL v3, więc program też na GPL v3. Alternatywa: PySide6 (LGPL) |
| Sterowanie maszynami | libvirt-python | Pakiet `python3-libvirt` w Debianie |
| Silnik | QEMU/KVM | Bez zmian, z repozytorium dystrybucji |
| Konsola maszyny | remote-viewer (pakiet `virt-viewer`) | Osobne okno; wbudowanego podglądu nie robimy |
| Wspólne foldery | virtiofs | Pakiet `virtiofsd` |
| Windows 11 w maszynie | OVMF (UEFI) + swtpm (TPM) | Bez nich instalator Windows 11 odmówi |
| Ustawienia programu | plik TOML w `~/.config/vmapp/` | Maszyny trzyma libvirt, nie my |
| Testy | pytest + sterownik testowy libvirt (`test:///default`) | Testy bez prawdziwych maszyn |

**Połączenie z libvirt:** tryb systemowy `qemu:///system`, użytkownik w grupie `libvirt`. Tylko ten tryb pozwala na pass-through karty i pełną sieć. Tryb bez uprawnień (`qemu:///session`) zostaje na później.

**Pakiety na Debianie 13 do pracy:**

```bash
sudo apt install qemu-system-x86 libvirt-daemon-system libvirt-clients \
  python3-libvirt python3-pyqt6 virt-viewer ovmf swtpm virtiofsd \
  python3-pytest git
sudo usermod -aG libvirt $USER
```

Nazwy pakietów sprawdź przed instalacją poleceniem `apt search`, bo między wydaniami Debiana się zmieniają.

## Struktura projektu

Kod dzieli się na trzy warstwy: `core` rozmawia z libvirt, `hw` bada sprzęt, `ui` tylko wyświetla. Okienka nigdy nie wołają libvirt bezpośrednio, dzięki czemu logikę da się testować bez interfejsu.

```text
vmapp/
  pyproject.toml
  README.md
  LICENSE
  src/vmapp/
    main.py              # start programu
    core/
      connection.py      # połączenie z libvirt, ponawianie, zdarzenia
      machines.py        # lista, start, stop, usuwanie
      builder.py         # składanie XML nowej maszyny z szablonów
      snapshots.py
      screen.py          # miniatura ekranu maszyny
      networks.py        # sieci wirtualne i tryby kart
      usb.py             # etap 2
      terminal.py        # etap 2, konsola szeregowa i SSH
      shares.py          # etap 2, wspólne foldery
      gpu.py             # etapy 3 i 4
    hw/
      probe.py           # CPU, IOMMU, karty, wersje jądra/QEMU/Mesy
      report.py          # zamiana wyników na proste zdania dla użytkownika
    ui/
      main_window.py
      wizard_new_vm.py
      vm_details.py
      hardware_check.py  # etap 4
    templates/           # szablony XML: linux.xml, windows11.xml
    i18n/                # tłumaczenia: pl, en
  tests/
  packaging/
    debian/
    flatpak/
```

**Zasady kodu**

- Wywołania libvirt idą w osobnym wątku (QThread), żeby okno się nie zawieszało.
- Teksty interfejsu od początku przez mechanizm tłumaczeń Qt, po polsku i angielsku.
- Kolory i rozmiary interfejsu w jednym pliku motywu (`ui/theme.py`), nigdy wpisane na sztywno w okienkach. Startujemy z jasnym motywem, ciemny dojdzie później jako drugi zestaw kolorów.
- Komentarze na dwóch poziomach: krótko CO robi blok i DLACZEGO tak, przy nieoczywistych decyzjach.

## Etap 0: przygotowanie

Po tym etapie masz repozytorium, puste okno programu i pewność, że libvirt odpowiada.

**Zadania:** wszystkie zrobione.

**Gotowe, gdy:** `python -m vmapp` otwiera okno z napisem "Połączono z libvirt" i wersją QEMU.

## Etap 1: podstawy, pierwsza działająca wersja

Po tym etapie program zastępuje VirtualBoxa w codziennym użyciu: tworzysz maszynę z pliku ISO, uruchamiasz ją, widzisz ekran i robisz snapshoty.

**Co będzie mieć**

- lista maszyn z ikoną systemu, stanem i przyciskami Start, Wstrzymaj, Wyłącz
- miniatura ekranu działającej maszyny na liście i w szczegółach, odświeżana co kilka sekund
- kreator nowej maszyny w 4 krokach: system, plik ISO, zasoby (CPU, RAM, dysk), podsumowanie
- suwaki zasobów ze skokiem i podziałką: procesor co 1 rdzeń, pamięć co 4 GB, dysk w gotowych rozmiarach (20, 40, 80, 160, 320, 500 GB)
- strefy na suwakach: bezpiecznie, host może zwolnić, zablokowane. Suwak nie wchodzi w strefę zablokowaną: 2 rdzenie i 4 GB zawsze zostają dla hosta, dysk nie przekracza wolnego miejsca, a dół ogranicza minimum danego systemu
- przełącznik "Zablokuj tę pamięć dla maszyny": maszyna dostaje całą pamięć od razu i host jej nie odbiera (libvirt: ustawienia `memoryBacking`). Wyłączony: maszyna oddaje nieużywaną pamięć hostowi
- gotowe szablony: Linux, Windows 10, Windows 11 (z UEFI i TPM)
- konsola przez remote-viewer otwierana jednym kliknięciem
- snapshoty: utwórz, przywróć, usuń
- usuwanie maszyny z pytaniem, czy skasować też dysk
- stan maszyn odświeżany na żywo ze zdarzeń libvirt, bez odpytywania co sekundę

**Zadania:** wszystkie zrobione.

**Gotowe, gdy:** osoba, która nie zna libvirt, zainstaluje Debiana i Windows 11 w maszynach bez zaglądania do terminala.

## Etap 2: USB, wspólne foldery, schowek, terminal

Po tym etapie maszyna współpracuje z resztą komputera: widzi pendrive, ma wspólny katalog z hostem i wspólny schowek.

**Co będzie mieć**

- lista urządzeń USB hosta z przełącznikiem przy każdym, działa na włączonej maszynie
- reguły "to urządzenie zawsze do tej maszyny", rozpoznawane po producencie i modelu
- wspólne foldery przez virtiofs, dodawane z okna wyboru katalogu
- wspólny schowek i dopasowanie rozdzielczości do okna (przez agenta SPICE w gościu)
- zakładka "Terminal" w oknie programu: konsola szeregowa dla gości Linux (działa bez sieci) oraz SSH, z adresem IP maszyny odczytanym z libvirt
- podpowiedź, co doinstalować w gościu: `spice-vdagent` na Linuksie, pakiet virtio-win na Windows

**Zadania:** wszystkie zrobione.

**Gotowe, gdy:** pendrive włożony do laptopa pojawia się w maszynie po jednym kliknięciu, a plik zapisany we wspólnym folderze widać po obu stronach.

## Sieć: trzy rodzaje połączenia

Każda karta sieciowa maszyny działa w jednym z trzech trybów, wybieranym jednym kliknięciem. Libvirt obsługuje wszystkie trzy.

| Rodzaj | Jak działa | Wi-Fi | Etap |
| --- | --- | --- | --- |
| Jak przez router (NAT) | Maszyna ma adres w sieci wirtualnej i wychodzi do internetu przez hosta. Z sieci domowej jej nie widać. Tryb domyślny | Działa | 1 |
| Jak zwykła karta (most) | Maszyna dostaje adres IP z domowego routera, tak jak fizyczny komputer, i jest widoczna w sieci | Zwykle nie działa, to ograniczenie kart Wi-Fi. Na kablu działa | 2 |
| Sieć wewnętrzna | Własna sieć wirtualna: maszyny widzą siebie nawzajem i hosta, bez wyjścia na zewnątrz | Działa | 2 |

**Co będzie mieć**

- zakładka "Sieć" w szczegółach maszyny: wybór rodzaju, aktualny adres IP, kilka kart w jednej maszynie
- ekran "Sieci": lista sieci wirtualnych, tworzenie i usuwanie
- nowa sieć: nazwa, rodzaj (z internetem przez NAT albo wewnętrzna), zakres adresów, DHCP włączony lub nie
- tryb "jak zwykła karta" w dwóch wariantach: szybki (bez zmian w systemie, ale host i maszyna nie widzą się nawzajem) oraz pełny most na hoście
- uczciwy komunikat na Wi-Fi: program wykrywa rodzaj połączenia hosta i od razu mówi, że ten tryb wymaga kabla

**Zadania:** wszystkie zrobione.

**Gotowe, gdy:** maszyna w trybie "jak zwykła karta" na komputerze podłączonym kablem dostaje adres z domowego routera i odpowiada na ping z innego urządzenia w domu.

**Na później:** przekierowanie portów do maszyny za NAT-em. Libvirt nie ma do tego prostej opcji, więc to osobna, trudniejsza funkcja.

## Etap 3: akceleracja grafiki dla gości Linux

Po tym etapie maszyny z Linuksem mają płynny pulpit i 3D, a host nie traci karty graficznej. To tryb dzielenia karty przez virtio-gpu.

**Co będzie mieć**

- przełącznik "Akceleracja 3D" w ustawieniach maszyny, z trzema poziomami:
  1. OpenGL (VirGL): działa najszerzej, obsługiwany wprost przez libvirt
  2. Vulkan (Venus): wymaga QEMU 9.2 lub nowszego i świeżego jądra oraz Mesy
  3. Native context: najszybszy, dla kart AMD i Intel, wymaga najnowszych wersji
- automatyczny wybór najlepszego poziomu, jaki ten komputer obsłuży
- jasny komunikat, gdy czegoś brakuje, np. "Vulkan wymaga jądra 6.13, masz 6.12"

**Zadania**

- [ ] Venus i native context przez dopisanie parametrów QEMU do konfiguracji maszyny (libvirt pozwala na to w specjalnej sekcji), do czasu aż libvirt doda je oficjalnie. Sprawdzone i odłożone, powód niżej.

**Gotowe, gdy:** w maszynie z Debianem działa płynnie pulpit GNOME lub KDE i prosta gra 3D.

**Stan na grudzień 2026 (Debian 13: libvirt 11.3, QEMU 10.0, virglrenderer 1.1.0), sprawdzone na Radeonie 780M:**

- OpenGL (VirGL) działa przez zwykłą konfigurację libvirt. Robimy go teraz.
- Vulkan (Venus) odłożony. libvirt nie ma dla niego ustawień (nawet 13.0), a parametry QEMU w sekcji `qemu:override` działają, ale libvirt uruchamia QEMU z filtrem seccomp `spawn=deny`, który blokuje start `virgl_render_server`. Wtedy nie rusza nawet OpenGL. Jedyne obejście to `seccomp_sandbox = 0` w `/etc/libvirt/qemu.conf` dla wszystkich maszyn naraz, na co się nie zgodziliśmy. Do tego potrzebne są pamięć memfd i pakiet `virgl-server`. Wracamy, gdy libvirt doda Venus.
- Native context niedostępny: QEMU 10.0 nie ma tej opcji, a virglrenderer z Debiana nie obsługuje AMD w tym trybie.
- W oknie maszyny Vulkan i native context są widoczne, ale wyszarzone, z wyjaśnieniem.
- Przy OpenGL nie działają: zrzut ekranu (QEMU: „screendump: no surface”, Kvimo pokazuje opis zamiast miniatury) i snapshot działającej maszyny (QEMU: „virgl is not yet migratable”, Kvimo prosi o wyłączenie maszyny). Snapshot wyłączonej maszyny działa.
- Podgląd ekranu przy OpenGL sprawdzony też z dodatkowym ekranem `egl-headless` (kopia obrazu z karty): QEMU 10.0 dalej odpowiada „no surface”, także przy pytaniu QEMU bezpośrednio. Zostaje opis zamiast podglądu; zrzut z wnętrza maszyny (agent QEMU) odrzucony jako zbyt zależny od pulpitu gościa.
- **Od 0.4.2 OpenGL idzie przez dodatkowy ekran `egl-headless`, a SPICE jest zwykły.** W 0.4.1 OpenGL szedł wprost przez SPICE (`<gl enable='yes'>`, listen none) i przy otwartym oknie ekranu: restart maszyny kończył QEMU awarią (libspice-server, `spice_qxl_gl_scanout` przy zerowaniu karty, 4 na 6 prób, QEMU #3148), a start pulpitu KDE trwał tak długo, że KWin przechodził na rysowanie programowe (czarny obraz). Z `egl-headless`: 0 awarii na 3 restarty z oknem, pulpit zawsze z kartą 3D, glxgears 2500–3300 zamiast 500–1800 klatek/s, okno ekranu działa jak dla zwykłych maszyn (także przez Xwayland). Kvimo rozpoznaje starsze ustawienie i proponuje zapisanie OpenGL na nowo (sprawdzone na maszynie z ustawieniem z 0.4.1).
- Okno ekranu na Waylandzie przy skalowaniu ułamkowym (np. 115%): virt-viewer (GTK3) dostaje skalę 2 i po przełączeniu na pełny ekran daje maszynie podwójny rozmiar monitora (5982x2504 przy 3440x1440). Maszyny bez 3D otwieramy więc przez Xwayland (GDK_BACKEND=x11): pełny ekran ma dokładnie rozdzielczość monitora. Maszyny ze starszym ustawieniem 3D (OpenGL w SPICE) przez Xwayland miały poszarpany obraz, więc zostają na Waylandzie; od 0.4.2 3D idzie przez egl-headless i działa przez Xwayland jak zwykłe maszyny. Próba stałej rozdzielczości (`--auto-resize=never`) cofnięta: odbierała dopasowanie, a w maszynie nie było trybu 3440x1440. GDK_SCALE=1 nie pomaga (GTK3 na Waylandzie go pomija).
- Czarny ekran w maszynie z KDE po starcie: KWin startował przed gotowością karty 3D i przechodził na rysowanie programowe. Sprawa systemu w maszynie (w testowej pomogło opóźnienie SDDM do gotowości karty), nie Kvimo.
- Kreator nowej maszyny nie włącza 3D sam: tryb zmienia się w karcie „Grafika”. Zwykła grafika zostaje domyślna, bo przy instalacji systemu podgląd ekranu i snapshoty są cenniejsze.

**Uwaga:** dla gości Windows ten tryb nie ma stabilnych sterowników. Windows dostaje grafikę dopiero w etapie 4.

## Etap 4: kreator sprzętu i pass-through karty

Po tym etapie program sam ocenia komputer i prowadzi użytkownika przez oddanie karty graficznej maszynie. To główna przewaga nad VirtualBoxem i virt-managerem.

**Co będzie mieć**

- ekran "Co potrafi mój komputer" z prostymi odpowiedziami tak/nie i wyjaśnieniem:
  - wirtualizacja w procesorze włączona
  - IOMMU włączone w BIOS-ie i w jądrze
  - lista kart graficznych i to, która wyświetla pulpit
  - czy karta siedzi w osobnej grupie IOMMU
  - czy zintegrowana karta Intel obsługuje podział na wirtualne (SR-IOV)
- kreator pass-through: wybór karty, lista zmian w systemie, zgoda, wykonanie, instrukcja restartu
- obsługa trzech scenariuszy:
  1. dwie karty (zintegrowana + dedykowana): dedykowana idzie do maszyny, host zostaje na zintegrowanej
  2. Intel SR-IOV: jedna z wirtualnych kart idzie do maszyny
  3. jedna karta: ostrzeżenie, że host straci obraz na czas pracy maszyny, tryb dla zaawansowanych
- cofnięcie wszystkich zmian jednym przyciskiem

**Zadania**

- [ ] Zmiany wymagające roota (parametry jądra, przypisanie sterownika vfio) przez polkit, z podglądem przed wykonaniem i kopią zapasową zmienianych plików
- [ ] Przypisanie karty do maszyny przez libvirt w trybie zarządzanym, który sam odpina i oddaje kartę
- [ ] Kreator oddawania karty w interfejsie

**Gotowe, gdy:** na komputerze z dwiema kartami Windows 11 w maszynie widzi dedykowaną kartę i instaluje jej zwykły sterownik.

**Stan na 18.12.2026:** część A (okno „Co potrafi mój komputer”) gotowa. Część B (przypisanie karty do maszyny, zmiany w systemie przez polkit, kreator) odłożona do czasu, gdy będzie komputer z dwiema kartami: na komputerze z jedną kartą nie da się jej sprawdzić bez odebrania pulpitowi obrazu. Test na laptopie użytkownika z dwiema kartami.

**Stan na 29.12.2026:** część B dla scenariusza „dwie karty” napisana, wydana
w 0.8.0: przygotowanie karty w „Mój komputer” (pomocnik administratora
`kvimo-host-helper` przez polkit, kopia z datą, cofanie), strona „Karta graficzna”
w ustawieniach maszyny, blokada startu maszyny z nieprzygotowaną kartą. Sprawdzone ręcznie
na laptopie MSI GL75 (GTX 1650 Mobile, sterownik nvidia): karta musi być przy vfio-pci od
startu systemu (odpinanie w locie wiesza libvirt) i z `disable_idle_d3=1` (inaczej zasypia
w D3cold). Plik vBIOS nie był potrzebny. Jeszcze nie: SR-IOV, jedna karta, włączanie IOMMU
w GRUB (na razie tylko instrukcja), systemy bez initramfs-tools (Fedora: dracut).

**Do testów potrzebny jest prawdziwy sprzęt:** co najmniej jeden komputer z dwiema kartami i jeden z nowszym procesorem Intel.

## Etap 5: paczki i inne dystrybucje

Po tym etapie program instaluje się jednym plikiem na Debianie i Ubuntu, a potem na Fedorze i Archu.

- [ ] Test na Ubuntu LTS: paczka instaluje się na czystym Ubuntu 24.04 (sprawdza to automat w `.github/workflows/deb.yml`), zostaje sprawdzenie działania programu na prawdziwym Ubuntu
- [ ] Fedora (RPM) i Arch (AUR): różnią się głównie nazwy pakietów i ścieżki do plików UEFI
- [ ] Flatpak dopiero na końcu: program w piaskownicy musi rozmawiać z libvirt hosta i uruchamiać konsolę, co wymaga dodatkowej pracy

**Zależności paczki `.deb` (Debian 13)**, zbierane na bieżąco przy kolejnych funkcjach:

- *Depends* (bez nich program nie działa):
  - `python3`, `python3-pyqt6`, `python3-pyqt6.qtsvg` (ikony), `python3-libvirt`, `python3-pyte` (terminal)
  - `libvirt-daemon-system`, `libvirt-daemon-driver-qemu`, `qemu-system-x86`, `dnsmasq-base` (sieć NAT)
  - `ovmf` (UEFI), `swtpm`, `swtpm-tools` (TPM dla Windows 11)
  - `virt-viewer` (okno ekranu, `remote-viewer`), `qemu-system-modules-spice`
- *Recommends* (konkretne funkcje):
  - `virtiofsd`: wspólne foldery
  - `network-manager`: mostek sieciowy (`nmcli`)
  - `qemu-system-gui`, `qemu-system-modules-opengl`: akceleracja 3D (VirGL)
  - `virgl-server`: dopiero gdy wrócimy do Vulkana (Venus, `/usr/libexec/virgl_render_server`); na razie niepotrzebny
- Poza paczką: `virtio-win.iso` (sterowniki Windows) nie ma w Debianie; kreator podaje adres na stronie Fedory, użytkownik dodaje obraz do biblioteki.

**Gotowe, gdy:** świeża instalacja Debiana 13 po `sudo apt install ./vmapp.deb` ma działający program bez żadnych dodatkowych kroków.

## Wersja 0.7.0

Zatwierdzone 23.12.2026. Kolejność proponowana, każdy punkt osobno z testami.

- [x] **TPM 2.0 i Secure Boot dla Linuksa, do wyboru** w kreatorze, domyślnie
  wyłączone. TPM można dodać i usunąć także później (Ustawienia → System);
  Secure Boot tylko przy tworzeniu maszyny.
- [x] **Ikona systemu na kaflu maszyny**: Linux i Windows zamiast inicjałów, przy
  działającej maszynie mała ikona w rogu miniatury. Nieznany system: inicjały.
  Znaki narysowane dla Kvimo (bez logo Windows i Tuksa).
- [x] **System maszyny**: wybór w Ustawienia → Ogólne; dystrybucję z numerem wersji Kvimo
  rozpoznaje po płycie i od `qemu-guest-agent`. Ikona: kolor dystrybucji i pingwin, dla
  Debiana jego znak (GPL-3+), inne logo tylko z motywu ikon w systemie (są zastrzeżone).
- [x] **Import dysków z innych programów** (VDI, VMDK, VHDX, qcow2): nowa maszyna
  z istniejącego dysku, zamiana na qcow2, plik źródłowy zostaje bez zmian.
  Podstawa późniejszego importu z Proxmoxa. Archiwa OVA później.
- [x] **Eksport maszyny do plików**: dysk i ustawienia w jednym katalogu, do kopii
  zapasowej albo przeniesienia na inny komputer. Import czyta taki katalog; z opisu
  bierze tylko znane, bezpieczne części (bez urządzeń i plików tego komputera).
- [x] **Pobieranie obrazów systemów w kreatorze** i w oknie „Obrazy płyt” (Debian, Ubuntu, Fedora, Mint)
  ze sprawdzeniem sumy kontrolnej.
- [x] **Ciemny motyw**: jasny, ciemny albo zgodnie z systemem; zmiana działa od razu.
- [x] **Automatyczna nazwa i klucze SSH w maszynie z szablonu**: przy pierwszym starcie,
  przez `qemu-guest-agent` (Debian, Ubuntu). Fedora i RHEL domyślnie na to nie
  pozwalają, tam Kvimo pokazuje polecenia do wpisania.

Wbudowanego ekranu maszyny w oknie programu nie robimy (decyzja z 23.12.2026),
zostaje osobne okno virt-viewer.

## Co warto dodać później

Te funkcje nie są potrzebne do pierwszego wydania, ale każda wyraźnie podnosi wygodę.

| Funkcja | Co daje | Trudność |
| --- | --- | --- |
| Przywracanie maszyn po restarcie komputera | Maszyny, które działały przed wyłączeniem, wracają w tym samym stanie (`libvirt-guests`: ON_SHUTDOWN=suspend, ON_BOOT=start; zmiana pliku w /etc, więc przez polkit z podglądem i cofaniem) | Średnia |
| Import i eksport w formacie Proxmoxa | Przenoszenie maszyn laptop - serwer. **Najpierw import** (zaczynamy, gdy RX 570 trafi do desktopa; pierwsza maszyna: Windows 11 z oddaną kartą). Kreator „Importuj maszynę”: plik `qm config` (`.conf`) + dysk `.qcow2` przygotowany według [docs/help/proxmox_PL.md](help/proxmox_PL.md). Z `.conf`: procesory, pamięć, UEFI/BIOS, typ dysku (SCSI z virtio-scsi zostaje, bo Windows ma tylko ten sterownik), karta sieciowa z MAC, `smbios1` uuid jako UUID maszyny (aktywacja Windows). Pomijane z ostrzeżeniem: `hostpci`, `usb`, `efidisk0`, `tpmstate0` (nowe UEFI z kluczami MS i nowy TPM). Kreator korzysta z importu samych dysków z wersji 0.7.0. Kopie `vzdump` (`.vma.zst`) i pobieranie przez SSH później | Średnia |
| Kopie zapasowe na Proxmox Backup Server | Pomysł z 23.12.2026. Proxmox ma klienta dla zwykłego Linuksa (`proxmox-backup-client`, repozytorium `pbs-client` dla trixie), logowanie tokenem API, szyfrowanie po stronie klienta i przestrzenie nazw. Kvimo robiłoby to, co eksport do plików, i wysyłało wynik na serwer: katalog jako archiwum `.pxar` albo dysk jako `.img`. Do sprawdzenia na prawdziwym serwerze, bo dokumentacja tego nie mówi: czy `.img` przyjmuje zwykły plik i qcow2 (raczej trzeba surowego), jak przywrócić obraz, czy da się zapisać kopię jako typ `vm`, żeby Proxmox VE ją odtworzył, oraz czy każda kopia czyta cały dysk. Klient spoza Debiana, więc opcjonalny: Kvimo tylko podpowie, jak go zainstalować. Najpierw maszyna wyłączona, potem działająca (snapshot) i harmonogram | Średnia |
| Kontenery LXC obok maszyn | Lekkie środowiska bez pełnej wirtualizacji | Średnia |
| Tryb bez uprawnień (`qemu:///session`) | Działa bez grupy `libvirt` | Średnia |
| Programy z Windows jak zwykłe programy w Linuksie | Pomysł użytkownika z 30.12.2026. Lista programów zainstalowanych w Windows i skrót w menu Linuksa: kliknięcie uruchamia maszynę, jeśli trzeba, i otwiera samo okno programu przez RDP, z akceleracją na oddanej karcie. Podobnie działają WinApps i WinBoat. Próby z FreeCADem 30.12.2026 (docs/do-przetestowania.md): osobne okna RemoteApp odpadają (błąd FreeRDP, uciekające okienka); działa zwykłe RDP z programem zamiast pulpitu na osobnym koncie Windows, z klientem z Debiana 13. Ograniczenie: jeden program naraz. Klient: FreeRDP (`xfreerdp3` z Debiana 13), nie KRDC (decyzja użytkownika z 30.12.2026: KRDC pokazuje po drodze za dużo okienek); Kvimo podaje konto, hasło i ustawienia samo, hasła nie wpisuje w wierszu polecenia (widać je na liście procesów). Do sprawdzenia przed kodem: hasło w portfelu systemu, lista programów i ikony przez agenta QEMU, wybór programu przy każdym starcie | Wysoka |
| Wybór programu do RDP w ustawieniach Kvimo | Pomysł użytkownika z 30.12.2026. „Otwórz przez RDP” otwiera wybrany program: automatycznie (jak teraz: KRDC, potem Remmina), KRDC, Remmina albo FreeRDP. Lista pokazuje, które są zainstalowane. FreeRDP nie ma własnego okna logowania, więc o konto i hasło pyta wtedy Kvimo, tak samo jak przy skrótach do programów. Skróty zawsze używają FreeRDP | Średnia |
| Looking Glass przy pass-through | Obraz z oddanej karty w oknie na hoście | Wysoka |
| Akceleracja 3D dla Windows przez virtio-gpu | Windows bez oddawania karty | Zależy od dojrzałości sterowników |

## Ryzyka i rzeczy do sprawdzenia przed startem

Największe ryzyko to grafika: zależy od wersji jądra, QEMU i Mesy, które w Debianie stabilnym bywają za stare na najnowsze tryby.

- **Wersje w Debianie 13.** Sprawdź `uname -r`, `qemu-system-x86_64 --version`, `virsh --version`. Jeśli Vulkan (Venus) wymaga nowszego jądra niż w stabilnym wydaniu, etap 3 zaczyna się od samego OpenGL, a Vulkan działa z jądrem z backports.
- **Venus i native context w libvirt.** W dniu pisania planu nie potwierdziłem, czy libvirt ma dla nich własne opcje. Sprawdź informacje o wydaniach na libvirt.org. Jeśli ma, obejście z parametrami QEMU jest zbędne.
- **Snapshoty maszyn z UEFI.** W starszych wersjach libvirt były z nimi kłopoty. Przetestuj na Windows 11 w etapie 1, zanim zbudujesz interfejs snapshotów.
- **Zmiany w systemie przy pass-through.** Błąd w parametrach jądra może zostawić komputer bez obrazu. Dlatego: kopia zapasowa, podgląd zmian i przycisk cofania są obowiązkowe, nie opcjonalne.
- **Laptopy z dwiema kartami.** W wielu modelach dedykowana karta nie ma własnego wyjścia obrazu i pass-through działa gorzej albo wcale. Program musi to wykryć i powiedzieć uczciwie.
- **Licencja.** PyQt6 wymusza GPL v3. Jeśli wolisz swobodniejszą licencję, zdecyduj się na PySide6 przed napisaniem pierwszej linii.
- **Nazwa.** Wybierz ją przed etapem 5, bo trafia do nazwy paczki i katalogów ustawień.

## Prompt dla agentów

Wklej poniższy tekst jako instrukcję projektu dla agenta kodującego (np. plik `CLAUDE.md` lub `AGENTS.md` w repozytorium). Przy każdym zadaniu dopisz na końcu, nad którym etapem pracujesz.

```markdown
# Projekt: vmapp (nazwa robocza)

Budujesz okienkowy menedżer maszyn wirtualnych dla użytkowników desktopowych
Linuksa. Ma być wygodny jak VirtualBox, ale działa na KVM/QEMU przez libvirt.
System docelowy na start: Debian 13. Później inne dystrybucje.

## Stos
- Python 3, PyQt6, libvirt-python (pakiet python3-libvirt)
- Połączenie z libvirt: qemu:///system, użytkownik w grupie libvirt
- Konsola maszyny: zewnętrzny remote-viewer
- Testy: pytest, sterownik testowy libvirt test:///default
- Ustawienia programu: TOML w ~/.config/vmapp/

## Architektura (nie zmieniaj bez pytania)
- src/vmapp/core/  - cała rozmowa z libvirt
- src/vmapp/hw/    - badanie sprzętu hosta
- src/vmapp/ui/    - tylko okienka, bez wywołań libvirt
- src/vmapp/templates/ - szablony XML maszyn
- Warstwa ui woła core, nigdy odwrotnie i nigdy libvirt bezpośrednio.
- Każde wywołanie libvirt idzie w osobnym wątku (QThread). Okno nie może się zawiesić.
- Stan maszyn odświeżaj ze zdarzeń libvirt, nie przez odpytywanie w pętli.

## Etapy
0. Przygotowanie: repozytorium, połączenie, puste okno
1. Podstawy: lista maszyn, miniatura ekranu, kreator, konsola, snapshoty
2. USB, wspólne foldery (virtiofs), schowek, terminal (konsola szeregowa, SSH),
   sieci (NAT, jak zwykła karta, wewnętrzna)
3. Akceleracja grafiki dla gości Linux (virtio-gpu: VirGL, Venus, native context)
4. Kreator sprzętu i pass-through karty (VFIO, Intel SR-IOV)
5. Paczki: .deb, potem RPM, AUR, Flatpak

Pracuj tylko nad etapem wskazanym w zadaniu. Nie dodawaj funkcji z późniejszych
etapów, nawet jeśli wydają się łatwe.

## Zasady pracy
- Zanim napiszesz kod, podaj krótki plan: które pliki zmienisz i po co. Czekaj na zgodę
  przy zmianach w więcej niż 3 plikach.
- Małe kroki: jedna funkcja, testy, dopiero potem następna.
- Zanim użyjesz funkcji libvirt lub opcji QEMU, sprawdź ją w aktualnej dokumentacji
  (libvirt.org, qemu.org). Nie polegaj na pamięci, wersje szybko się zmieniają.
- Sprawdź wersje zainstalowane w systemie (virsh --version, qemu-system-x86_64 --version)
  i pisz kod, który działa z nimi, a nie z najnowszymi.
- Jeśli czegoś nie da się zrobić przez libvirt, powiedz to wprost i zaproponuj obejście.
  Nie zgaduj i nie wymyślaj nazw opcji.

## Bezpieczeństwo (twarde reguły)
- Program nigdy nie zmienia ustawień systemu po cichu. Każda zmiana wymagająca roota
  (parametry jądra, sterowniki, pliki w /etc) idzie przez polkit, z podglądem dla
  użytkownika, kopią zapasową zmienianego pliku i możliwością cofnięcia.
- Podczas pracy nie uruchamiaj sam poleceń z sudo i nie zmieniaj konfiguracji hosta.
  Jeśli test tego wymaga, opisz polecenie i poproś mnie o wykonanie.
- Nie usuwaj ani nie zmieniaj istniejących maszyn wirtualnych na moim komputerze.
  Do testów twórz własne, z nazwą zaczynającą się od "vmapp-test-".
- Nie usuwaj plików dysków bez wyraźnego potwierdzenia.

## Styl kodu
- Komentarze na dwóch poziomach: krótko CO robi blok (do szybkiego przeglądania)
  i DLACZEGO tak (przy nieoczywistych decyzjach). Przy sekcjach krytycznych wyjaśnij
  kod jak koledze, zanim go zaakceptuję.
- Podpowiedzi typów we wszystkich funkcjach publicznych.
- Kolory i rozmiary interfejsu trzymaj w jednym pliku motywu (ui/theme.py), nigdy na sztywno
  w okienkach. Teraz jest tylko jasny motyw, ciemny dojdzie później.
- Błędy libvirt zamieniaj na zrozumiałe zdania dla użytkownika. Szczegóły techniczne
  zapisuj do logu.
- Wszystkie teksty interfejsu przez mechanizm tłumaczeń Qt. Języki: polski i angielski.
- Język prosty, bez żargonu, także w komunikatach programu.

## Git
- Małe commity z opisem po polsku lub angielsku, co i dlaczego.
- Nigdy nie dodawaj siebie jako współautora commitów (żadnych linii Co-Authored-By).
- Nie rób push bez mojej zgody.

## Na koniec każdego zadania
Podaj: co zrobiłeś, jak to przetestować ręcznie (konkretne kroki), co zostało
do zrobienia w tym etapie i czego nie byłeś pewien.

## Aktualne zadanie
Etap: <numer i nazwa>
Zadanie: <jedno zadanie z listy etapu>
```

## Prompt podsumowanie

Jeden tekst z całością ustaleń, do wklejenia na start nowej rozmowy z agentem. Prompt z poprzedniej sekcji to stałe zasady pracy w repozytorium, ten opisuje, co budujemy i jak ma wyglądać.

```markdown
# Podsumowanie projektu: okienkowy menedżer maszyn wirtualnych (nazwa robocza: vmapp)

## Co budujemy
Program okienkowy dla zwykłego użytkownika Linuksa, wygodny jak VirtualBox, ale oparty
na KVM/QEMU przez libvirt. Działa lokalnie na komputerze użytkownika. Najpierw Debian 13,
potem inne dystrybucje. Nie zarządza serwerami ani klastrami. Nie korzysta z Proxmoxa.
Nazwa własna, bez słów "VirtualBox" i "Proxmox". Stan na dziś: sam plan i projekt
interfejsu, kodu jeszcze nie ma.

## Stos
- Python 3, PyQt6 (licencja GPL v3), libvirt-python (pakiet python3-libvirt)
- Połączenie: qemu:///system, użytkownik w grupie libvirt
- Ekran maszyny: zewnętrzny remote-viewer
- Wspólne foldery: virtiofs. Windows 11: OVMF (UEFI) + swtpm (TPM)
- Ustawienia programu: TOML w ~/.config/vmapp/
- Testy: pytest na sterowniku libvirt test:///default

## Architektura
- src/vmapp/core/  - cała rozmowa z libvirt (connection, machines, builder, snapshots,
  screen, networks, usb, shares, terminal, gpu)
- src/vmapp/hw/    - badanie sprzętu hosta (probe, report)
- src/vmapp/ui/    - tylko okienka (main_window, wizard_new_vm, vm_details,
  hardware_check, theme)
- src/vmapp/templates/ - szablony XML maszyn; src/vmapp/i18n/ - tłumaczenia pl, en
- ui woła core, nigdy libvirt bezpośrednio. Wywołania libvirt w osobnym wątku (QThread).
- Stan maszyn ze zdarzeń libvirt, nie z odpytywania w pętli.

## Etapy
0. Przygotowanie: repozytorium, połączenie z libvirt, puste okno
1. Podstawy: lista maszyn, miniatura ekranu, kreator, konsola, snapshoty
2. USB, wspólne foldery, schowek, terminal (konsola szeregowa, potem SSH),
   sieci (tworzenie sieci wirtualnych, tryb "jak zwykła karta")
3. Akceleracja grafiki dla gości Linux (virtio-gpu: VirGL, Venus, native context)
4. Kreator sprzętu i pass-through karty (VFIO, Intel SR-IOV)
5. Paczki: .deb, potem RPM, AUR, Flatpak
Na później: ciemny motyw, gotowe obrazy systemów,
import z VirtualBoxa, import/eksport Proxmox, LXC, tryb session.

## Interfejs (uzgodniony projekt)
Wygląd: jasny motyw, tło #EEF1F5, karty białe z ramką #D9DEE7, tekst #1B2230,
akcent niebieski #2456D6, czcionka Inter, zaokrąglenia 8-12 px, przyciski min. 44 px.
Kolory i rozmiary tylko w ui/theme.py, bo później dojdzie ciemny motyw.
Każdy przycisk ma ikonę kreskową w jednym stylu, w kolorze tekstu przycisku.

Okno główne:
- Górny pasek: ikona i nazwa, przyciski Nowa maszyna, Sprawdź sprzęt, Ustawienia,
  po prawej stan "Połączono z libvirt".
- Lewa kolumna: lista maszyn ze stanem (Działa, Wstrzymana, Wyłączona). Działająca
  maszyna pokazuje miniaturę ekranu zamiast ikony.
- Prawa część: nazwa maszyny, stan, przyciski Otwórz ekran, Wstrzymaj, Wyłącz.
- Zakładki: Przegląd, Terminal, Sieć, USB, Foldery, Grafika, Snapshoty.
- Przegląd to karty: Ekran (podgląd na żywo co 5 s), Zasoby, Grafika (tryb 3D),
  Urządzenia USB (przełącznik przy każdym), Wspólne foldery, Snapshoty.

Zakładka Terminal:
- Przełącznik "Konsola szeregowa / SSH", informacja o połączeniu (adres IP odczytany
  z libvirt), przycisk Rozłącz, pod spodem ciemne okno terminala.

Kreator nowej maszyny (4 kroki: System, Plik instalacyjny, Zasoby, Podsumowanie):
- Suwaki ze skokiem i podziałką z liczbami: procesor co 1 rdzeń, pamięć co 4 GB,
  dysk w gotowych rozmiarach 20, 40, 80, 160, 320, 500 GB.
- Pod suwakiem pasek stref: zielona (bezpiecznie), żółta (host może zwolnić),
  ciemnoczerwona (zablokowane). Suwak nie wchodzi w strefę zablokowaną.
- Blokady liczone z faktycznego sprzętu: część rdzeni i pamięci zawsze zostaje dla
  hosta (w projekcie przykładowo 2 rdzenie i 4 GB), dysk nie przekracza wolnego
  miejsca, dół ogranicza minimum danego systemu (Windows 11: 4 GB).
  Zablokowane wartości na podziałce są szare i przekreślone.
- Przełącznik "Zablokuj tę pamięć dla maszyny": włączony daje maszynie całą pamięć
  od razu i host jej nie odbiera (libvirt: memoryBacking), wyłączony pozwala oddawać
  nieużywaną pamięć hostowi.
- Ramka "Ustawione automatycznie" (dla Windows 11: UEFI z Secure Boot, TPM 2.0,
  płyta ze sterownikami virtio, sieć NAT).
- Wybór grafiki: Zwykła albo Karta dedykowana dla maszyny.
- Na dole: Anuluj, Wstecz, Dalej.

Ekran "Co potrafi mój komputer":
- Trzy kafle z odpowiedzią wprost (TAK / WYMAGA ZMIANY): Linux z akceleracją 3D,
  Windows z własną kartą, oddanie karty maszynie.
- Lista sprawdzeń ze stanem (W porządku / Do włączenia / Niedostępne): wirtualizacja,
  IOMMU, karta zintegrowana, karta dedykowana, wersje jądra/QEMU/Mesy, Intel SR-IOV.
- Ramka z planem zmian w systemie: lista kroków, przyciski "Pokaż dokładne zmiany"
  i "Cofnij wcześniejsze zmiany". Program niczego nie zmienia bez zgody.

Sieć (trzy rodzaje, wybór kafelkami w zakładce "Sieć" maszyny):
- Jak przez router (NAT): domyślny, maszyna wychodzi do internetu przez hosta.
- Jak zwykła karta (most): maszyna dostaje adres IP z domowego routera jak fizyczny
  komputer. Wymaga kabla, na Wi-Fi zwykle nie działa: program to wykrywa i mówi
  wprost. Dwa warianty: szybki bez zmian w systemie (host i maszyna się nie widzą)
  oraz pełny most na hoście przez NetworkManager, z polkit, podglądem i cofaniem.
- Sieć wewnętrzna: maszyny widzą siebie i hosta, bez wyjścia na zewnątrz.
- Ekran "Sieci": lista sieci wirtualnych i formularz nowej sieci (nazwa, rodzaj,
  zakres adresów, DHCP). Maszyna może mieć kilka kart.
- Na później: przekierowanie portów do maszyny za NAT-em.

Ikona aplikacji: zaokrąglony kwadrat w kolorze akcentu, na nim okno w oknie (tylne
jako biała ramka, przednie białe wypełnione) i trójkąt "start" w kolorze akcentu.
Do zasobnika (16 px) uproszczona wersja: samo okno z trójkątem.

## Twarde reguły
- Program nigdy nie zmienia systemu po cichu. Zmiany wymagające roota idą przez polkit,
  z podglądem, kopią zapasową pliku i możliwością cofnięcia.
- Agent nie uruchamia sam poleceń z sudo i nie zmienia konfiguracji hosta. Opisuje
  polecenie i prosi mnie o wykonanie.
- Agent nie rusza istniejących maszyn na moim komputerze. Testowe mają nazwę
  "vmapp-test-...". Dysków nie usuwa bez potwierdzenia.
- Przed użyciem funkcji libvirt lub opcji QEMU sprawdź ją w aktualnej dokumentacji
  i w wersjach zainstalowanych w systemie. Nie zgaduj nazw opcji.

## Styl i git
- Komentarze na dwóch poziomach: krótko CO robi blok i DLACZEGO tak. Sekcje krytyczne
  wyjaśnij jak koledze, zanim je zaakceptuję.
- Podpowiedzi typów, teksty interfejsu przez tłumaczenia Qt (pl, en), prosty język.
- Błędy libvirt jako zrozumiałe zdania, szczegóły do logu.
- Małe commity. Nigdy nie dodawaj siebie jako współautora (żadnych Co-Authored-By).
  Bez push bez mojej zgody.

## Do sprawdzenia, zanim powstanie kod
1. Wersje na moim Debianie: uname -r, qemu-system-x86_64 --version, virsh --version.
2. Czy libvirt ma już własne opcje dla Venus i native context (informacje o wydaniach
   na libvirt.org). Jeśli nie, użyjemy dopisywania parametrów QEMU.
3. Czy snapshoty działają dla maszyn z UEFI (test na Windows 11).
4. Czy QTermWidget działa z PyQt6. Jeśli nie, własny prosty widżet terminala.
5. Nazwy pakietów w Debianie 13 (apt search) przed instalacją.

## Pierwsze zadanie
Zacznij od etapu 0. Najpierw podaj krótki plan: jakie pliki utworzysz i po co, oraz
wynik punktów 1 i 5 z listy "Do sprawdzenia". Poczekaj na moją zgodę, potem załóż
strukturę katalogów, connection.py z czytelnym komunikatem błędu, puste okno główne
ze stanem połączenia i pierwszy test pytest. Na koniec napisz, jak to ręcznie
sprawdzić i co zostało do zrobienia.
```
