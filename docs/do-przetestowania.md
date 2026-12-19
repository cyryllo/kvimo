# Do przetestowania ręcznie

Rzeczy, które działają w testach automatycznych i na maszynach próbnych, ale
nie zostały jeszcze sprawdzone na prawdziwym systemie w maszynie. Sprawdzone
punkty usuwamy z listy (historia jest w gicie).

## Maszyna i ustawienia

- [ ] Zmiana nazwy: Ustawienia → Ogólne przy wyłączonej maszynie; nowa nazwa
      na liście i w panelu, snapshoty zostają.
- [ ] Zmiana procesora i pamięci: Ustawienia → System przy wyłączonej maszynie;
      po starcie system w maszynie widzi nowe wartości.
- [ ] „Restart” (prośba do systemu w maszynie) i „Więcej → Wymuś ponowne
      uruchomienie” na działającej maszynie z Linuksem i z Windows.
- [ ] Pierwsze uruchomienie po instalacji paczki na koncie spoza grupy `libvirt`:
      „Dodaj mnie do grupy libvirt…” (okno hasła polkit), potem „Uruchom Kvimo
      ponownie” łączy się bez wylogowania.

## Ekran

- [ ] Windows 11: Ustawienia → Ekran → „Zwiększ pamięć obrazu do 64 MB”; potem
      w Windows rozdzielczość monitora (np. 3440×1440) jest do wyboru, a pełny
      ekran ją ustawia.
- [ ] Pełny ekran (Shift+F11) maszyny bez 3D na pulpicie Wayland ze skalowaniem
      ułamkowym: maszyna dostaje rozdzielczość monitora.

## Wspólne foldery

- [ ] **Windows 11**: folder z Kvimo widoczny jako dysk w Eksploratorze
  1. W Windows zainstaluj WinFsp (https://winfsp.dev).
  2. W Kvimo: Ustawienia → Foldery wspólne → „Dodaj folder”. Jeśli Kvimo napisze,
     że zadziała po ponownym uruchomieniu, wyłącz i włącz maszynę.
  3. W Windows: z płyty virtio-win zainstaluj virtio-win-guest-tools, potem
     `services.msc` → „VirtIO-FS Service” → Typ uruchomienia: Automatyczny →
     Uruchom. Sprawdzenie: `sc query VirtioFsSvc`.
  4. Folder powinien pojawić się jako nowy dysk (zwykle Z:). Sprawdź zapis
     w obie strony i tryb „tylko do odczytu”.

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

## Dyski

- [ ] Ustawienia → Dyski i napędy → „Dodaj dysk” w działającej maszynie z Linuksem:
      dysk widać w maszynie od razu (np. w programie „Dyski”), komunikat podpowiada
      utworzenie partycji.
- [ ] „Powiększ…” przy dysku systemowym, potem powiększenie partycji w maszynie
      według podpowiedzi (Linux: Dyski / Menedżer partycji KDE / GParted).
- [ ] **Windows 11**: „Dodaj dysk” (SATA, widoczny po ponownym uruchomieniu)
      i „Powiększ…” dysku C:, potem „Zarządzanie dyskami” → „Rozszerz wolumin”.
      Za dyskiem C: bywa partycja odzyskiwania, która blokuje „Rozszerz wolumin”
      (program o tym uprzedza); sprawdź, jak to wygląda w Twoim Windows 11.

## Obrazy płyt i napędy CD/DVD

- [ ] Zmiana płyty w działającym Windows (np. włożenie virtio-win po instalacji).

## Grafika 3D (OpenGL)

- [ ] Okno ekranu przy OpenGL (od 0.5.0 przez egl-headless): pełny ekran
      (Shift+F11), dopasowanie rozdzielczości do okna, schowek.
- [ ] Po powrocie do trybu „Zwykła” wraca podgląd ekranu i snapshot działającej
      maszyny.

## Snapshoty

- [ ] Snapshot działającego Windows 11 (UEFI + TPM), przywrócenie, usunięcie.
