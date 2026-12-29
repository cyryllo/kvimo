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
- **Games and 3D animation in the window are not smooth.** For games, connect a monitor to the
  card you gave away.

## Laptops

An NVIDIA card in a laptop usually **has no monitor output**. The machine uses it for computing
and 3D, but the machine picture stays in the Kvimo window. The card stays powered on, so the
laptop uses more battery.

## Undo

“My computer” → **“Undo card preparation…”**, then restart. Kvimo removes only what it added:
the file `/etc/modprobe.d/kvimo-vfio.conf` and the line `vfio_pci  # Kvimo` in
`/etc/initramfs-tools/modules`. Machines that have the card will not start until you remove
it from them in their settings.
