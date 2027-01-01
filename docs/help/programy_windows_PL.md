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

Programy z Windows zapisują pliki w **katalogu wymiany**:

- w Windows: „Ten komputer” → dysk **„Linux”** (albo adres `\\tsclient\Linux`),
- na Linuksie: domyślnie `~/Kvimo`, Kvimo zakłada go samo.

Plik zapisany na dysku „Linux” od razu jest na Linuksie.

Nad listą programów są przyciski: **„Otwórz katalog”**, **„Zmień…”** i **„Wyłącz”**. Zmiana działa od następnego
otwarcia programu. Windows może w tym katalogu zmieniać i usuwać pliki, więc nie wybieraj całego katalogu
domowego ani Pulpitu.

## FreeRDP albo KRDC

W **Ustawieniach** jest pole **„Programy z Windows otwiera”**:

- **FreeRDP** (domyślnie): okno z nazwą i ikoną programu.
- **KRDC**: okno z paskiem KRDC. Wybierz je, jeśli obraz we FreeRDP miga albo zostają w nim czarne pola.
  Potrzebne są pakiety: `sudo apt install krdc bubblewrap`. Na czas otwartego programu Kvimo zapisuje
  hasło w portfelu KDE, bo stamtąd bierze je KRDC. Przy pierwszym połączeniu KRDC może zapytać
  o certyfikat maszyny.

Jeśli nazwa konta Windows ma spacje albo polskie litery, program otworzy FreeRDP.

## Co warto wiedzieć

- **Kilka programów naraz działa w jednym oknie.** Gdy otworzysz drugi, pojawi się w oknie, które
  masz już otwarte, na wierzchu pierwszego. Żeby wrócić do pierwszego, kliknij jego skrót jeszcze raz.
  Okno zamyka się razem z ostatnim programem.
- **Windows wpuszcza jedną osobę.** Gdy ktoś jest zalogowany na pulpicie Windows, najpierw się tam
  wyloguj.
- **Okno ma dwie ramki**, z Linuksa i z Windows. Minimalizuj ramką z Linuksa.
- **Osobne konto ma własne pliki i ustawienia.** Programów zainstalowanych tylko dla innego
  konta nie ma na liście.
- **Ze Sklepu Microsoft działa część programów**, np. Notatnik, Paint i Terminal. Pojawiają się na
  liście po pierwszym otwarciu dowolnego programu na tym koncie. Aplikacje takie jak Kalkulator
  potrzebują całego pulpitu Windows, więc nie ma ich na liście.
- **„Cofnij przygotowanie”** przywraca ustawienia Windows, usuwa skróty i zapisane hasło. Konto
  `kvimo` zostaje wyłączone, ale nie usunięte, bo mogą na nim być Twoje pliki.
