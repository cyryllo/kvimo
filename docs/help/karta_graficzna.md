# Graphics card for a machine

A machine can get a whole graphics card for itself, e.g. for Windows games or for computing
(CUDA, language models). Your computer does not use the card then.

## When it works

- The computer has **two cards**: one shows the desktop and stays with the computer, the other goes to the machine.
- The second card has **its own IOMMU group** (its HDMI audio and PCIe port may be in it too).
- IOMMU is on (VT-d on Intel, AMD-Vi on AMD, in BIOS/UEFI).
- System: Debian or Ubuntu (initramfs-tools).
- **No monitor is plugged into** the card you give away while you prepare it. Connect the cable
  after preparing it and restarting: it will then show the machine.

The **“My computer”** window (icon at the top right) checks all of this.

## Step by step

1. “My computer” → **“Prepare card…”**. Kvimo shows what it will change in the system and
   asks for the administrator password. It first backs up the changed files to
   `/var/lib/kvimo/kopie/<date-time>/`.
2. **Restart the computer.** From now on the computer does not use this card.
3. Machine settings → **Graphics card** → **“Give the card to this machine”** (machine shut down).
4. Start the machine and install the normal card driver in it (NVIDIA, AMD).

## Windows in the Kvimo window

Without a cable from the card to a monitor, the machine picture stays in the Kvimo window.

- **The resolution does not fit the window:** machine settings → Screen → “Change the display card
  to virtio…”. The window shows what to install in Windows first.
- **A program does not use the card:** in Windows open Settings → System → Display → Graphics, add
  the program and choose “High performance”. Without this, Edge for example draws without the card.
- **A program reports OpenGL 1.1 (FreeCAD, for example):** install the free “OpenCL, OpenGL and
  Vulkan Compatibility Pack” from the Microsoft Store, e.g. with
  `winget install --id 9NQPSL29BFFF --source msstore`. The program will start, but the processor
  does the 3D work. To use the card, connect over RDP (below).
- **The resolution stopped following the window**, although the display card is already virtio: in
  Windows, run PowerShell as administrator and enter `Restart-Service vgpusrv`.
- **Standard Windows account (not an administrator):** the resolution does not follow the window.
  This is a limit of the virtio drivers for Windows, not of Kvimo.
- **3D animation in the window is not smooth.** Connect over RDP, or connect a monitor to the card
  you gave away.

## Smooth Windows picture over RDP

RDP is the Remote Desktop built into Windows. The picture bypasses the virtual display card, so it
is smooth, and OpenGL and DirectX programs use the card you gave away. In our test the same 3D
animation ran at 5 frames per second in the Kvimo window and 32 over RDP.

You need **Windows Pro** (Home does not accept connections) and **an account with a password**. A PIN
or signing in with the Microsoft app is not enough. If that is how you sign in, create a separate
local account with a password in Windows. It has its own desktop and its own files.

1. In Windows: Settings → System → **Remote Desktop** → turn it on. Under “Remote Desktop users”
   add the account you will connect with (administrators already have access).
2. Check the machine's IP address in Kvimo, in Details.
3. On your computer open an RDP client, such as KRDC or Remmina, and connect to that address.

Kvimo does steps 2 and 3 for you: the “More” menu (⋯) or a right click on the machine →
**“Open over RDP”**. The RDP client asks for the account and password; Kvimo does not see them.
On the first connection the client asks about an unknown certificate. This is normal: choose “Continue”.

- Windows lets in **one person at a time**. If someone is signed in through the Kvimo window,
  Windows asks them for permission, so it is best to sign out there first.
- Even smoother (66 frames instead of 32 in the same test): in PowerShell as administrator, enter
  this command and restart Windows:

```
reg add "HKLM\SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations" /v DWMFRAMEINTERVAL /t REG_DWORD /d 15 /f
```

We have not tested games over RDP. For games, a monitor connected to the card is the safer choice.

## Laptops

An NVIDIA card in a laptop usually **has no monitor output**. The machine uses it for computing
and 3D, but the machine picture stays in the Kvimo window. The card stays powered on, so the
laptop uses more battery.

## Undo

“My computer” → **“Undo card preparation…”**, then restart. Kvimo removes only what it added:
the file `/etc/modprobe.d/kvimo-vfio.conf` and the line `vfio_pci  # Kvimo` in
`/etc/initramfs-tools/modules`. Machines that have the card will not start until you remove
it from them in their settings.

## AMD cards (such as the RX 570)

- In Windows, install the driver from [amd.com](https://www.amd.com/en/support), not from Windows Update. In a test with an RX 570, the older driver from Windows Update ended in a blue screen.
- Shut the system in the machine down normally. After “Force shutdown”, older Radeons can hang and freeze the whole computer. Then only switching the computer off and on again helps.
- A card given in Kvimo 0.9.0 or older sits in two slots of the machine (picture and sound separately). With the machine shut down, click “Remove the card”, then “Give the card to this machine”, so it goes into one slot, as in a real computer.
