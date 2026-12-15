# Gateway Root Filesystem Images

The gateways (A8 and Raspberry Pi 2/3/4/5) can boot a Debian root
filesystem built as an OCI (Docker) image, instead of the Yocto images of
iot-lab-yocto. The image is not run as a container: it is unpacked on the
site host, exported read-only over NFS and booted by the gateways as their
root filesystem, with a RAM overlay on top of it. Every reboot starts from
the image content again.

Every gateway type boots the image by default. A site keeps a type on its
Yocto image with an empty tag in the inventory, and a node with an empty
`gateway_rootfs_tag` (`upload_yocto`, `configure_rpi_netboot`,
[ADD_NODES.md](ADD_NODES.md)). The same playbook deploys the root
filesystem images of the open Linux nodes
([OPEN_LINUX_ROOTFS.md](OPEN_LINUX_ROOTFS.md)).

## Overview

```
 iot-lab-gateway (Dockerfile, target rootfs)
   make rootfs-push  ->  registry: fitiotlab/iot-lab-gateway-rootfs:<tag>
                         linux/arm/v7 (A8, RPi 2/3/4), linux/arm64 (RPi 5)

 site host (deploy_rootfs_images)
   docker pull + docker export
   /iotlab/data/oci/gw/<flavour>/<version>/          root filesystem (read-only NFS)
   /iotlab/data/oci/gw/<flavour>/<tag> -> <version>
   /iotlab/data/tftpd/oci/gw/<flavour>/<version>/<type>/   boot files of the image
   /iotlab/data/tftpd/oci/gw/<flavour>/<tag> -> <version>

 per node (setup_nodes, configure_rpi_netboot, configure_dhcp)
   /iotlab/data/images/<ip>/image -> /iotlab/oci/gw/<flavour>/<tag>   (NFS root)
   /iotlab/data/images/<ip>/conf/                                     (unchanged)
   /iotlab/data/tftpd/<ip> -> oci/gw/<flavour>/<tag>/<type>           (U-Boot gateways)
   /iotlab/data/tftpd/<mac>/{Image,dtb,overlays,config.txt} -> ../oci/gw/...  (RPi 5)
```

- `<flavour>` is the base image family: `debian-armhf` (A8, Raspberry Pi
  2/3/4) or `debian-arm64` (Raspberry Pi 5). Other families (e.g. Jetson
  boards) would get their own directories next to them.
- `/iotlab/data/oci` holds the OCI images of the nodes: `gw/` for the
  gateways, `open/` for the open Linux nodes (OPEN_LINUX_ROOTFS.md). The
  nfs container mounts and exports it read-only (`/iotlab/oci`).
- `<version>` is the first 12 characters of the image ID: a version
  directory is never modified once deployed, a new image gives a new
  directory.
- `<type>` is the gateway type: `a8` (`gw_type` empty or `iotlab`),
  `rpi2`, `rpi3`, `rpi4`, `rpi5`.

The DHCP root path of the nodes does not change
(`<srvnfs>:/iotlab/images/<ip>/image,v3`): the NFS server resolves the
`image` symlink when the gateway mounts its root filesystem. Selecting the
version of a node is changing its symlinks, then rebooting it.

## The image

The image is built from the iot-lab-gateway repository (`rootfs` target of
the `Dockerfile`, documented in `rootfs/README.md`): the gateway layer on top
of `fitiotlab/iot-lab-linux-base` (iot-lab-open-linux, Debian trixie), the
base image of the open Linux nodes too.

From the base image:

- `/sbin/init`: stacks the RAM overlay on the NFS root and starts systemd
- `iotlab-boot-setup` (name resolution, `nfsserver`/`networkgateway` host
  names, chrony with the default router, NFS mount of `/var/local/config`,
  host name)
- the tools used by the gateway code (openocd 0.11 in `/usr/local` and the
  development openocd in `/opt/openocd-dev`, oml2, control_node_serial,
  ftdi-utils, edbg, avrdude, ykushcmd, mjpg-streamer, cc2538-bsl,
  pycom-utils)
- the kernels and boot files of each gateway type in `/boot/iotlab/<type>`.
  The Raspberry Pi kernels come from the Raspberry Pi archive. The A8
  kernels (`uImage`, `uImage-mtd-rw`) are the ones of the iot-lab-yocto `a8`
  target (linux 6.12, it needs `CONFIG_OVERLAY_FS=y`), given to the base
  image build with `IOTLAB_YOCTO_DIR`.

From iot-lab-gateway: the gateway code, its udev rules, and the systemd
units replacing the Yocto init scripts: `iotlab-gateway-setup` (NFS mount of
`/iotlab/users`), `gateway-server-network` and `gateway-server`.

The image has no ssh host key and no authorized key: they are added when
the image is deployed on a site (see below).

Build and publish a version:

```bash
cd iot-lab-open-linux
make push-base TAG=<base tag> IOTLAB_YOCTO_DIR=<iot-lab-yocto>
cd ../iot-lab-gateway
make rootfs-push ROOTFS_TAG=<tag> LINUX_BASE_TAG=<base tag>
```

Use a new tag for every build: a tag already deployed on a site is resolved
again by the next deployment and the gateways switch to the new content at
their next reboot.

## Boot sequences

### A8 gateways

The U-Boot of the board NAND is unchanged. Its boot command does `bootp`,
loads the boot file given by DHCP and boots it with
`root=/dev/nfs ip=dhcp`.

1. DHCP: `filename "<ip>/uImage"` (`configure_dhcp`), root path
   `/iotlab/images/<ip>/image`.
2. TFTP: `<ip>/uImage` is `oci/gw/debian-armhf/<tag>/a8/uImage`.
3. The kernel mounts the NFS root and runs `/sbin/init` of the image.

The A8 gateways still on Yocto keep `filename "uImage"`.

### Raspberry Pi 2/3/4 gateways

They keep a 32-bit kernel loaded by the U-Boot of their SD card. The SD card
gets a generic first stage script (`roles/nodes/rpi_gateway`,
`files/bootscr/boot.source.rootfs`) that loads the second stage script of
the image:

1. U-Boot (SD card) runs `boot.scr`: `dhcp`, then
   `tftp <ip>/boot.scr` and `source`.
2. `<ip>/boot.scr` is the second stage script of the image
   (`oci/gw/debian-armhf/<tag>/<type>/boot.scr`): it loads the kernel named by the
   DHCP `filename` of the gateway (`<ip>/zImage`, set by `configure_dhcp`,
   as `<ip>/uImage` for the A8) and `<ip>/${fdtfile}` (device tree of the
   board revision, set by U-Boot), applies the device tree overlays listed
   in `<ip>/uEnv.txt` (`rpi-poe`, PoE HAT fan, on the Raspberry Pi 4, none on
   the 2 and 3) and boots with the read-only NFS root.

The first stage script never changes: boot changes come with the images.

The Raspberry Pi 2/3/4 gateways booting Yocto use the same SD card: their
`<ip>` links to the TFTP directory of their type (`rpi2`, `rpi3`, `rpi4`:
kernel and device trees of the Yocto image, `upload_yocto`), which also has
the Yocto second stage script (`env/common/files/bootscr/boot.source.yocto`)
and the `uEnv.txt` of the type (`boot_overlays` of `yocto_targets`). It is the
same script with a read-write NFS root (the Yocto image, shared by the
gateways of the type) and the overlays next to the kernel. Switching a
gateway between Yocto and an image is a change of its tag, then
`configure_dhcp` and `setup_nodes`, and a reboot: the SD card stays the same.

### Raspberry Pi 5 gateways

They netboot from their EEPROM bootloader, from their per-MAC TFTP
directory (`configure_rpi_netboot`):

- `Image`, `bcm2712-rpi-5-b.dtb` and `bcm2712d0-rpi-5-b.dtb` (the firmware
  requests the second one on boards with the D0 SoC stepping), `overlays`,
  `config.txt`: links to
  `../oci/gw/debian-arm64/<tag>/rpi5/`
- `cmdline.txt`: per node, read-only NFS root

### On the gateway

1. `/sbin/init` mounts a tmpfs (25% of the RAM by default,
   `iotlab.overlay_size=` on the kernel command line), stacks an overlay
   (NFS root read-only below, tmpfs above), pivots into it and starts
   systemd. The NFS root stays reachable under `/mnt/oldroot`.
2. `iotlab-boot-setup.service`, `gateway-server-network.service`,
   `gateway-server.service` (REST server on port 8080).

The network is configured by the kernel (`ip=dhcp`) and never touched
again: the root filesystem is on NFS. The interface keeps its kernel name,
`eth0`.

## Inventory

`env/common/group_vars/all/gateway_rootfs_vars.yml`:

- `gateway_rootfs_image`: image name, `fitiotlab/iot-lab-gateway-rootfs`
- `gateway_rootfs_tags`: tag per gateway type, the current release for
  every type by default; an empty tag (`""`) keeps the gateways of a type on
  their Yocto image
- `gateway_rootfs_targets`: platform, flavour (directory of the base image
  family) and bootloader of each gateway type
- `udev_archi_rules`: serial udev rules of the gateway images (shared with
  `upload_yocto`)

Per node, `node_properties.a8_kernel: mtd-rw` boots an A8 gateway on the
kernel with writable NAND partitions (see below).

Select the images of a site in its group_vars
(`env/<env>/group_vars/<site>.yml`), the dicts are merged
(`hash_behaviour = merge`):

```yaml
gateway_rootfs_tags:
  rpi3: "2.11.0"
  a8: "2.11.0"
```

A single node can use another tag, for a canary or a rollback, in
`nodes-properties.yml`:

```yaml
            custom-1.site1.example.org:
              node_properties:
                gw_type: rpi3
                gateway_rootfs_tag: "2.12.0-rc1"
```

The gateways of a type and site booting an image are computed once by the
`site/host/rootfs_images_nodes` role, a dependency of the roles using them.

## Deployment

### First deployment on a site

The site host needs the read-only NFS export of the images
(`/iotlab/oci`) and the volume of the `nfs` container:

```bash
ansible-playbook playbooks/site/setup_host.yml -l <site>-host \
    --tags configure_nfs,configure_docker
```

`restart_docker` never recreates the `nfs` container (it would lose the
registration of its clients): recreate it once by hand to add the volume,
outside experiments, then power-cycle the gateways of the site (they lose
their NFS root):

```bash
# on the site host
cd /iotlab && docker compose up -d --force-recreate nfs
docker exec nfs exportfs -v | grep -A1 /iotlab/oci
```

### Sites deployed with the previous layout

Before the `oci` layout, the images were in `/iotlab/data/rootfs/<arch>/`
(and `rootfs/open-linux/<arch>/`), boot files in
`/iotlab/data/tftpd/rootfs/`, mounted in the nfs container as
`/iotlab/rootfs`. To move a site: the steps of the first deployment
(`configure_nfs`, `configure_docker`, recreate `nfs`), then deploy the
images again (they are unpacked in the new directories, the links of the
nodes are updated) and reboot the gateways. Then remove the previous
directories, once no gateway runs from them:

```bash
# on the site host
rm -rf /iotlab/data/rootfs /iotlab/data/tftpd/rootfs
```

### Deploy or update the images

After selecting the tags in the inventory:

```bash
export ANSIBLE_CONFIG=conf/<env>/ansible.cfg
ansible-playbook playbooks/site/deploy_rootfs_images.yml -e target_site=<site> --check --diff
ansible-playbook playbooks/site/deploy_rootfs_images.yml -e target_site=<site>
```

With `--check`, the images are only listed, not pulled nor unpacked: the
check shows the DHCP and per-node link changes.

The playbook runs on the site host:

| Role | Effect |
|---|---|
| `deploy_rootfs_images` | pulls each selected image (platform and tag), unpacks a new version, adds the site configuration (below), copies the boot files to the TFTP directory, points the tag links to the version |
| `configure_dhcp` | `filename "<ip>/uImage"` for the A8 gateways booting an image |
| `configure_rpi_netboot` | per-MAC TFTP directory of the Raspberry Pi 5 gateways |
| `setup_nodes` | `image` symlink and `<ip>` TFTP link of each gateway |

Site configuration added to each version (`tasks/site_layer.yml`): root
authorized keys (`admin_authorized_keys`, `servers_authorized_keys`), the
nodes ssh key of root and www-data, the shared gateway sshd host keys, the
serial udev rules of the site and `/etc/hosts`. The same as `upload_yocto`
adds to the Yocto images.

### Segger J-Link software

The openmoteb nodes flash with the Segger tools (`JLinkExe`), which are not
redistributable: they are not in the published images. To add them to the
gateway images of a site, download the Linux ARM packages (`.tgz`) from Segger
on the machine running Ansible, and give one per flavour, the archive or its
extracted directory:

```yaml
gateway_rootfs_jlink_archives:
  debian-armhf: /path/to/JLink_Linux_Vxxx_arm.tgz
  debian-arm64: /path/to/JLink_Linux_Vxxx_arm64.tgz
```

The paths are those of your machine: keep them in `conf/jlink.yml` (a copy
of `conf/jlink.yml.example`, not versioned) and give it to the deployment:

```bash
ansible-playbook playbooks/site/deploy_rootfs_images.yml -e target_site=<site> -e @conf/jlink.yml
```

`deploy_rootfs_images` extracts it in `/usr/local/share/JLink` when it unpacks
an image of that flavour (the content of the top directory of the archive; a
directory is sent as one archive), files owned by root, and fails if there is
no `JLinkExe`. A flavour without one gets no J-Link. The architecture of the
binaries is not checked.

A version is never modified once deployed: the software is only added to a
version unpacked afterwards, so deploy a new tag to get it.

The Yocto gateway images get it the same way: `upload_yocto` extracts the
archive of the `jlink_archive` of each target (`debian-armhf` for a8, rpi2,
rpi3 and rpi4, `debian-arm64` for rpi5, in its defaults) into the unpacked
image, so the images built by iot-lab-yocto don't contain it and can be
published:

```bash
ansible-playbook playbooks/site/setup_host.yml -l <site>-host --tags upload_yocto -e @conf/jlink.yml
```

Unlike a root filesystem version, the image is updated in place on each run.

The deployment fails if an image has no kernel for a gateway type that uses
it (typically an image on an armhf base image built without
`IOTLAB_YOCTO_DIR` for A8 gateways).

`setup_host.yml` also runs `deploy_rootfs_images` (tag
`deploy_rootfs_images`), after `upload_yocto`.

### Raspberry Pi 2/3/4: first stage script on the SD card

Once per gateway whose SD card still has the Yocto script of its model
(`boot.scr.rpi2b`, `rpi3b`, `rpi3bplus`, the boot of the sites before the
generic first stage), before its first boot on an image:

```bash
ansible-playbook playbooks/nodes/uboot/rpi/update_uboot_rpi.yml -l <node fqdn>
```

`update_uboot_rpi.yml` writes the card, then checks it. `check_rpi.yml`
only checks (it mounts the card and writes nothing):

```bash
ansible-playbook playbooks/nodes/uboot/rpi/check_rpi.yml -l <node fqdn>
```

The Raspberry Pi 4 (`gw_detail: rpi4` or `rpi4b`) gets the boot files of
`files/boot-sd-rpi4` and only the generic script, see
[RPI_BOOT_FILES.md](RPI_BOOT_FILES.md).

`rpi_gateway` installs `boot.scr.rootfs` on every gateway, Yocto or image:
afterwards the gateway switches without touching its SD card. This runs on
the gateway, so before rebooting it on the image. `-e
rpi_gateway_model_script=true` installs the Yocto script of their model on the
gateways without a tag instead (rollback).

### A8 bootloader updates (writable NAND)

The A8 kernel of the image mounts the NAND partitions read-only. To update
the bootloader of an A8 gateway (MLO and U-Boot, built from iot-lab-uboot
with `make iotlab-uboot`) or to change its U-Boot environment, boot it on the
kernel with writable NAND partitions, `uImage-mtd-rw`, in the base image of
every armhf image (iot-lab-yocto `make TARGET=a8 build-kernel-mtd-rw`), the
root filesystem is the same.

1. Select it for the node, in `nodes-properties.yml`:

   ```yaml
               a8-1.site1.example.org:
                 node_properties:
                   a8_kernel: mtd-rw
   ```

2. Apply the DHCP configuration (the node now loads `<ip>/uImage-mtd-rw`)
   and reboot the node:

   ```bash
   ansible-playbook playbooks/nodes/add_nodes.yml -e target_site=<site> --tags configure_dhcp
   ```

3. On the gateway, use the NAND tools of the image: `fw_printenv`,
   `fw_setenv` (U-Boot environment, `/etc/fw_env.config`), `flash_erase`,
   `nandwrite`, `nanddump`. `cat /proc/mtd` lists the partitions (mtd0:
   X-Loader, mtd1: U-Boot, mtd2: U-Boot Env, mtd3: Kernel, mtd4:
   Filesystem).

   The procedure to write the first stage (mtd0) is not validated yet: the
   OMAP3 boot ROM reads it with its own ECC scheme, which may differ from the
   one of the Linux NAND driver used by `nandwrite`, and the IoT-LAB U-Boot
   has its own ECC layout. A bootloader the ROM can't read can only be
   recovered with JTAG: validate the procedure on one gateway with a serial
   console (`nanddump` of the current partitions first) before using it on a
   site.

4. Remove `a8_kernel` from the node, apply the DHCP configuration again and
   reboot the node.

`deploy_rootfs_images` fails if a node selects `uImage-mtd-rw` and its
image doesn't have it.

### Reboot the gateways

```bash
ansible-playbook playbooks/nodes/switch/reboot_nodes.yml --limit '<node fqdn>,<node fqdn>'
```

Reboot the gateways that are not in an experiment: a gateway keeps the
version it booted until it reboots.

### Rollback

Select the previous tag (site group_vars, or `gateway_rootfs_tag` of the
node), run `deploy_rootfs_images.yml` again and reboot the gateways. The
previous version is still on the site host unless it was cleaned up. To go
back to Yocto, remove the tag: the gateways get their Yocto links and DHCP
entries back (Raspberry Pi 2/3/4: also run `update_uboot_rpi.yml`).

### Cleanup

Versions no tag points to anymore stay on the site host. Remove them, except
the `rootfs_images_keep` (2) most recent ones, once the gateways have
rebooted on the current versions (a gateway still running a removed version
loses its root filesystem):

```bash
ansible-playbook playbooks/site/deploy_rootfs_images.yml -e target_site=<site> \
    -e rootfs_images_cleanup=true
```

The open Linux versions are cleaned up the same way, except the ones used by
a running experiment ([OPEN_LINUX_ROOTFS.md](OPEN_LINUX_ROOTFS.md)).

The pulled images also stay in the Docker daemon of the site host:
`docker image prune` there.

## Verification

```bash
# deployed versions and tags
ssh -F conf/<env>/ssh_config <site>-host \
    'ls -l /iotlab/data/oci/gw/*/ /iotlab/data/tftpd/oci/gw/*/; cat /iotlab/data/oci/gw/*/*/.complete'

# links of a node
ssh -F conf/<env>/ssh_config <site>-host \
    'ls -l /iotlab/data/images/<ip>/image /iotlab/data/tftpd/<ip>; grep -A1 "<hwaddr>" /iotlab/conf/dhcp/dhcpd.conf'

# exports of the nfs container
ssh -F conf/<env>/ssh_config <site>-host 'docker exec nfs exportfs -v | grep -A1 /iotlab/oci'

# on the gateway, from the site host
ssh root@<ip> 'findmnt /; findmnt /mnt/oldroot; df -h /mnt/oldroot/overlay; systemctl --failed;
    systemctl status iotlab-boot-setup gateway-server; free -m'
curl -s http://<ip>:8080/status
```

`systemctl --failed` should be empty, `findmnt /` shows the overlay and
`free -m` the RAM used by the system and the overlay.

## Limitations and open points

- Validated on hardware: the Raspberry Pi 4 gateways of devsaclay and the
  Raspberry Pi 2B and 3B+ gateways of devstrasbourg boot the image
  (`2.13.0`, 2026-12-09), the A8 gateways of devstrasbourg too. The Raspberry
  Pi 2 and 3 need the generic first stage on their SD card first
  (`update_uboot_rpi.yml`, above): with the Yocto script of their model, or
  a TFTP directory without second stage, U-Boot resets in a loop. Not tried
  yet: the Raspberry Pi 5 gateways.
- A change of a deployed version (the authorized keys of root, kept up to
  date by `deploy_rootfs_images`) reaches a gateway at its next reboot: the
  RAM overlay does not reliably show a change of the NFS root below it.
- The open A8 and Raspberry Pi 3 nodes (`node_a8`, `node_rpi3`) are not
  concerned: they choose their image per experiment, Yocto or root
  filesystem image ([OPEN_LINUX_ROOTFS.md](OPEN_LINUX_ROOTFS.md), Image of
  an experiment).
- Segger J-Link is not in the published images (not redistributable): the
  deployment adds it (`gateway_rootfs_jlink_archives`, Segger J-Link
  software above).
- The LoRa gateway tools (`/opt/lora`) of the Yocto rpi3 images are not in
  the image.
- RAM: everything written outside the NFS mounts stays in RAM (journal and
  gateway logs are limited). The A8 gateways have 256 MB: check `free -m`
  during an experiment on a test gateway.
