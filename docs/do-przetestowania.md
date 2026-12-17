# Do przetestowania ręcznie

Rzeczy, które działają w testach automatycznych i na maszynach próbnych, ale
nie zostały jeszcze sprawdzone na prawdziwym systemie w maszynie. Po
sprawdzeniu zaznacz `[x]` i dopisz datę albo uwagi.

## Już sprawdzone

- [x] Instalacja Windows 11 z kreatora (Kvimo samo naciska klawisz „Press any key
      to boot from CD or DVD”), sterowniki z płyty virtio-win (17.12.2026)
- [x] Wspólny schowek Windows 11: kopiowanie tekstu w obie strony (17.12.2026)
- [x] Agent QEMU w Windows: adres IP maszyny widoczny w Kvimo (17.12.2026)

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
- [ ] **Linux**: `sudo mount -t virtiofs <nazwa> /mnt/<nazwa>` (polecenie pokazuje
      zakładka „Foldery”), zapis w obie strony, wpis w `/etc/fstab`.
- [ ] Dodanie i usunięcie folderu na działającej maszynie (na żywo).

## USB

- [ ] Pendrive: przełącznik w zakładce „USB” na działającej maszynie, pendrive
      widoczny w maszynie, po odpięciu wraca na komputer.
- [ ] Reguła „Zawsze do tej maszyny”: pendrive podpina się sam przy starcie
      maszyny i po włożeniu do komputera.

## Pliki

- [ ] Przeciągnięcie pliku z menedżera plików na okno ekranu maszyny (virt-viewer,
      agent SPICE): plik pojawia się w Windows.

## Terminal

- [ ] Linux: konsola szeregowa, pisanie w niej (po
      `sudo systemctl enable --now serial-getty@ttyS0.service` w maszynie).
- [ ] SSH do maszyny z zakładki „Terminal” (Linux z serwerem SSH, Windows
      z OpenSSH Server).

## Sieć

- [ ] Tryb „Jak zwykła karta”, wariant szybki: maszyna dostaje adres z domowego
      routera.
- [ ] Pełny most (zmienia połączenie komputera na kilka sekund): utworzenie,
      maszyna widoczna w sieci domowej i z tego komputera, „Usuń most…”
      przywraca poprzednie połączenie. Kopia ustawień w `~/.config/kvimo/kopie/`.
- [ ] Sieć wewnętrzna z dwiema maszynami: widzą się nawzajem, nie mają internetu.

## Snapshoty

- [ ] Snapshot działającego Windows 11 (UEFI + TPM), przywrócenie, usunięcie.
