# Kvimo

Okienkowy menedżer maszyn wirtualnych dla Linuksa, wygodny jak VirtualBox,
oparty na KVM/QEMU i libvirt. Na start: Debian 13.

Stan: **etap 0**. Okno łączy się z libvirt i pokazuje stan połączenia.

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

## Testy

```bash
pytest
```

Testy z prawdziwym libvirt używają sterownika `test:///default` i są pomijane,
gdy biblioteki `libvirt` nie ma (np. na innym systemie niż Linux).

## Licencja

GPL v3 lub nowsza (wymóg PyQt6). Zobacz [LICENSE](LICENSE).
