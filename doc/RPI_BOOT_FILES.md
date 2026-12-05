# Raspberry Pi Boot Files

The SD card of a Raspberry Pi 2, 3 (B and B+) or 4 gateway only holds
U-Boot, which fetches the kernel and the device tree over TFTP and mounts the
root filesystem over NFS (server and export path supplied by the DHCP option
17 `root-path`). This document describes the files of the SD card, kept in
`roles/nodes/rpi_gateway/files`, and how they are built. The Raspberry Pi 5
boots from its bootloader EEPROM (network boot) and has no SD card files.

The kernel, device tree and root filesystem themselves are built by
iot-lab-yocto (`TARGET=rpi2`, `rpi3`, `rpi4`, `walnascar` branch) or come from
the root filesystem images ([GATEWAY_ROOTFS.md](GATEWAY_ROOTFS.md)).

## Files

| Directory | Content |
|-----------|---------|
| `files/boot-sd/` | Raspberry Pi 2 and 3 (B and B+): `bootcode.bin`, `start.elf`, `start_x.elf`, `fixup.dat`, `fixup_x.dat`, `config.txt`, `u-boot.bin` (U-Boot 2019.04-rc2) |
| `files/boot-sd-rpi4/` | Raspberry Pi 4: `bootcode.bin`, `start4x.elf`, `fixup4x.dat`, `config.txt`, `u-boot.bin`, `bcm2711-rpi-4-b.dtb` |
| `files/bootscr/` | U-Boot scripts: `boot.source.rootfs` and `boot.scr.rootfs` (first stage, installed on every gateway), `boot.scr.rpi2b`, `rpi3b`, `rpi3bplus` (Yocto scripts of the model), and the sources `boot.source.rpi2`, `rpi3`, `rpi3-plus`, `rpi4` |

`update_uboot.yml` of `rpi_gateway` installs the directory of the model
(`rpi_boot_dirs` in the defaults: `boot-sd` for `rpi2b`, `rpi3b`, `rpi3bplus`,
`boot-sd-rpi4` for `rpi4` and `rpi4b`, the two spellings of the Raspberry Pi 4
in the inventories) and `boot.scr` on the SD card of the gateway, with
`delete: true`: the files of the SD card that are not in the directory are
removed (the card only holds the boot files, so moving a gateway from the 3
files to the 4 ones is fine). The Raspberry Pi 4 gets the generic first stage
script only (`boot.scr.rootfs`, no script of its model: the tasks fail with
`rpi_gateway_model_script=true`). `check_rpi.yml` checks the firmware files of
the directory and the script.
`playbooks/local/sdcard.yml` writes an SD card image from `boot-sd` (Raspberry
Pi 2 and 3) or `boot-sd-rpi4` (Raspberry Pi 4) for the local testbed
([LOCAL_TESTBED.md](LOCAL_TESTBED.md)).

Differences between the boards:

| | RPi2 | RPi3 / RPi3 B+ | RPi4 |
|---|---|---|---|
| `iot-lab-yocto` `TARGET` | `rpi2` | `rpi3` | `rpi4` |
| U-Boot config (`UBOOT_MACHINE`) | `rpi_2_config` | `rpi_3_32b_config` | `rpi_4_32b_config` |
| Script source | `boot.source.rpi2` | `boot.source.rpi3` (B), `boot.source.rpi3-plus` (B+) | `boot.source.rpi4` |
| Device tree (TFTP) | `bcm2709-rpi-2-b.dtb` | `bcm2710-rpi-3-b.dtb` (B), `bcm2710-rpi-3-b-plus.dtb` (B+) | `bcm2711-rpi-4-b.dtb` |
| Kernel image / command | `zImage` / `bootz` | `zImage` / `bootz` | `zImage` / `bootz` |
| Firmware | `start_x.elf`, `fixup_x.dat` | same as RPi2 | `start4x.elf`, `fixup4x.dat` |

The Raspberry Pi 2 and 3 share the firmware and the `u-boot.bin` build (same
`UBOOT_MACHINE` family), hence one `boot-sd`. The Raspberry Pi 4 goes through
the same `bootcode.bin` and VideoCore firmware chain with its own
`start4x.elf` and `fixup4x.dat` (BCM2711); the EEPROM bootloader only
configures the boot order. `config.txt` loads U-Boot instead of a kernel
(`kernel=u-boot.bin`); on the Raspberry Pi 4 `os_check=0` makes the firmware
accept it, and `start_x=1` selects the `*x` firmware (camera).

### Script sources (`boot.source.*`)

The sources of the scripts of the first IoT-LAB deployments: DHCP, then the
device tree and the kernel of the model over TFTP (`<model>/<dtb>`,
`<model>/zImage`), `root=/dev/nfs` with the root path of the DHCP, then
`bootz`. They were compared with the compiled scripts of `files/bootscr/`:

- `boot.source.rpi2` is the source of `boot.scr.rpi2b` (same text).
- `boot.source.rpi3` and `boot.source.rpi3-plus` differ from `boot.scr.rpi3b`
  and `boot.scr.rpi3bplus`: the sources load the overlay `spi0-hw-cs.dtbo`
  (`fdt apply`), and the B+ source sets `lan78xx.macaddr` where the compiled
  B+ script sets `smsc95xx.macaddr`. The compiled scripts are the ones in use.
- `boot.source.rpi4` has no compiled counterpart in the role: the Raspberry
  Pi 4 gateways boot with the generic first stage script.

The generic first stage script of the role, `boot.source.rootfs`, replaces
them on the gateways booting root filesystem images
([GATEWAY_ROOTFS.md](GATEWAY_ROOTFS.md)). To compile a script (`mkimage` is in
`u-boot-tools`; U-Boot only looks for `boot.scr` on the FAT partition):

```bash
mkimage -A arm -O linux -T script -C none -n boot.scr \
    -d roles/nodes/rpi_gateway/files/bootscr/boot.source.rpi4 boot.scr
```

iot-lab-yocto builds the same scripts with its `uboot-netboot` recipe
(`meta-iotlab/recipes-bsp/uboot-netboot/`, `make TARGET=rpi4
build-pkg-uboot-netboot`, deployed as `boot.scr-netboot`, and
`boot.scr-netboot-3bplus` for the B+). Its content is kept in sync with the
`boot.source.*` files by hand: edit both.

## Build U-Boot

Recommended: let iot-lab-yocto cross-compile it, `meta-raspberrypi` sets the
right `UBOOT_MACHINE` of every model:

```bash
cd iot-lab-yocto
make TARGET=rpi4 build-uboot          # or TARGET=rpi2 / rpi3
cp build-rpi4/tmp/deploy/images/raspberrypi4/u-boot.bin \
   ../iot-lab-testbed/roles/nodes/rpi_gateway/files/boot-sd-rpi4/
```

Alternative, with an own cross-compiler (`gcc-arm-linux-gnueabihf`):

```bash
git clone https://github.com/u-boot/u-boot.git
cd u-boot
make rpi_4_32b_defconfig   # or rpi_3_32b_defconfig / rpi_2_defconfig
make CROSS_COMPILE=arm-linux-gnueabihf- -j$(nproc)
cp u-boot.bin ../iot-lab-testbed/roles/nodes/rpi_gateway/files/boot-sd-rpi4/
```

The device tree comes from the same Yocto build:

```bash
cp build-rpi4/tmp/deploy/images/raspberrypi4/bcm2711-rpi-4-b.dtb \
   ../iot-lab-testbed/roles/nodes/rpi_gateway/files/boot-sd-rpi4/
```

The files of `boot-sd-rpi4` are the build of 2026-10-23 made from the
iot-lab-uboot-rpi repository (commit 14b42ac, now merged here), the one
deployed on the Raspberry Pi 4 gateways:

```
ca473637bd9dcb9ad5a33d046ff8cd51ad48b0c88f7d525949152f739bd51634  u-boot.bin
```

(its version string says U-Boot 2025.01). The firmware files (`bootcode.bin`,
`start4x.elf`, `fixup4x.dat`) come from the Raspberry Pi firmware
(`rpi-bootfiles` of meta-raspberrypi).

## SD card

By hand, the SD card only needs a FAT32 partition with the content of the
directory (`boot.scr` from `boot.scr.rootfs`, or a script compiled as above):

```bash
sudo umount /dev/mmcblk0*
sudo parted -s /dev/mmcblk0 mklabel msdos mkpart primary fat32 1M 30M
sudo mkfs.vfat /dev/mmcblk0p1
sudo mount /dev/mmcblk0p1 /mnt
sudo cp -r roles/nodes/rpi_gateway/files/boot-sd-rpi4/* /mnt
sudo cp roles/nodes/rpi_gateway/files/bootscr/boot.scr.rootfs /mnt/boot.scr
sudo umount /mnt
```

Without root and without a device in hand, `playbooks/local/sdcard.yml` writes
the image of a node of the local testbed in a file.

## Licenses

The binaries keep the license of their project ([REUSE.toml](../REUSE.toml)):
U-Boot GPL-2.0-or-later, the device tree GPL-2.0-only (Linux kernel), the
Raspberry Pi firmware `LicenseRef-Broadcom-RPi` (text of its
`LICENCE.broadcom`, in `LICENSES/`).
