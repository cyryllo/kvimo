# Windows programs in Linux

[Polski](programy_windows_PL.md)

Kvimo opens a program installed in a Windows machine like a normal window on your desktop.
It can also add it to the Linux menu. The shortcut starts the machine by itself if it is off.

## What you need

- **Windows Pro** in the machine. Windows Home does not accept connections.
- **The QEMU agent** in Windows: install `virtio-win-guest-tools.exe` from the virtio-win disc.
- **A “Like through a router (NAT)” network** in the machine settings.
- On the computer: `sudo apt install freerdp3-x11 libsecret-tools`. They usually come along when you
  install Kvimo with apt.

## First use

1. Start the machine and open the **“Programs”** tab.
2. Choose a Windows account:
   - **“Set up Windows”**: Kvimo creates a separate account `kvimo` without administrator rights. It makes
     up the password itself and keeps it in the system wallet (KWallet or GNOME Keyring).
   - **“I already have a Windows account”**: enter the name and password of your local account, for example
     in an imported machine. Kvimo does not change this password. A PIN alone is not enough, and
     Microsoft accounts (e-mail) are not supported yet.
3. Next to a program click **“Open”** or **“Add to menu”**.

When you sign in to your account yourself, you get the normal desktop. A program opens instead of
the desktop only when Kvimo asks for it.

## Files from Linux

Windows programs save files in the **exchange folder**:

- in Windows: “This PC” → the **“Linux”** drive (or the address `\\tsclient\Linux`),
- on Linux: `~/Kvimo` by default, Kvimo creates it itself.

A file saved on the “Linux” drive is on Linux right away.

Above the list of programs there are buttons: **“Open folder”**, **“Change…”** and **“Turn off”**. A change works
from the next time you open a program. Windows can change and delete files in this folder, so do not choose
your whole home folder or the Desktop.

## FreeRDP or KRDC

**Settings** have the field **“Windows programs open in”**:

- **FreeRDP** (default): a window with the name and icon of the program.
- **KRDC**: a window with the KRDC toolbar. Choose it if the picture in FreeRDP flickers or black areas stay
  in it. It needs these packages: `sudo apt install krdc bubblewrap`. While a program is open, Kvimo keeps the
  password in the KDE wallet, because KRDC takes it from there. At the first connection KRDC may ask about
  the certificate of the machine.

If the Windows account name has spaces or accented letters, the program opens in FreeRDP.

## Good to know

- **One program runs at a time**, and Windows lets in one person. If someone is signed in to the
  Windows desktop, sign out there first.
- **The window has two frames**, one from Linux and one from Windows. Minimise with the Linux one.
- **A separate account has its own files and settings.** Programs installed only for another account
  and programs from the Microsoft Store are not on the list.
- **A program that starts another one and quits** closes the window too early. Add the right one
  instead, if it is on the list.
- **“Undo the setup”** restores the Windows settings and removes the shortcuts and the saved password.
  The account `kvimo` is disabled but not deleted, because it may hold your files.
