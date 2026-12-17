# Kvimo

Okienkowy menedżer maszyn wirtualnych dla Linuksa, wygodny jak VirtualBox,
oparty na KVM/QEMU i libvirt. Na start: Debian 13.

Stan: **etap 1**. Lista maszyn ze stanem na żywo i miniaturą ekranu, start,
wstrzymanie, wyłączenie, usuwanie (z pytaniem o dyski), ekran maszyny
w virt-viewer, snapshoty (także działającej maszyny z UEFI) i kreator nowej
maszyny dla Linuksa, Windows 10 i Windows 11 (UEFI, Secure Boot, TPM 2.0).

Program niczego nie zmienia w systemie bez pytania. Przy pierwszej maszynie
zaproponuje założenie magazynu dysków w `/var/lib/libvirt/images` i włączenie
sieci wirtualnej `default` (NAT), a zrobi to dopiero po kliknięciu
„Utwórz maszynę”.

## Instalacja na Debianie 13

```bash
sudo apt install qemu-system-x86 libvirt-daemon-system libvirt-clients \
  python3-libvirt python3-pyqt6 virt-viewer ovmf swtpm virtiofsd \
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

## Licencja

GPL v3 lub nowsza (wymóg PyQt6). Zobacz [LICENSE](LICENSE).
