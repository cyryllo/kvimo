# Przeniesienie maszyny z Proxmoxa do Kvimo

**English:** [proxmox.md](proxmox.md)

Ten opis mówi, jak przygotować maszynę na Proxmoxie i skopiować ją na komputer z Kvimo.
Import w samym Kvimo jest w planach. Kreator weźmie dwa pliki przygotowane według tego opisu:
ustawienia maszyny (`.conf`) i jej dysk (`.qcow2`).

W przykładach maszyna ma numer **100**. Wpisz numer swojej maszyny.

## Zanim zaczniesz

- Maszyna na Proxmoxie **zostaje nietknięta**. Nie usuwaj jej, dopóki kopia w Kvimo nie działa.
- **Nigdy nie uruchamiaj obu kopii naraz.** Mają ten sam adres MAC i ten sam identyfikator,
  więc w jednej sieci będą sobie przeszkadzać.
- Migawki (snapshoty) z Proxmoxa nie przechodzą. Kopiujemy tylko bieżący stan dysku.
- Potrzebujesz miejsca na kopię dysku: mniej więcej tyle, ile danych jest w maszynie
  (nie cały rozmiar dysku, bo puste miejsce się nie kopiuje).

## 1. Windows: przygotowanie w środku maszyny

Pomiń ten krok, jeśli maszyna ma Linuksa.

### BitLocker (szyfrowanie dysku)

Windows 11 często sam szyfruje dysk, gdy logujesz się kontem Microsoft. Klucz siedzi
w wirtualnym TPM Proxmoxa, a ten **nie przechodzi** do Kvimo. Bez przygotowania Windows
po przeniesieniu poprosi o klucz odzyskiwania.

Otwórz wiersz polecenia jako administrator i sprawdź:

```
manage-bde -status C:
```

Jeśli przy „Stan ochrony” (*Protection Status*) jest „Ochrona włączona”:

1. Zapisz klucz odzyskiwania w bezpiecznym miejscu, poza tą maszyną:
   ```
   manage-bde -protectors -get C:
   ```
   (48 cyfr przy „Hasło numeryczne”). Klucz jest też na stronie
   [aka.ms/myrecoverykey](https://aka.ms/myrecoverykey), jeśli używasz konta Microsoft.
2. Wstrzymaj ochronę do czasu przeniesienia:
   ```
   manage-bde -protectors -disable C: -RebootCount 0
   ```
   Dysk dalej jest zaszyfrowany, ale Windows uruchomi się bez nowego TPM.
   Po udanym starcie w Kvimo włączysz ochronę z powrotem (`manage-bde -protectors -enable C:`).

### Aktywacja

W Ustawieniach → System → Aktywacja sprawdź, czy licencja jest połączona z kontem Microsoft.
Kvimo przeniesie identyfikator maszyny z Proxmoxa, więc Windows powinien uznać ją za ten sam
komputer. Połączenie z kontem to zabezpieczenie na wypadek, gdyby jednak poprosił o aktywację.

### Pełne wyłączenie

Wyłącz Windows poleceniem (nie z menu Start, które przy szybkim uruchamianiu tylko usypia system):

```
shutdown /s /t 0
```

### Sterowniki i karta graficzna

Sterowniki VirtIO, zainstalowane na Proxmoxie, zostają w Windows i przydadzą się w Kvimo.
Jeśli maszyna ma oddaną kartę graficzną, niczego nie odinstalowuj. Po imporcie Windows
wystartuje ze zwykłym ekranem. Kartę możesz oddać mu ponownie, gdy będzie na komputerze z Kvimo.

## 2. Proxmox: ustawienia maszyny

Na serwerze Proxmox (konsola w panelu WWW: węzeł → Shell, albo `ssh root@serwer`):

```
qm list                              # numery i nazwy maszyn
qm config 100 > /root/vm-100.conf    # ustawienia maszyny do pliku
cat /root/vm-100.conf
```

Z tego pliku Kvimo odczyta procesory, pamięć, tryb UEFI/BIOS, typ dysku, kartę sieciową
z adresem MAC i identyfikator maszyny (`smbios1`).
Jeśli plik ma linie `cipassword` lub `sshkeys`, usuń je, zanim komuś go pokażesz.

Znajdź w nim dyski. To linie zaczynające się od `scsi`, `virtio`, `sata` lub `ide`,
**bez** `media=cdrom`, na przykład:

```
scsi0: local-lvm:vm-100-disk-1,discard=on,iothread=1,size=64G
```

Ważna jest część przed pierwszym przecinkiem: `local-lvm:vm-100-disk-1`.
Linii `efidisk0` (ustawienia UEFI) i `tpmstate0` (stan TPM) nie kopiujemy.
Kvimo założy je od nowa.

## 3. Proxmox: wyłączenie maszyny

Jeśli maszyna jeszcze działa:

```
qm shutdown 100
qm status 100                        # ma pokazać: status: stopped
```

## 4. Proxmox: kopia dysku do pliku

Sprawdź, gdzie jest miejsce (`df -h`). Zwykle `/var/lib/vz` albo podłączony dysk USB.
Potem zamień dysk na plik `.qcow2`:

```
qemu-img convert -p -O qcow2 "$(pvesm path local-lvm:vm-100-disk-1)" /var/lib/vz/vm-100-disk-1.qcow2
```

- `pvesm path` zamienia nazwę z pliku ustawień na ścieżkę na serwerze (LVM, ZFS albo katalog).
- Jeśli maszyna ma kilka dysków, powtórz polecenie dla każdego.
- Jeśli na LVM `qemu-img` zgłosi, że ścieżki nie ma (wolumen nieaktywny),
  włącz go: `lvchange -ay /dev/pve/vm-100-disk-1` i spróbuj ponownie.

Na koniec sprawdź kopię:

```
qemu-img check /var/lib/vz/vm-100-disk-1.qcow2
```

## 5. Przeniesienie plików na komputer z Kvimo

Na komputerze z Kvimo (nie na Proxmoxie):

```
mkdir -p ~/proxmox-import
rsync -ah --progress root@serwer:/root/vm-100.conf root@serwer:/var/lib/vz/vm-100-disk-1.qcow2 ~/proxmox-import/
```

Zamiast `rsync` możesz użyć `scp` albo dysku USB. Po skopiowaniu sprawdź plik jeszcze raz:

```
qemu-img info ~/proxmox-import/vm-100-disk-1.qcow2
```

Gdy import w Kvimo zadziała, plik `.qcow2` z serwera (`/var/lib/vz/…`) możesz usunąć.

## 6. Import w Kvimo

Kreator importu jest w planach. Wskażesz w nim plik `vm-100.conf`, a Kvimo:

- odczyta procesory, pamięć, UEFI/BIOS, typ dysku (np. SCSI z VirtIO), adres MAC i identyfikator maszyny;
- skopiuje dysk do magazynu dysków Kvimo;
- pominie oddane karty i urządzenia (`hostpci`, `usb`), bo wskazują na sprzęt serwera,
  i doda zwykły ekran;
- dla Windows 11 założy nowy TPM i nowe ustawienia UEFI z kluczami Microsoftu (Secure Boot).

Do tego czasu trzymaj oba pliki w `~/proxmox-import`.

## Po imporcie: na co uważać

- **Linux: zmiana nazwy karty sieciowej.** Na Proxmoxie karta zwykle nazywa się `ens18`,
  w Kvimo dostanie inną nazwę (np. `enp1s0`). Jeśli sieć była ustawiona ręcznie na tę nazwę,
  popraw ją w ustawieniach sieci systemu.
- **Windows: BitLocker.** Po udanym starcie włącz ochronę z powrotem:
  `manage-bde -protectors -enable C:`.
- **Windows: karta sieciowa** może pojawić się jako nowa. Ustawienia sieci (np. stały adres IP)
  trzeba wtedy wpisać ponownie.
