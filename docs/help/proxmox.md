# Moving a virtual machine from Proxmox to Kvimo

**Po polsku:** [proxmox_PL.md](proxmox_PL.md)

This guide shows how to prepare a machine on Proxmox and copy it to the computer that runs Kvimo.
Import in Kvimo itself is planned. Its wizard will take the two files prepared here:
the machine settings (`.conf`) and its disk (`.qcow2`).

The examples use machine number **100**. Use the number of your machine.

## Before you start

- The machine on Proxmox **stays untouched**. Don't delete it until the copy works in Kvimo.
- **Never run both copies at the same time.** They have the same MAC address and the same ID,
  so on one network they get in each other's way.
- Proxmox snapshots don't come along. Only the current state of the disk is copied.
- You need room for the disk copy: roughly as much as the data in the machine
  (not the full disk size, because empty space isn't copied).

## 1. Windows: preparing inside the machine

Skip this step for a Linux machine.

### BitLocker (disk encryption)

Windows 11 often encrypts the disk on its own when you sign in with a Microsoft account.
The key is kept in the Proxmox virtual TPM, which **does not move** to Kvimo. Without
preparation, Windows will ask for the recovery key after the move.

Open a command prompt as administrator and check:

```
manage-bde -status C:
```

If *Protection Status* says *Protection On*:

1. Save the recovery key somewhere safe, outside this machine:
   ```
   manage-bde -protectors -get C:
   ```
   (48 digits under *Numerical Password*). If you use a Microsoft account, the key is also at
   [aka.ms/myrecoverykey](https://aka.ms/myrecoverykey).
2. Suspend protection until the move is done:
   ```
   manage-bde -protectors -disable C: -RebootCount 0
   ```
   The disk stays encrypted, but Windows will start without the old TPM.
   After a successful start in Kvimo, turn protection back on (`manage-bde -protectors -enable C:`).

### Activation

In Settings → System → Activation, check that the license is linked to your Microsoft account.
Kvimo will carry over the machine ID from Proxmox, so Windows should see the same computer.
The account link is a safety net in case it asks for activation anyway.

### Full shutdown

Shut Windows down with this command (not from the Start menu, which with fast startup only
hibernates the system):

```
shutdown /s /t 0
```

### Drivers and the graphics card

The VirtIO drivers installed on Proxmox stay in Windows and are useful in Kvimo too.
If a graphics card was passed through to the machine, don't uninstall anything. After the import
Windows will start with a regular screen. You can pass the card through again once it is
in the computer that runs Kvimo.

## 2. Proxmox: the machine settings

On the Proxmox server (web panel: node → Shell, or `ssh root@server`):

```
qm list                              # machine numbers and names
qm config 100 > /root/vm-100.conf    # machine settings to a file
cat /root/vm-100.conf
```

From this file Kvimo will read the processors, memory, UEFI/BIOS mode, disk type, network card
with its MAC address, and the machine ID (`smbios1`).
If the file has `cipassword` or `sshkeys` lines, remove them before you show it to anyone.

Find the disks in it. They are the lines starting with `scsi`, `virtio`, `sata` or `ide`
**without** `media=cdrom`, for example:

```
scsi0: local-lvm:vm-100-disk-1,discard=on,iothread=1,size=64G
```

What matters is the part before the first comma: `local-lvm:vm-100-disk-1`.
Don't copy `efidisk0` (UEFI settings) or `tpmstate0` (TPM state).
Kvimo creates new ones.

## 3. Proxmox: shutting the machine down

If the machine is still running:

```
qm shutdown 100
qm status 100                        # should show: status: stopped
```

## 4. Proxmox: copying the disk to a file

Check where there is free space (`df -h`): usually `/var/lib/vz` or an attached USB disk.
Then turn the disk into a `.qcow2` file:

```
qemu-img convert -p -O qcow2 "$(pvesm path local-lvm:vm-100-disk-1)" /var/lib/vz/vm-100-disk-1.qcow2
```

- `pvesm path` turns the name from the settings file into a path on the server
  (LVM, ZFS or directory).
- If the machine has several disks, repeat the command for each.
- If on LVM `qemu-img` says the path doesn't exist (inactive volume),
  activate it with `lvchange -ay /dev/pve/vm-100-disk-1` and try again.

Finally, check the copy:

```
qemu-img check /var/lib/vz/vm-100-disk-1.qcow2
```

## 5. Moving the files to the computer that runs Kvimo

On the computer that runs Kvimo (not on Proxmox):

```
mkdir -p ~/proxmox-import
rsync -ah --progress root@server:/root/vm-100.conf root@server:/var/lib/vz/vm-100-disk-1.qcow2 ~/proxmox-import/
```

You can use `scp` or a USB disk instead of `rsync`. After copying, check the file again:

```
qemu-img info ~/proxmox-import/vm-100-disk-1.qcow2
```

Once the import works in Kvimo, you can delete the `.qcow2` file on the server (`/var/lib/vz/…`).

## 6. Import in Kvimo

The import wizard is planned. You will point it at `vm-100.conf`, and Kvimo will:

- read the processors, memory, UEFI/BIOS, disk type (e.g. SCSI with VirtIO), MAC address and machine ID;
- copy the disk into the Kvimo disk storage;
- skip passed-through cards and devices (`hostpci`, `usb`), because they point to the
  server's hardware, and add a regular screen;
- for Windows 11, create a new TPM and new UEFI settings with Microsoft keys (Secure Boot).

Until then, keep both files in `~/proxmox-import`.

## After the import: what to watch for

- **Linux: the network card gets a new name.** On Proxmox the card is usually called `ens18`;
  in Kvimo it gets another name (e.g. `enp1s0`). If the network was set up by hand for that name,
  fix it in the system's network settings.
- **Windows: BitLocker.** After a successful start, turn protection back on:
  `manage-bde -protectors -enable C:`.
- **Windows: the network card** may show up as a new one. Network settings (such as a fixed IP
  address) then have to be entered again.
