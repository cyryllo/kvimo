# Kvimo

**Website:** [cyryllo.github.io/kvimo](https://cyryllo.github.io/kvimo/) · **Download:** [latest release](https://github.com/cyryllo/kvimo/releases/latest) · **Po polsku:** [README_PL.md](README_PL.md)

**A desktop virtual machine manager for Linux.** Create a machine from an ISO
file, start it and work in it. Underneath runs the proven virtualization engine
built into the Linux kernel: KVM, QEMU and libvirt.

A ready `.deb` package for Debian 13 is in the
[releases](https://github.com/cyryllo/kvimo/releases/latest).
[Bug reports and feedback](https://github.com/cyryllo/kvimo/issues) are welcome.

![Kvimo main window](docs/screenshots/en/main-window.png)

## What it is for

Kvimo is for an ordinary Linux desktop user who wants a second system in
a window: Windows for that one program, another Linux distribution to try out,
or a clean machine to learn on. It aims to be as easy as popular virtual
machine programs, but it uses what Linux already has built in.

- **Simple:** a four-step wizard, sliders instead of numbers in config files,
  plain-language messages in English and Polish.
- **Safe for your computer:** Kvimo makes sure a machine does not take all of
  the computer's memory and processor, and it never changes your system
  without asking.
- **Fast:** machines run on KVM, at close to the speed of real hardware.
- **No lock-in:** machines are kept by libvirt, so other tools see them too
  (e.g. virt-manager, virsh).

Kvimo is not meant for managing servers, clusters or remote hosts. Other tools
do that.

## Features

### Machines

- A list of machines with their state updated live and a thumbnail of the
  screen of a running machine.
- A machine panel: the **Details** view shows all settings
  in frames (system, processor and memory, screen, disks and drives, network,
  USB, folders, clipboard) with a small screen preview; snapshots and the
  terminal have their own views. Changes are made in the **Settings…** window
  with a list of pages, including the name, the number of cores and the memory
  of a machine that is shut off.
- Disks: add a new disk or enlarge an existing one (also while the machine is
  running). Disks can only grow, never shrink, so no data is cut off; Kvimo
  then says how to enlarge the partition in Windows or Linux. An extra disk
  can be detached from a shut-off machine; its file is deleted only if you
  tick that. The **Disks** window in the top bar lists every disk file with
  the machine that uses it, and deletes unused ones or attaches them to
  another machine, so leftover files do not pile up.
- **Cloning:** an independent copy of a shut-off machine with its own disks,
  a new identifier and a new network address (MAC). Kvimo says what is worth
  changing in the system of the copy.
- **Templates:** a prepared machine turned into a template cannot be started
  by accident. "Create machine" makes a new, independent machine from it; you
  choose the name, cores, memory, network adapters and a larger disk. Linux with
  the `qemu-guest-agent` package (Debian, Ubuntu) gets its own hostname and SSH
  keys on first start.
- **Importing disks from other programs:** a VDI, VMDK, VHD, VHDX, qcow2 or raw
  disk file becomes a new machine. The source file stays unchanged.
- **Export to files:** a machine's disks and settings in one folder, as a backup
  or to move it to another computer; "Import" loads it back.
- **Start with the computer:** a chosen machine starts on its own, even when
  Kvimo is closed (Settings → General).
- Start, pause, restart and shut down (also forced) from a button bar,
  deleting with a question whether to remove the disk. The same actions are in
  the right-click menu on the machine list. Forced actions ask first, because
  unsaved work in the machine would be lost.
- **TPM 2.0 and Secure Boot** for Linux machines too, if you want them (Windows
  always gets both). A TPM can also be added to an existing machine.
- A mark of the system on every machine in the list. Kvimo recognises the system
  from the disc and from the agent in the machine; you can also choose it
  (Settings → General).
- Search above the machine list (Ctrl+F) and a **note** on each machine, for
  example what it is for (Settings → General).
- The machine's screen in its own window (virt-viewer), with a hint on how to
  get your mouse and keyboard back to your computer and what the buttons on
  that window's bar do (always at hand in the "⋯" menu → "Help: screen window").
- Snapshots: save the state of a machine and go back to it, also for a running
  machine with UEFI.

![Machine settings window](docs/screenshots/en/machine-settings.png)

### 3D graphics for Linux

The "Screen" page in the machine settings turns on OpenGL acceleration (VirGL):
the system in the machine draws its desktop and 3D programs on your computer's
graphics card, and your computer keeps using the card as usual. Kvimo checks by
itself whether your computer supports it and tells you what is missing. With 3D
on there is no screen preview in Kvimo and no snapshot of a running machine
(a QEMU limitation), and Kvimo says so. Vulkan (Venus) waits until libvirt
supports it.

### My computer

The "My computer" icon (top right, next to the connection state) checks what
this computer can do: virtualization in the processor, IOMMU, graphics cards
(which one shows the desktop, whether it is in its own IOMMU group), 3D
acceleration for Linux and splitting an Intel card (SR-IOV). It answers with
a plain YES or NO and explains what to turn on. The check itself
changes nothing in the system.

### A graphics card for a machine

A computer with two graphics cards can give one of them to a machine for its own
use. "My computer" prepares the card: it shows the changes to the system, asks for
the password, makes a backup and can undo everything. After restarting the computer
you give the card away in the machine's settings. Tested with NVIDIA cards and
Debian and Windows 11 in the machine. Step by step: [graphics card for a machine](docs/help/karta_graficzna.md).

For a smoother picture of Windows, choose “Open over RDP” in the machine's menu. Kvimo finds
the machine's address and opens KRDC, Remmina or FreeRDP (Windows Pro and an account with a
password needed).

### Windows programs in Linux

The “Programs” tab lists the programs installed in Windows. You can open each one in its own window
or add it to the Linux menu. The shortcut starts the machine by itself, and the password stays in
the system wallet. Step by step: [Windows programs in Linux](docs/help/programy_windows.md).

![Windows programs in Kvimo](docs/screenshots/en/windows-programs.png)

### New machine wizard

Linux, Windows 10 and Windows 11. Kvimo suggests resources that fit your
computer. The sliders show what is safe, where your computer may slow down and
what has to stay for it. Windows 11 automatically gets UEFI with Secure Boot and
a TPM 2.0 module. The Windows installer boots from the disc by itself: Kvimo
presses the "Press any key to boot from CD or DVD" key for you.

### Disc images

A library of ISO images shared by all machines (the "Disc images" button).
An added image is uploaded to the machine storage, because machines cannot
read your home folder; an image that no machine uses can be removed. In the
machine panel, "CD/DVD drives": change and eject a disc (also while the machine
is running), add and remove a drive. "Download a system…" (also in the wizard)
gets the current image of Debian, Ubuntu, Fedora or Linux Mint straight from its
makers and checks its checksum.

![New machine wizard: resources](docs/screenshots/en/wizard-resources.png)

### Working with your computer

- **USB devices:** plug a flash drive, a camera or a programmer into a machine
  with one switch. An "always to this machine" rule plugs the device in by
  itself.
- **Shared folders:** a folder from your computer visible in the machine
  (virtiofs).
- **Shared clipboard and resolution that follows the window size.** Kvimo
  tells you what to install in the machine if something does not work.

![Hint before opening the machine's screen](docs/screenshots/en/screen-hint.png)

### Terminal

A serial console in a tab of the Kvimo window. It works even without a network
in the machine, so it helps when the system in the machine does not start or
has no internet.

### Network

Three kinds of connection, one click each:

- **Through a router (NAT):** the machine reaches the internet through your
  computer. Always works, also on Wi-Fi.
- **Like a regular network card:** the machine gets an address from your home
  router. There is a quick variant with no changes to the system, and a full
  bridge through NetworkManager, with a preview of the changes and undo with
  one button.
- **Internal network:** machines see each other and your computer, with no
  internet.

Plus creating and removing your own virtual networks.

![Network in the machine settings](docs/screenshots/en/network.png)

### Comfort

- **System tray:** closing the window hides Kvimo in the tray, and the machines
  keep running. The icon shows the window; its menu starts and shuts down
  machines, opens their screen and has "Quit" (also Ctrl+Q).
- **Settings:** hiding in the tray and the hint before opening a machine's
  screen can be turned off in the "Settings" window.
- **Theme:** light, dark or the same as your system; it changes at once.
- **Language:** English and Polish. By default the system's language; another
  one can be chosen in the "Settings" window (takes effect after a restart).

## What is coming

| Stage | What | State |
| --- | --- | --- |
| 0 | Program skeleton, connection to libvirt | done |
| 1 | Machine list, wizard, screen, snapshots | done |
| 2 | USB, shared folders, clipboard, terminal, networks | done |
| 3 | 3D graphics acceleration for Linux machines (virtio-gpu) | OpenGL done, Vulkan waits for libvirt |
| 4 | Hardware check and giving a graphics card to a machine (VFIO, Intel SR-IOV) | hardware check and giving a card done, SR-IOV planned |
| 5 | `.deb` package, then RPM, AUR and Flatpak | `.deb` for Debian 13 done, the rest planned |

Later, among others: importing machines from Proxmox and backups to Proxmox
Backup Server.

## Principles

- **Kvimo never changes system settings quietly.** For the first machine it
  offers to create the disk storage in `/var/lib/libvirt/images` and to turn on
  the `default` virtual network, and it does that only after you click "Create
  machine", with the list of changes in the summary.
- **A network bridge** is created through NetworkManager only after showing the
  exact commands. A copy of the connection settings goes to
  `~/.config/kvimo/kopie/`, and "Remove bridge…" brings back the previous
  connection.
- **No administrator rights needed.** An account in the `libvirt` group is
  enough. On the first start Kvimo checks this and offers to add your account
  to the group: it shows the exact command, saves a copy of `/etc/group` in
  `~/.config/kvimo/kopie/` and makes the change through polkit only after you
  agree.
- **Disk files** are deleted only when you clearly tick that when deleting
  a machine.

## Installing (Debian 13)

### From the APT repository (recommended)

```bash
curl -fsSLo /tmp/cyryllo-archive-keyring.deb https://deb.cyryllo.pl/cyryllo-archive-keyring.deb
sudo apt install /tmp/cyryllo-archive-keyring.deb
sudo apt update && sudo apt install kvimo
```

Updates arrive with regular system updates. Other programs: https://deb.cyryllo.pl

### From a downloaded .deb package

The package is also in the [releases on GitHub](https://github.com/cyryllo/kvimo/releases/latest):

```bash
sudo apt install ./kvimo_0.9.3_all.deb   # pulls in libvirt, QEMU, OVMF, virt-viewer...
```

Kvimo shows up in the applications menu (System category). On the first start
it checks whether your account is in the `libvirt` group and offers to add it.

You can also build the package yourself from the source:

```bash
sudo apt install debhelper dh-python pybuild-plugin-pyproject python3-all \
  python3-setuptools git
git clone https://github.com/cyryllo/kvimo.git
cd kvimo
./tools/build-deb.sh                       # result: dist/kvimo_<version>_all.deb
sudo apt install ./dist/kvimo_*_all.deb
```

### From the source code

For developers and for trying the newest changes before a release.

```bash
sudo apt install qemu-system-x86 libvirt-daemon-system libvirt-clients \
  python3-libvirt python3-pyqt6 python3-pyte virt-viewer ovmf swtpm virtiofsd \
  qemu-system-modules-opengl python3-pytest python3-venv git
sudo usermod -aG libvirt $USER   # then log out and log in again
```

Check that libvirt answers without sudo:

```bash
virsh -c qemu:///system list --all
```

Get it and run it:

```bash
git clone https://github.com/cyryllo/kvimo.git
cd kvimo
# --system-site-packages: the environment sees python3-libvirt and PyQt6 from apt
python3 -m venv --system-site-packages .venv
. .venv/bin/activate
pip install -e '.[dev]'

python -m kvimo                        # your machines (qemu:///system)
python -m kvimo --uri test:///default  # test driver, no real machines
python -m kvimo --debug                # detailed log
```

### Drivers for Windows

For Windows machines, download the driver disc
[virtio-win.iso](https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/stable-virtio/virtio-win.iso)
to your Downloads folder. The wizard finds it by itself and adds it to the
disc image library.

## For developers

Python 3 and PyQt6; machines are controlled through libvirt-python. The code
has these parts:

- `src/kvimo/core/`: all talk with libvirt (machines, snapshots, networks,
  USB...),
- `src/kvimo/hw/`: reading information about the computer (UEFI firmware, host
  network, QEMU capabilities, processor, IOMMU and graphics cards) and judging
  it (`report.py`),
- `src/kvimo/ui/`: windows. They never call libvirt directly, only functions
  from `core`, always in a background thread (`ui/tasks.py`). The main window
  (`ui/main_window.py`) is made of parts in `ui/window/`: machine actions,
  cloning, network, devices (USB, drives, folders, terminal, clipboard), 3D graphics,
  snapshots, tray and settings.
- `src/kvimo/templates/`: XML templates of machines (Linux, Windows).
- `tools/`: developer tools (translations, building the `.deb`, the website and the
  README screenshots: `tools/readme_shots.py pl|en`).
- `site/`: the project website (GitHub Pages), English and Polish.

The build plan and the interface design are in [`docs/`](docs/) (in Polish),
and the list of things to check by hand is in
[`docs/do-przetestowania.md`](docs/do-przetestowania.md).

### Tests and code checks

```bash
pytest
python -m pyflakes src tests   # unused imports, undefined names
```

Tests with libvirt use the `test:///default` driver (no real machines or
files) and are skipped when the `libvirt` library is missing. The machine XML
test uses `virt-xml-validate` (package libvirt-clients).

### Translations

Texts in the code are in Polish and go through Qt's translation system.
English is in `src/kvimo/i18n/kvimo_en.ts` (the source, editable in Qt
Linguist) and `kvimo_en.qm` (compiled). In English: `LANGUAGE=en python -m kvimo`.

After adding or changing texts in the interface:

```bash
python tools/i18n.py update    # adds new texts to the .ts
# translate the entries marked type="unfinished"
python tools/i18n.py release   # compiles the .qm (package qt6-l10n-tools)
```

The test `tests/test_i18n.py` fails when a text has no translation or the
`.qm` is older than the `.ts`.

## Support this project

Kvimo is free and open source, and it will stay that way. If you find it
useful, you can buy me a coffee. Donations help cover servers and domains and
buy hardware for testing.

[![Buy me a coffee](https://img.shields.io/badge/Buy_me_a_coffee-buycoffee.to-F2A33A?style=for-the-badge)](https://buycoffee.to/cyryllo)

Link: https://buycoffee.to/cyryllo

Note: buycoffee.to is a Polish service. Payments by card, Google Pay and Apple Pay are available.

## License

GPL v3 or later (required by PyQt6). See [LICENSE](LICENSE).
