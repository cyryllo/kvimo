# Kvimo

*(English version: [README.md](README.md))* · **Strona projektu:** [cyryllo.github.io/kvimo](https://cyryllo.github.io/kvimo/pl/)

**Okienkowy menedżer maszyn wirtualnych dla Linuksa.** Tworzysz maszynę z pliku
ISO, uruchamiasz ją i pracujesz w niej.
Pod spodem działa sprawdzony silnik wirtualizacji z jądra Linuksa: KVM, QEMU
i libvirt.

Gotowa paczka `.deb` dla Debiana 13 jest w
[wydaniach](https://github.com/cyryllo/kvimo/releases/latest).
[Zgłoszenia błędów i uwagi](https://github.com/cyryllo/kvimo/issues) są mile widziane.

![Okno główne Kvimo](docs/screenshots/glowne-okno.png)

## Do czego to jest

Kvimo jest dla zwykłego użytkownika komputera z Linuksem, który chce mieć
w okienku drugi system: Windows do jednego programu, inną dystrybucję Linuksa
do testów albo czystą maszynę do nauki. Ma być tak wygodny jak popularne
programy do maszyn wirtualnych, ale korzysta z tego, co Linux ma wbudowane.

- **Prosto:** kreator w czterech krokach, suwaki zamiast liczb w plikach
  konfiguracyjnych, komunikaty po polsku i bez żargonu.
- **Bezpiecznie dla komputera:** program pilnuje, żeby maszyna nie zabrała
  komputerowi całej pamięci i procesora, i niczego nie zmienia w systemie
  bez pytania.
- **Szybko:** maszyny działają na KVM, czyli z prędkością bliską prawdziwego
  sprzętu.
- **Bez zamykania w jednym programie:** maszyny trzyma libvirt, więc widzą je
  też inne narzędzia (np. virt-manager, virsh).

Kvimo nie służy do zarządzania serwerami, klastrami ani zdalnymi hostami.
Do tego są inne narzędzia.

## Możliwości

### Maszyny

- Lista maszyn ze stanem odświeżanym na żywo i miniaturą ekranu działającej maszyny.
- Panel maszyny: widok **Szczegóły** pokazuje wszystkie parametry
  w ramkach (system, procesor i pamięć, ekran, dyski i napędy, sieć, USB,
  foldery, schowek) z małym podglądem ekranu; snapshoty i terminal mają osobne widoki. Zmiany robi się w oknie
  **Ustawienia…** z listą stron, także nazwę, liczbę rdzeni i pamięć wyłączonej maszyny.
- Dyski: dodanie nowego dysku i powiększenie istniejącego (także na włączonej
  maszynie). Dysk można tylko powiększyć, nigdy zmniejszyć, więc żadne dane
  nie zostaną ucięte; program mówi potem, jak powiększyć partycję w Windows
  albo w Linuksie. Dodatkowy dysk można odłączyć od wyłączonej maszyny; plik
  dysku znika tylko wtedy, gdy to zaznaczysz. Okno **Dyski** w górnym pasku
  pokazuje wszystkie pliki dysków i maszynę, która ich używa; nieużywane
  można usunąć albo podłączyć do innej maszyny, więc zbędne pliki się nie
  zbierają.
- **Klonowanie:** niezależna kopia wyłączonej maszyny z własnymi dyskami, nowym
  identyfikatorem i nowym adresem karty sieciowej (MAC). Program podpowiada, co
  warto zmienić w systemie kopii.
- **Szablony:** przygotowana maszyna zmieniona w szablon nie da się przypadkiem
  uruchomić. „Utwórz maszynę” robi z niej nową, niezależną maszynę; wybierasz
  nazwę, rdzenie, pamięć, karty sieciowe i większy dysk. Linux z pakietem
  `qemu-guest-agent` (Debian, Ubuntu) dostaje przy pierwszym starcie własną nazwę
  komputera i klucze SSH.
- **Import dysków z innych programów:** z pliku VDI, VMDK, VHD, VHDX, qcow2 albo
  surowego obrazu powstaje nowa maszyna. Plik źródłowy zostaje bez zmian.
- **Eksport do plików:** dyski i ustawienia maszyny w jednym katalogu, do kopii
  zapasowej albo przeniesienia na inny komputer; „Importuj” wczytuje go z powrotem.
- **Start razem z komputerem:** wybrana maszyna włącza się sama, także gdy Kvimo
  jest zamknięte (Ustawienia → Ogólne).
- Start, wstrzymanie, restart i wyłączenie (także wymuszone) z paska przycisków,
  usuwanie z pytaniem, czy skasować dysk. Te same akcje są w menu pod prawym
  przyciskiem myszy na liście maszyn. Przed wymuszeniem Kvimo pyta, bo
  niezapisana praca w maszynie przepada.
- **TPM 2.0 i Secure Boot** do wyboru także dla maszyn z Linuksem (Windows ma
  oba zawsze). TPM można też dodać do istniejącej maszyny.
- Znak systemu przy każdej maszynie na liście. Kvimo rozpoznaje system po płycie
  i od agenta w maszynie; można go też wybrać (Ustawienia → Ogólne).
- Szukanie nad listą maszyn (Ctrl+F) i **notatka** przy każdej maszynie, na
  przykład do czego służy (Ustawienia → Ogólne).
- Ekran maszyny w osobnym oknie (virt-viewer) z podpowiedzią, jak wrócić myszą
  i klawiaturą do swojego komputera, i opisem przycisków na pasku tego okna
  (zawsze pod ręką w menu „⋯” → „Pomoc: okno ekranu”).
- Snapshoty: zapisanie stanu maszyny i powrót do niego, także dla działającej
  maszyny z UEFI.

![Okno ustawień maszyny](docs/screenshots/ustawienia-maszyny.png)

### Grafika 3D dla Linuksa

Strona „Ekran” w ustawieniach maszyny włącza akcelerację OpenGL (VirGL): system
w maszynie rysuje pulpit i programy 3D na karcie graficznej komputera, a komputer
dalej normalnie z niej korzysta. Kvimo samo sprawdza, czy komputer to obsługuje,
i mówi, czego brakuje. Przy włączonym 3D nie ma podglądu ekranu w Kvimo
i snapshotu działającej maszyny (ograniczenie QEMU), co program pokazuje wprost.
Vulkan (Venus) czeka, aż libvirt zacznie go obsługiwać.

### Mój komputer

Ikona „Mój komputer” (po prawej w górnym pasku, obok stanu połączenia) sprawdza, co potrafi ten komputer:
wirtualizację w procesorze, IOMMU, karty graficzne (która wyświetla pulpit,
czy jest w osobnej grupie IOMMU), akcelerację 3D dla Linuksa i podział karty
Intel (SR-IOV). Odpowiada prostym TAK albo NIE z wyjaśnieniem, co włączyć.
Samo sprawdzenie niczego w systemie nie zmienia.

### Karta graficzna dla maszyny

Komputer z dwiema kartami graficznymi może oddać jedną z nich maszynie na
wyłączność. „Mój komputer” przygotowuje kartę: pokazuje zmiany w systemie, pyta
o hasło, robi kopię zapasową i umie wszystko cofnąć. Po ponownym uruchomieniu
komputera kartę oddaje się w ustawieniach maszyny. Sprawdzone na kartach NVIDIA
z Debianem i Windows 11 w maszynie. Krok po kroku: [karta graficzna dla maszyny](docs/help/karta_graficzna_PL.md).

Płynniejszy obraz Windows daje „Otwórz przez RDP” w menu maszyny. Kvimo znajduje adres
maszyny i otwiera KRDC, Remminę albo FreeRDP (potrzebny Windows Pro i konto z hasłem).

### Programy z Windows w Linuksie

Zakładka „Programy” pokazuje programy zainstalowane w Windows. Każdy można otworzyć w osobnym
oknie albo dodać do menu Linuksa. Skrót sam włącza maszynę, a hasło leży w portfelu systemu.
Krok po kroku: [programy z Windows w Linuksie](docs/help/programy_windows_PL.md).

![Programy z Windows w Kvimo](docs/screenshots/programy-windows.png)

### Kreator nowej maszyny

Linux, Windows 10 i Windows 11. Program sam proponuje zasoby dopasowane do
komputera. Suwaki pokazują, co jest bezpieczne, przy czym komputer może zwolnić,
a co musi zostać dla niego. Windows 11 dostaje automatycznie UEFI z Secure Boot
i moduł TPM 2.0. Instalator Windows startuje z płyty sam: Kvimo naciska za Ciebie
klawisz „Press any key to boot from CD or DVD”.

### Obrazy płyt

Biblioteka obrazów ISO wspólna dla wszystkich maszyn (przycisk „Obrazy płyt”).
Dodany obraz jest wgrywany do magazynu maszyn, bo maszyny nie mają dostępu do
katalogu domowego; usunąć można obraz, którego nie używa żadna maszyna.
„Pobierz system…” (także w kreatorze) pobiera aktualny obraz Debiana, Ubuntu,
Fedory albo Linux Mint prosto od twórców i sprawdza jego sumę kontrolną.
W panelu maszyny karta „Napędy CD/DVD”: zmiana i wysunięcie płyty (także na
włączonej maszynie), dodanie i usunięcie napędu.

![Kreator nowej maszyny: zasoby](docs/screenshots/kreator-zasoby.png)

### Współpraca z komputerem

- **Urządzenia USB:** pendrive, kamera czy programator podpinasz do maszyny
  jednym przełącznikiem. Reguła „zawsze do tej maszyny” podpina urządzenie samo.
- **Wspólne foldery:** katalog z komputera widoczny w maszynie (virtiofs).
- **Wspólny schowek i dopasowanie rozdzielczości** do rozmiaru okna. Program
  mówi, co doinstalować w maszynie, jeśli coś nie działa.

![Podpowiedź przed otwarciem ekranu maszyny](docs/screenshots/ekran-podpowiedz.png)

### Terminal

Konsola szeregowa w zakładce okna programu. Działa nawet bez sieci w maszynie,
więc pomaga, gdy system w maszynie nie wstaje albo nie ma internetu.

### Sieć

Trzy rodzaje połączenia do wyboru jednym kliknięciem:

- **Jak przez router (NAT):** maszyna ma internet przez komputer. Działa zawsze, także na Wi-Fi.
- **Jak zwykła karta:** maszyna dostaje adres z domowego routera. Jest wariant
  szybki, bez zmian w systemie, i pełny most przez NetworkManager, z podglądem
  zmian i cofaniem jednym przyciskiem.
- **Sieć wewnętrzna:** maszyny widzą siebie i komputer, bez internetu.

Do tego tworzenie i usuwanie własnych sieci wirtualnych.

![Sieć w ustawieniach maszyny](docs/screenshots/siec.png)

### Wygoda

- **Zasobnik systemowy:** zamknięcie okna chowa Kvimo do zasobnika, a maszyny
  działają dalej. Ikona pokazuje okno, a jej menu uruchamia i wyłącza maszyny,
  otwiera ich ekran i ma „Zakończ” (także Ctrl+Q).
- **Ustawienia:** chowanie do zasobnika i podpowiedź przed otwarciem ekranu
  można wyłączyć w oknie „Ustawienia”.
- **Motyw:** jasny, ciemny albo taki jak w systemie; zmiana działa od razu.
- **Język:** polski i angielski. Domyślnie jak w systemie; inny można wybrać
  w oknie „Ustawienia” (zadziała po ponownym uruchomieniu).

## Co jeszcze będzie

| Etap | Co | Stan |
| --- | --- | --- |
| 0 | Szkielet programu, połączenie z libvirt | gotowe |
| 1 | Lista maszyn, kreator, ekran, snapshoty | gotowe |
| 2 | USB, wspólne foldery, schowek, terminal, sieci | gotowe |
| 3 | Akceleracja grafiki 3D dla maszyn z Linuksem (virtio-gpu) | OpenGL gotowe, Vulkan czeka na libvirt |
| 4 | Sprawdzanie sprzętu i oddanie maszynie karty graficznej (VFIO, Intel SR-IOV) | sprawdzanie sprzętu i oddanie karty gotowe, SR-IOV w planach |
| 5 | Paczka `.deb`, potem RPM, AUR i Flatpak | `.deb` dla Debiana 13 gotowa, reszta w planach |

Później, między innymi: import maszyn z Proxmoxa i kopie zapasowe na Proxmox
Backup Server.

## Zasady

- **Program nigdy nie zmienia ustawień systemu po cichu.** Przy pierwszej maszynie
  proponuje założenie magazynu dysków w `/var/lib/libvirt/images` i włączenie
  sieci wirtualnej `default`, a robi to dopiero po kliknięciu „Utwórz maszynę”,
  z listą zmian w podsumowaniu.
- **Most sieciowy** tworzy przez NetworkManager dopiero po pokazaniu dokładnych
  poleceń. Kopia ustawień połączenia trafia do `~/.config/kvimo/kopie/`,
  a „Usuń most…” przywraca poprzednie połączenie.
- **Nie potrzebuje uprawnień administratora.** Wystarczy konto w grupie `libvirt`.
  Przy pierwszym uruchomieniu Kvimo sprawdza to i proponuje dodanie konta do grupy:
  pokazuje dokładne polecenie, zapisuje kopię `/etc/group` w `~/.config/kvimo/kopie/`
  i wykonuje zmianę przez polkit dopiero po Twojej zgodzie.
- **Pliki dysków** usuwa tylko wtedy, gdy wyraźnie zaznaczysz to przy usuwaniu maszyny.

## Instalacja (Debian 13)

### Z repozytorium (polecane)

```bash
curl -fsSLo /tmp/cyryllo-archive-keyring.deb https://deb.cyryllo.pl/cyryllo-archive-keyring.deb
sudo apt install /tmp/cyryllo-archive-keyring.deb
sudo apt update && sudo apt install kvimo
```

Kolejne wersje przychodzą ze zwykłą aktualizacją systemu. Pozostałe programy: https://deb.cyryllo.pl

### Z pobranej paczki .deb

Gotowa paczka jest też w [wydaniach na GitHubie](https://github.com/cyryllo/kvimo/releases/latest):

```bash
sudo apt install ./kvimo_0.9.2_all.deb   # dociąga libvirt, QEMU, OVMF, virt-viewer...
```

Kvimo pojawi się w menu programów (kategoria System). Przy pierwszym uruchomieniu
sprawdzi, czy Twoje konto jest w grupie `libvirt`, i zaproponuje dodanie go.

Paczkę można też zbudować samemu z kodu:

```bash
sudo apt install debhelper dh-python pybuild-plugin-pyproject python3-all \
  python3-setuptools git
git clone https://github.com/cyryllo/kvimo.git
cd kvimo
./tools/build-deb.sh                       # wynik: dist/kvimo_<wersja>_all.deb
sudo apt install ./dist/kvimo_*_all.deb
```

### Z kodu źródłowego

Dla programistów i do próbowania najnowszych zmian przed wydaniem.

```bash
sudo apt install qemu-system-x86 libvirt-daemon-system libvirt-clients \
  python3-libvirt python3-pyqt6 python3-pyte virt-viewer ovmf swtpm virtiofsd \
  qemu-system-modules-opengl python3-pytest python3-venv git
sudo usermod -aG libvirt $USER   # potem wyloguj się i zaloguj ponownie
```

Sprawdzenie, że libvirt odpowiada bez sudo:

```bash
virsh -c qemu:///system list --all
```

Pobranie i uruchomienie:

```bash
git clone https://github.com/cyryllo/kvimo.git
cd kvimo
# --system-site-packages: środowisko widzi python3-libvirt i PyQt6 z apt
python3 -m venv --system-site-packages .venv
. .venv/bin/activate
pip install -e '.[dev]'

python -m kvimo                        # Twoje maszyny (qemu:///system)
python -m kvimo --uri test:///default  # sterownik testowy, bez prawdziwych maszyn
python -m kvimo --debug                # szczegółowy log
```

### Sterowniki dla Windows

Dla maszyn z Windows warto pobrać płytę ze sterownikami
[virtio-win.iso](https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/stable-virtio/virtio-win.iso)
do `~/Pobrane`. Kreator znajdzie ją sam i doda do biblioteki obrazów płyt.

## Dla programistów

Python 3 i PyQt6, a maszynami steruje libvirt-python. Kod dzieli się na trzy części:

- `src/kvimo/core/`: cała rozmowa z libvirt (maszyny, snapshoty, sieci, USB...),
- `src/kvimo/hw/`: odczyt informacji o komputerze (firmware UEFI, sieć hosta,
  możliwości QEMU, procesor, IOMMU i karty graficzne) i ich ocena (`report.py`),
- `src/kvimo/ui/`: okna. Nie wołają libvirt bezpośrednio, tylko funkcje z `core`,
  zawsze w wątku tła (`ui/tasks.py`). Okno główne (`ui/main_window.py`) składa się
  z części w `ui/window/`: akcje na maszynie, sieć, urządzenia (USB, napędy,
  foldery, terminal, schowek), grafika 3D, snapshoty, zasobnik i ustawienia.
- `src/kvimo/templates/`: szablony XML maszyn (Linux, Windows).
- `tools/`: narzędzia programisty (tłumaczenia, budowanie paczki `.deb` i strony,
  zrzuty do README: `tools/readme_shots.py pl|en`).
- `site/`: strona projektu (GitHub Pages), po angielsku i po polsku.

Plan budowy i projekt interfejsu są w [`docs/`](docs/), a lista rzeczy do
sprawdzenia ręcznie w [`docs/do-przetestowania.md`](docs/do-przetestowania.md).

### Testy i sprawdzanie kodu

```bash
pytest
python -m pyflakes src tests   # nieużywane importy, niezdefiniowane nazwy
```

Testy z libvirt używają sterownika `test:///default` (bez prawdziwych maszyn
i plików) i są pomijane, gdy biblioteki `libvirt` nie ma. Test XML maszyn
korzysta z `virt-xml-validate` (pakiet libvirt-clients).

### Tłumaczenia

Teksty w kodzie są po polsku i idą przez mechanizm tłumaczeń Qt. Angielski jest
w `src/kvimo/i18n/kvimo_en.ts` (źródło, można edytować w Qt Linguist)
i `kvimo_en.qm` (skompilowany). Po angielsku: `LANGUAGE=en python -m kvimo`.

Po dodaniu albo zmianie tekstów w interfejsie:

```bash
python tools/i18n.py update    # dopisuje nowe teksty do .ts
# przetłumacz wpisy oznaczone type="unfinished"
python tools/i18n.py release   # kompiluje .qm (pakiet qt6-l10n-tools)
```

Test `tests/test_i18n.py` nie przejdzie, gdy jakiś tekst nie ma tłumaczenia
albo `.qm` jest starszy niż `.ts`.

## Wsparcie projektu

Kvimo jest darmowy i otwarty, i taki zostanie. Jeśli Ci się przydaje, możesz
postawić mi kawę. Wpłaty pomagają opłacić serwery i domeny oraz kupić sprzęt
do testów.

[![Postaw mi kawę](https://img.shields.io/badge/Postaw_mi_kaw%C4%99-buycoffee.to-F2A33A?style=for-the-badge)](https://buycoffee.to/cyryllo)

Link: https://buycoffee.to/cyryllo

## Licencja

GPL v3 lub nowsza (wymóg PyQt6). Zobacz [LICENSE](LICENSE).
