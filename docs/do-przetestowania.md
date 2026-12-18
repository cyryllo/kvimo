# Do przetestowania ręcznie

Rzeczy, które działają w testach automatycznych i na maszynach próbnych, ale
nie zostały jeszcze sprawdzone na prawdziwym systemie w maszynie. Po
sprawdzeniu zaznacz `[x]` i dopisz datę albo uwagi.

## Już sprawdzone

- [x] Instalacja Windows 11 z kreatora (Kvimo samo naciska klawisz „Press any key
      to boot from CD or DVD”), sterowniki z płyty virtio-win (17.12.2026)
- [x] Wspólny schowek Windows 11: kopiowanie tekstu w obie strony (17.12.2026)
- [x] Agent QEMU w Windows: adres IP maszyny widoczny w Kvimo (17.12.2026)
- [x] Próba automatyczna na Debianie 13 (obraz chmurowy, 2 maszyny z szablonu Kvimo,
      21 sprawdzeń przez funkcje Kvimo, 17.12.2026): wspólny folder w Linuksie
      (zapis w obie strony, tylko do odczytu, dodanie i usunięcie na żywo), konsola
      szeregowa (logowanie i polecenie), SSH w pseudoterminalu (z rozmiarem okna),
      sieć wewnętrzna z dwiema maszynami (widzą się i komputer, bez internetu),
      adres IP z DHCP i z agenta QEMU, snapshot działającej maszyny z systemem

## Wspólne foldery

- [ ] **Windows 11**: folder z Kvimo widoczny jako dysk w Eksploratorze
  1. W Windows zainstaluj WinFsp (https://winfsp.dev).
  2. W Kvimo: zakładka „Foldery” → „Dodaj folder”. Jeśli Kvimo napisze, że
     zadziała po ponownym uruchomieniu, wyłącz i włącz maszynę.
  3. W Windows: `services.msc` → „VirtIO-FS Service” → Typ uruchomienia:
     Automatyczny → Uruchom. Sprawdzenie: `sc query VirtioFsSvc`.
     Gdy usługi nie ma: z płyty virtio-win zainstaluj `virtio-win-gt-x64.msi`
     ze składnikiem VirtIO-FS.
  4. Folder powinien pojawić się jako nowy dysk (zwykle Z:). Sprawdź zapis
     w obie strony i tryb „tylko do odczytu”.
- [x] **Linux**: montowanie, zapis w obie strony, tylko do odczytu (próba automatyczna).
- [ ] Linux: wpis w `/etc/fstab` (montowanie przy starcie).
- [x] Dodanie i usunięcie folderu na działającej maszynie (na żywo, próba automatyczna).

## USB

- [ ] Pendrive: przełącznik w zakładce „USB” na działającej maszynie, pendrive
      widoczny w maszynie, po odpięciu wraca na komputer.
- [ ] Reguła „Zawsze do tej maszyny”: pendrive podpina się sam przy starcie
      maszyny i po włożeniu do komputera.

## Pliki

- [ ] Przeciągnięcie pliku z menedżera plików na okno ekranu maszyny (virt-viewer,
      agent SPICE): plik pojawia się w Windows.

## Terminal

- [x] Linux: konsola szeregowa, logowanie i polecenia (próba automatyczna; Debian
      z obrazu chmurowego ma konsolę włączoną).
- [x] Sesja SSH w pseudoterminalu (próba automatyczna).
- [ ] Zakładka „Terminal” w oknie: SSH z hasłem i pytaniem o klucz hosta, Windows
      z OpenSSH Server.

## Sieć

- [ ] Tryb „Jak zwykła karta”, wariant szybki: maszyna dostaje adres z domowego
      routera.
- [ ] Pełny most (zmienia połączenie komputera na kilka sekund): utworzenie,
      maszyna widoczna w sieci domowej i z tego komputera, „Usuń most…”
      przywraca poprzednie połączenie. Kopia ustawień w `~/.config/kvimo/kopie/`.
- [x] Sieć wewnętrzna z dwiema maszynami: widzą się nawzajem i komputer, nie mają
      internetu (próba automatyczna).

## Obrazy płyt i napędy CD/DVD

- [x] Biblioteka: wgranie obrazu, informacja o użyciu, odmowa usunięcia używanego,
      usunięcie nieużywanego; napęd: zmiana i wysunięcie płyty na żywo, dodanie
      i usunięcie napędu (próba na QEMU 10.0 na obrazie testowym, 17.12.2026).
- [ ] Okno „Obrazy płyt”: dodanie dużego ISO z paskiem postępu i przerwanie.
- [ ] Zmiana płyty w działającym Windows (np. włożenie virtio-win po instalacji).

## Grafika 3D (OpenGL)

- [x] Próba automatyczna na Debianie 13 z obrazu chmurowego (18.12.2026): po
      włączeniu OpenGL w Kvimo `eglinfo` w maszynie pokazuje `virgl (AMD Radeon
      Graphics…)`; przełączanie trybu w oknie w obie strony; komunikat przy
      snapshocie działającej maszyny; snapshot wyłączonej maszyny działa.
- [ ] **Debian z pulpitem** (GNOME albo KDE). Częściowo sprawdzone 18.12.2026 na
      maszynie testowej z KDE Plasma: `glxinfo -B` pokazuje `virgl (AMD Radeon…)`,
      glxgears bez synchronizacji ok. 500–1800 klatek/s, rozdzielczość dopasowuje
      się do okna. Zostaje ocena płynności pulpitu i gra 3D.
  1. Wyłącz maszynę. W przeglądzie karta „Grafika” → „Zmień tryb” → „OpenGL (VirGL)” → Zapisz.
  2. Uruchom maszynę i kliknij „Otwórz ekran”.
  3. W maszynie: `glxinfo -B` (pakiet mesa-utils) pokazuje `virgl`, a nie `llvmpipe`.
  4. Pulpit ma działać płynnie (przesuwanie okien, animacje). Prosta gra 3D, np.
     `sudo apt install supertuxkart`.
- [x] Okno ekranu przy OpenGL: pulpit KDE Plasma (Wayland) i glxgears rysują się
      bez zakłóceń; KWin składa obraz przez OpenGL na `virgl (AMD Radeon…)`
      (maszyna testowa, 18.12.2026).
- [ ] Okno ekranu przy OpenGL: pełny ekran (Shift+F11), dopasowanie rozdzielczości
      do okna, schowek.
- [ ] Po powrocie do trybu „Zwykła” wraca podgląd ekranu i snapshot działającej maszyny.

## Snapshoty

- [x] Snapshot działającego Linuksa z systemem: przywrócenie cofa zmianę (próba
      automatyczna).
- [ ] Snapshot działającego Windows 11 (UEFI + TPM), przywrócenie, usunięcie.
