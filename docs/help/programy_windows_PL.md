# Programy z Windows w Linuksie

[English](programy_windows.md)

Kvimo otwiera program zainstalowany w maszynie z Windows jak zwykłe okno na Twoim pulpicie.
Może też dodać go do menu Linuksa. Skrót sam włącza maszynę, jeśli jest wyłączona.

## Czego potrzebujesz

- **Windows Pro** w maszynie. Windows Home nie przyjmuje połączeń.
- **Agenta QEMU** w Windows: zainstaluj `virtio-win-guest-tools.exe` z płyty virtio-win.
- **Sieci „Jak przez router (NAT)”** w ustawieniach maszyny.
- Na komputerze: `sudo apt install freerdp3-x11 libsecret-tools`. Przy instalacji Kvimo przez apt
  zwykle są już dodane.

## Pierwsze użycie

1. Uruchom maszynę i otwórz zakładkę **„Programy”**.
2. Wybierz konto Windows:
   - **„Przygotuj Windows”**: Kvimo zakłada osobne konto `kvimo` bez praw administratora. Hasło
     losuje samo i trzyma w portfelu systemu (KWallet albo GNOME Keyring).
   - **„Mam już konto w Windows”**: wpisz nazwę i hasło swojego konta lokalnego, np. w maszynie
     z importu. Kvimo nie zmienia tego hasła. Sam PIN nie wystarczy, a konta Microsoft (e-mail)
     nie są jeszcze obsługiwane.
3. Przy programie kliknij **„Otwórz”** albo **„Dodaj do menu”**.

Gdy zalogujesz się na swoje konto sam, zobaczysz zwykły pulpit. Program zamiast pulpitu otwiera
się tylko wtedy, gdy poprosi o to Kvimo.

## Pliki z Linuksa

W ustawieniach Kvimo zaznacz **„Folder widoczny w Windows”** i wybierz folder. W programach pojawi się
jako dysk „Linux” w „Ten komputer”. Windows może w nim zmieniać i usuwać pliki, więc wybierz tylko to,
czego potrzebujesz.

## Co warto wiedzieć

- **Naraz działa jeden program**, a Windows wpuszcza jedną osobę. Gdy ktoś jest zalogowany na
  pulpicie Windows, najpierw się tam wyloguj.
- **Okno ma dwie ramki**, z Linuksa i z Windows. Minimalizuj ramką z Linuksa.
- **Osobne konto ma własne pliki i ustawienia.** Programy zainstalowane tylko dla innego konta
  i programy ze Sklepu Microsoft nie pojawiają się na liście.
- **Program, który uruchamia inny i sam się kończy**, zamknie okno za wcześnie. Dodaj wtedy
  ten właściwy, jeśli jest na liście.
- **„Cofnij przygotowanie”** przywraca ustawienia Windows, usuwa skróty i zapisane hasło. Konto
  `kvimo` zostaje wyłączone, ale nie usunięte, bo mogą na nim być Twoje pliki.
