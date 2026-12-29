# Karta graficzna dla maszyny

Maszyna może dostać całą kartę graficzną na wyłączność, np. do gier w Windows albo do
obliczeń (CUDA, modele językowe). Komputer jej wtedy nie używa.

## Kiedy to działa

- Komputer ma **dwie karty**: jedna wyświetla pulpit i zostaje komputerowi, druga idzie do maszyny.
- Druga karta ma **osobną grupę IOMMU** (może w niej być jej dźwięk HDMI i port PCIe).
- IOMMU jest włączone (VT-d u Intela, AMD-Vi u AMD w BIOS/UEFI).
- System: Debian albo Ubuntu (initramfs-tools).
- Do oddawanej karty **nie jest podłączony monitor** w chwili przygotowania. Kabel podłącz
  do niej dopiero po przygotowaniu i restarcie: wtedy pokaże obraz maszyny.

Wszystko to sprawdza okno **„Mój komputer”** (ikona po prawej u góry).

## Krok po kroku

1. „Mój komputer” → **„Przygotuj kartę…”**. Kvimo pokazuje, co zmieni w systemie,
   i pyta o hasło administratora. Najpierw robi kopię zmienianych plików w
   `/var/lib/kvimo/kopie/<data-godzina>/`.
2. **Uruchom komputer ponownie.** Od tej chwili komputer nie używa tej karty.
3. Ustawienia maszyny → **Karta graficzna** → **„Oddaj kartę tej maszynie”** (maszyna wyłączona).
4. Uruchom maszynę i zainstaluj w niej zwykły sterownik karty (NVIDIA, AMD).

## Windows w oknie Kvimo

Bez kabla od karty do monitora obraz maszyny zostaje w oknie Kvimo.

- **Rozdzielczość nie dopasowuje się do okna:** Ustawienia maszyny → Ekran → „Zmień kartę ekranu
  na virtio…”. Okno pokazuje, co najpierw zainstalować w Windows.
- **Program nie używa karty:** w Windows Ustawienia → System → Ekran → Grafika dodaj program
  i wybierz „Wysoka wydajność”. Bez tego np. Edge rysuje bez karty.
- **Gry i animacje 3D w oknie nie są płynne.** Do gier podłącz monitor do oddanej karty.

## Laptop

Karta NVIDIA w laptopie zwykle **nie ma wyjścia na monitor**. Maszyna jej użyje do obliczeń
i 3D, ale obraz maszyny zostaje w oknie Kvimo. Karta jest cały czas włączona, więc laptop
zużywa więcej prądu z baterii.

## Cofnięcie

„Mój komputer” → **„Cofnij przygotowanie karty…”**, potem restart. Kvimo usuwa tylko to,
co samo dodało: plik `/etc/modprobe.d/kvimo-vfio.conf` i linię `vfio_pci  # Kvimo`
w `/etc/initramfs-tools/modules`. Maszyny, które mają kartę, nie wystartują, dopóki nie
zabierzesz im jej w ustawieniach.

## Co zmienia Kvimo (dla dociekliwych)

```
/etc/modprobe.d/kvimo-vfio.conf:
options vfio-pci ids=<identyfikatory karty> disable_idle_d3=1
softdep <sterownik karty> pre: vfio-pci
/etc/initramfs-tools/modules: vfio_pci  # Kvimo
update-initramfs -u
```

`vfio-pci` przejmuje kartę przy starcie systemu, zanim zrobi to jej zwykły sterownik.
`disable_idle_d3=1` nie pozwala karcie zasnąć, gdy nie pracuje (karty w laptopach
potrafią się wtedy nie obudzić). Odpinanie karty w trakcie pracy komputera nie jest
używane, bo przy sterowniku NVIDIA potrafi zawiesić libvirt.
