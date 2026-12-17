# Kvimo

Okienkowy menedżer maszyn wirtualnych dla Linuksa, wygodny jak VirtualBox,
oparty na KVM/QEMU i libvirt. Na start: Debian 13.

Stan: **etap 2**.

- Etap 1: lista maszyn ze stanem na żywo i miniaturą ekranu, start, wstrzymanie,
  wyłączenie, usuwanie (z pytaniem o dyski), ekran maszyny w virt-viewer,
  snapshoty (także działającej maszyny z UEFI) i kreator nowej maszyny dla
  Linuksa, Windows 10 i Windows 11 (UEFI, Secure Boot, TPM 2.0).
- Etap 2: urządzenia USB jednym kliknięciem i reguły „zawsze do tej maszyny”,
  wspólne foldery (virtiofs), wspólny schowek i dopasowanie rozdzielczości,
  zakładka Terminal (konsola szeregowa i SSH), sieci: jak przez router (NAT),
  jak zwykła karta (szybko albo pełny most przez NetworkManager) i sieci
  wewnętrzne, płyta virtio-win w kreatorze Windows.

Program niczego nie zmienia w systemie bez pytania. Przy pierwszej maszynie
zaproponuje założenie magazynu dysków w `/var/lib/libvirt/images` i włączenie
sieci wirtualnej `default` (NAT), a zrobi to dopiero po kliknięciu
„Utwórz maszynę”. Pełny most sieciowy tworzy przez NetworkManager dopiero po
pokazaniu dokładnych poleceń; kopia ustawień połączenia trafia do
`~/.config/kvimo/kopie/`, a „Usuń most…” przywraca poprzednie połączenie.

## Instalacja na Debianie 13

```bash
sudo apt install qemu-system-x86 libvirt-daemon-system libvirt-clients \
  python3-libvirt python3-pyqt6 python3-pyte virt-viewer ovmf swtpm virtiofsd \
  python3-pytest python3-venv git
sudo usermod -aG libvirt $USER   # potem wyloguj się i zaloguj ponownie
```

Sprawdzenie, że libvirt odpowiada bez sudo:

```bash
virsh -c qemu:///system list --all
```

## Uruchomienie z kodu źródłowego

```bash
# --system-site-packages: venv widzi python3-libvirt i PyQt6 z apt
python3 -m venv --system-site-packages .venv
. .venv/bin/activate
pip install -e '.[dev]'

python -m kvimo                        # qemu:///system
python -m kvimo --uri test:///default  # sterownik testowy, bez prawdziwych maszyn
python -m kvimo --debug                # szczegółowy log
```

Pliki ISO z katalogu domowego (np. `~/Pobrane`) kreator kopiuje do magazynu
maszyn, bo usługa maszyn nie ma dostępu do katalogu domowego z prawami 700.

## Testy

```bash
pytest
```

Testy z prawdziwym libvirt używają sterownika `test:///default` (bez prawdziwych
maszyn i plików) i są pomijane, gdy biblioteki `libvirt` nie ma. Test XML maszyn
korzysta z `virt-xml-validate` (pakiet libvirt-clients).

## Tłumaczenia

Teksty w kodzie są po polsku i idą przez mechanizm tłumaczeń Qt. Angielski jest
w `src/kvimo/i18n/kvimo_en.ts` (źródło, można edytować w Qt Linguist)
i `kvimo_en.qm` (skompilowany). Program wybiera język systemu; po angielsku:
`LANGUAGE=en python -m kvimo`.

Po dodaniu albo zmianie tekstów w interfejsie:

```bash
python tools/i18n.py update    # dopisuje nowe teksty do .ts
# przetłumacz wpisy oznaczone type="unfinished"
python tools/i18n.py release   # kompiluje .qm (pakiet qt6-l10n-tools)
```

Test `tests/test_i18n.py` nie przejdzie, gdy jakiś tekst nie ma tłumaczenia
albo `.qm` jest starszy niż `.ts`.

## Licencja

GPL v3 lub nowsza (wymóg PyQt6). Zobacz [LICENSE](LICENSE).
