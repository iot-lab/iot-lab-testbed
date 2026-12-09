# Open Linux Root Filesystem Images

The open Linux nodes (open A8 nodes, `node-a8-<id>`) can boot a Debian root
filesystem image built as an OCI (Docker) image by iot-lab-open-linux,
as well as a Yocto open image. The images are deployed on the site host
like the gateway images ([GATEWAY_ROOTFS.md](GATEWAY_ROOTFS.md)), the Yocto
builds unpacked once by their upload. Each node of an experiment gets its
own writable root filesystem on top of the deployed version or Yocto build.

The open A8 and Raspberry Pi 3 nodes choose their image per experiment: a
Yocto open image of the site (`yocto:<distro>`), the root filesystem image
(`oci`) where the site deploys one for the node, or an image of the user;
each node has a default (see Image of an experiment). The other open Linux
nodes (Jetson, Raspberry Pi 4 and 5) boot the root filesystem image of their
tag.

## Overview

```
                 site host                                          open A8 node
 +------------------------------------------------------+
 | docker pull fitiotlab/iot-lab-open-linux-iotlab:<tag> |
 | unpack: /iotlab/data/oci/open/debian-armhf/<ver>/     |  read-only, shared
 | boot files: /iotlab/data/tftpd/oci/open/...           |
 |                                                       |
 | experiment start (nfs container, start.py):           |
 |   overlay per node                                    |
 |     lower: deployed version                           |
 |     upper: experiments-rootfs/<exp>/<ip>/upper        |
 |   mounted on /iotlab/images/<ip>/image                |
 |   exported rw to <ip> only                    --NFS-->|  / (NFS root)
 |   ssh keys of the user in /root/.ssh                  |
 +------------------------------------------------------+
     tftp-open-linux: <ip>/uImage (kernel of the image) -->  NAND U-Boot
```

- **Images**: iot-lab-open-linux. `fitiotlab/iot-lab-open-linux-iotlab` is
  the official image, built on `iot-lab-open-linux-base` (open node services:
  shared directory, IPv6, idle firmware of the M3, serial redirection), itself
  built on `iot-lab-linux-base` (netbooted system, kernels, IoT-LAB tools).
- **Kernel**: the node boots the kernel of the deployed image
  (`/boot/iotlab/a8/uImage`), loaded by the U-Boot of its NAND (unchanged)
  from its TFTP directory. Never a kernel selected by a user, never the
  kernel with writable NAND partitions (`uImage-mtd-rw`): the A8 open nodes
  can't be switched to it, unlike the A8 gateways.
- **Root filesystem**: one per node and per experiment, writable, removed at
  the end of the experiment. Two modes (`open_linux_rootfs_mode`):
  - `overlay` (default): overlayfs per node, the deployed version as
    read-only lower layer, the changes of the node in its upper layer. Fast
    to create, uses only the space of the changes.
  - `copy`: full copy of the deployed version per node (`cp -a`, no
    reflinks on the ext4 data partitions: 2.3 GB per node for the official
    image).
- **Experiment setup**: `tools/start_stop_experiment`, run by the site
  manager in the `nfs` container. Python 3 rewrite of the Yocto scripts,
  handling both kinds of nodes. Same interface: the site manager is
  unchanged.

## How it works

### Deployment

`playbooks/site/deploy_rootfs_images.yml` deploys the gateway and the open
Linux images of a site:

| Role | Effect for the open Linux nodes |
|---|---|
| `rootfs_images_nodes` | `open_linux_rootfs_nodes`: open Linux nodes with a tag, their address, type, image platform (`nodes.yml`); readiness of the switch types (`readiness.yml`, Image of an experiment) |
| `deploy_rootfs_images` | pulls each selected image, unpacks a new version in `/iotlab/data/oci/open/<flavour>/<version>/` (version = 12 first characters of the image ID), copies its boot files to `/iotlab/data/tftpd/oci/open/<flavour>/<version>/`, points the tag links to the version |
| `configure_dhcp` | `filename "<ip>/uImage"` for every open A8 node and `filename "<ip>/zImage"` for every open Raspberry Pi 3 node of a ready type (Image of an experiment), with or without a tag (their kernel in their TFTP link) |
| `setup_nodes` | per node with a tag: `/iotlab/data/images/<ip>/rootfs -> /iotlab/oci/open/<flavour>/<tag>` (path in the nfs container), removed for the nodes without; per open A8 and Raspberry Pi 3 node of a ready type: `/iotlab/data/images/<ip>/boot.json` (Image of an experiment) and `/iotlab/data/tftpd/<ip>` created when missing, to the default of the node; the other types: `/iotlab/data/tftpd/<ip> -> oci/open/<flavour>/<tag>/<type>` |

Unlike the gateway images, nothing of the site is added to an open Linux
image (keys, udev rules): its versions are the image as built, the keys
are added per experiment. Only the files written by Docker for the container
are fixed (`.dockerenv`, `/etc/hostname`, `/etc/hosts`). The base version of
the image (`org.iot-lab.linux-base.version` label) is recorded in
`<version>/.base-version`.

`release_experiment` (`playbooks/site/setup_host.yml`, tag
`release_experiment`) deploys the scripts in
`/iotlab/data/images/start_stop_experiment` (`/iotlab/images/...` in the nfs
container), with `start_stop.ini` (LDAP server, `open_linux_rootfs_mode`) and
`authorized_keys` (admin and servers keys, the same as in the gateway
images).

### Experiment start

The site manager runs, in the `nfs` container (ssh, `host_nfs`), as with the
Yocto images:

```
/iotlab/images/start_stop_experiment/start.py <image> <user> <exp_id>_<n> <ip>...
```

`<image>` is the image chosen for the experiment: `default`,
`yocto:<distro>`, `oci`, or the path of an image of the user
(`/iotlab/user-images/...`, User images). An absolute path of another kind
(the Yocto archive the site manager passed before the image choice) is read
as `default`; any other value is invalid: the nodes with a `boot.json` boot
their default, with the reason in the user image log of the experiment.

`start.py`, for each node:

- **node with a boot configuration** (`/iotlab/images/<ip>/boot.json`, open
  A8 and Raspberry Pi 3): resolves the image to its build or version
  (Image of an experiment), points `/iotlab/tftpd/<ip>` to its kernel
  directory, then sets up the root filesystem of the same build or version
  as below. A Yocto build boots like an image version: its unpacked root
  `/iotlab/images/yocto/<distro>/<target>.<image>-<time>/rootfs/` is the
  lower layer (Yocto open images).
- **node booting an image** (`/iotlab/images/<ip>/rootfs` link): resolves the
  tag to its version (a later deployment of the tag doesn't change a running
  experiment), and mounts on `/iotlab/images/<ip>/image`:
  - `overlay`: `mount -t overlay -o lowerdir=<version>,upperdir=.../upper,workdir=.../work,index=on,nfs_export=on,metacopy=off`,
    upper and work in `/iotlab/images/experiments-rootfs/<exp>/<exp_id>/<ip>/`
  - `copy`: copy of the version in
    `/iotlab/images/experiments-rootfs/<exp>/<exp_id>/<ip>/root`, bind mounted

  (`<exp>` the OAR id, `<exp_id>` = `<exp>_<n>` the start group;
  `/iotlab/images/experiments-rootfs/<exp>/` is the disk of the
  experiment, below, mounted first), then writes the ssh keys in `/root/.ssh` of the node root filesystem
  (`home/root/.ssh` on a Yocto build, whose host keys are the key pairs of
  the user).
- **other nodes without boot configuration**: `<image>` is a Yocto archive,
  extracted once in `/iotlab/images/experiments/<exp_id>/`, keys in
  `home/root/.ssh`, bind mounted on `/iotlab/images/<ip>/image` of each of
  these nodes (as before the image choice).
- binds `/iotlab/users/<user>/shared` on `/iotlab/images/<ip>/shared`.
- exports to the node only: `image` (rw, `no_root_squash`, and an `fsid`
  per experiment and node for an overlay: nfsd needs one, an overlay has no
  device uuid), `conf` (ro), `shared` (rw, squashed to the user).

ssh keys: the key pairs of the user (`/iotlab/users/<user>/.ssh/id_*`, from
the ssh frontend), and appended to `authorized_keys` (the keys of the image
are kept): admin and servers keys, the frontend key of the user, the keys
registered on the web portal (LDAP).

### Disk of an experiment

The writes of the nodes of an experiment are capped: before the roots of
its nodes (overlay or copy, Yocto builds, `oci` and user images),
`start.py` creates the sparse file
`/iotlab/images/experiments-rootfs/<exp>.img` (`<exp>` the OAR id) of
`rootfs_experiment_size` (10G by default, 1G to 15G), formats it
(`mkfs.ext4 -q -F -E lazy_itable_init=1,lazy_journal_init=1 -m 0`, a few
seconds), loop mounts it (`mount -o loop`) on
`/iotlab/images/experiments-rootfs/<exp>/` and turns direct I/O on for its
loop device (`losetup --direct-io=on`: the writes of the overlays are not
cached twice, by the ext4 of the disk and by the file; cached I/O when the
kernel refuses it). The upper and work directories (or the copies) of the
nodes go in `<exp>/<exp_id>/<ip>/`. The site manager starts the nodes of
an experiment in start groups (`<exp>_<n>`, one per Linux distribution or
image, up to about 5): the first creates the disk, the others use it, all
under a lock (`experiments-rootfs/.disks.lock`). All the nodes of the
experiment share it: once it is full, a write on any of them fails with
"No space left on device". The site host disk is no longer filled by one
experiment.

If the disk can't be set up (disk of the site host full, `mkfs.ext4`
error, no free loop device), no node of the start group on an overlay is
set up: "<node>: not set up: no disk for the root filesystems of the
experiment on the site" in the user image log, "disk of the experiment not
set up" in the script log; never a fallback to a plain directory. The
same for a node whose disk is no longer mounted when its root is set up
(checked again before its directory is created). The
nodes on the Yocto tree of the experiment (no `boot.json`) don't use it.

Loop devices: the `/dev` of the privileged nfs container is a copy of the
one of the host at its creation; the loop devices the kernel creates later
(`/dev/loop-control`, one more for each disk once the existing ones are
busy) are not in it. Before each mount, `start.py` creates the missing
`/dev/loop0` to `/dev/loop<N-1>` in the container (block devices 7:<i>,
`rootfs_experiment_loop_devices`, 128 by default); the kernel still picks
the free device. The `loop` module must be loaded on the site host before
the nfs container is created (`/dev/loop-control` in its copy of `/dev`):
`configure_nfs` loads it and makes it load at boot
(`community.general.modprobe`, `persistent: present`, a file in
`/etc/modules-load.d/`), before `configure_docker` and `restart_docker`.
Check it on each site host, `lsmod | grep loop` (or
`ls /sys/module/loop`, built in), and `docker exec nfs ls -l
/dev/loop-control`.

Disk budget per site: the shared images (the deployed OCI versions and the
unpacked Yocto builds, about 25 GB) plus the cap (10 GB) times the
experiments running at once on the open Linux nodes of the site (one disk
per experiment, whatever its start groups). The files are sparse: an
experiment uses what its nodes write.

Free space: `start.py` creates a new disk only if the filesystem of
`experiments-rootfs` has the disk size plus `rootfs_experiment_free_margin`
(20G by default) available (`statvfs`, as `df`); a start group reusing the
disk of its experiment is not checked. Otherwise the overlay nodes of the
start group are not set up: "<node>: not set up: not enough disk space on
the site for the root filesystems of the experiment" in the user image
log, the free and needed bytes in the script log. The disks are sparse:
the running ones may still grow up to their size, the margin is a safety
net for that, not a reservation.

### Boot of the node

The site manager powers the node on, as before:

1. DHCP: `filename "<ip>/uImage"` (A8) or `"<ip>/zImage"` (Raspberry Pi
   3), root path `/iotlab/images/<ip>/image`, for every open A8 and
   Raspberry Pi 3 node.
2. The NAND U-Boot of the A8 loads `<ip>/uImage` from `tftp-open-linux`
   (same TFTP directory as the gateways). The boot script of the SD card of
   the Raspberry Pi 3 (the one of their Yocto image) loads `rpi3/<file>`
   (kernel, device tree): `tftp-open-linux` maps it to `<client ip>/<file>`
   (`--map-file /etc/tftpd.map`, rule `r ^rpi3/(.*) \i/\1`,
   `configure_docker`). `<ip>` is the link set by `start.py`: the kernel of
   the Yocto build or of the deployed version of the image of the
   experiment (Image of an experiment).
3. The kernel mounts the root filesystem over NFS (`root=/dev/nfs ip=dhcp`),
   writable: the `/sbin/init` of the image starts systemd directly (no RAM
   overlay, unlike the gateways).
4. Image services: `iotlab-boot-setup` (DNS, hosts, chrony, `conf` mount on
   `/var/local/config`, host name), `iotlab-ssh-hostkeys` (host keys
   generated at the first boot of the experiment, kept until its end),
   `iotlab-open-node-setup` (`/root/shared`, IPv6 from `conf/ipv6`),
   `iotlab-flash-idle` (idle firmware on the M3, `conf/linux_open_node_type`),
   `iotlab-serial-redirection` (M3 serial port on TCP port 20000).

### Experiment stop

`stop.py` (same arguments): unexports the node directories, unmounts
`shared` and `image` (lazy), removes `experiments/<exp_id>` and the
directory of the start group on the disk, `experiments-rootfs/<exp>/<exp_id>`
(the upper layers, Yocto builds included). The last start group of the
experiment (no root of a node mounted from the disk any more) then
unmounts the disk (lazily if still busy; the loop device is detached with
the unmount, or once released), deletes `experiments-rootfs/<exp>.img` and
the mount point. The TFTP link of the nodes with a `boot.json` points back
to their default. A disk that can't be unmounted is kept (error in the
script log). An experiment started before the disks (plain directory
`experiments-rootfs/<exp_id>`) is removed as before.

Missed stop: `start.py` on a node still set up for a previous experiment
(stop never run) unmounts and unexports that root, then unmounts and
deletes the disk of that experiment once no other node has its root on it.
At the start of the nfs container, before sshd, `cleanup_disks.py`
(supervisor program `cleanup-disks`) deletes the disks no longer mounted
(their mounts went with the previous container) and their mount points. The journal of the nodes is copied for the user, not on a Yocto
build (journal in memory).

### Yocto open images

`upload_yocto` (`tasks/open.yml`, tag `yocto_open`) puts each Yocto open
build of the site in its own directory,
`/iotlab/data/images/yocto/<distro>/<target>.<image>-<time>/`: the boot
files of the target (kernel first, `boot.scr` and `uEnv.txt` for the
Raspberry Pi 3), the root archive unpacked once in `rootfs/` (`tar
--numeric-owner --xattrs`, permissions and device nodes kept, as the OCI
versions of `deploy_rootfs_images`), and `.complete` written last. The
build is assembled in `<build>.new/` (root unpacked in `rootfs.new`, then
renamed) and renamed once complete: a half-unpacked tree is never
published. The archive is removed once unpacked (the kernel check reads
the local download). `<distro>/<target>` links to the current build. A
build complete before its root was unpacked (archive and `rootfs.tar.gz`,
layout of before) gets its `rootfs/` in place at the next upload; if that
fails, its `.complete` is removed (warning) and the next run uploads it
again.

A node booting `yocto:<distro>` boots like an image version: an overlay
per node with the `rootfs/` of the build resolved at the start as lower
layer and its own upper layer (same options, NFS `fsid` per experiment and
node, `copy` fallback of `open_linux_rootfs_mode`), removed at the stop.
No extraction per experiment and no tree shared by the nodes: two nodes of
one build share the lower layer, not their writes (`/root/shared` is the
shared directory). `start.py` and the readiness of a type
(`rootfs_images_nodes`) require `.complete`, the kernel and `rootfs/`.
The cleanup of `upload_yocto` keeps a build a TFTP link of a node points
into or an overlay of the nfs container has as lower layer.

Disk: one unpacked tree per distro and target, about 1 GB each (plus the
previous builds a running experiment keeps), the upper layers of the
nodes (their writes) on the disk of their experiment (Disk of an
experiment). At most 2 distros per site.

## Inventory

`env/common/group_vars/all/open_linux_rootfs_vars.yml`:

- `open_linux_rootfs_image`: image name,
  `fitiotlab/iot-lab-open-linux-iotlab`
- `open_linux_rootfs_tags`: tag per node type; by default every
  type (`a8`, `rpi3`, `jetson-nano`, `jetson-orin`) has `1.0.5`, pulled on
  the sites having nodes of the type. For the open A8 and
  Raspberry Pi 3 the tag offers the image (`oci`), it no longer makes it
  the default (`open_linux_default_images`)
- `open_linux_rootfs_targets`: inventory group, platform, flavour (directory
  of the base image family) and bootloader of each node type (`a8`:
  `node_a8`, `linux/arm/v7`, `debian-armhf`, `uboot-nand`; `rpi3`:
  `node_rpi3`, `linux/arm/v7`, `debian-armhf`, `uboot-sd-legacy`, same image
  as the A8)
- `open_linux_rootfs_mode`: `overlay` or `copy`; with `copy`, the copies
  of the nodes (2.3 GB each for the official image) count in the disk of
  the experiment
- `rootfs_experiment_size`: size of the disk of an experiment (Disk of an
  experiment), `10G` by default, a `truncate` size; 15G at most to start
  with (`release_experiment_max_size`, asserted by `release_experiment`)
- `rootfs_experiment_loop_devices`: loop device nodes created in the nfs
  container (128)
- `rootfs_experiment_free_margin`: free space left beyond a new disk (Disk
  of an experiment), `20G` by default, 0 or more

`env/common/group_vars/all/open_linux_images_vars.yml` (linked in
`env/<name>/group_vars/all` as the other shared files, README.md):

- `open_linux_switch_targets`: the types choosing their image per
  experiment, their inventory group, OAR archi and kernel (`a8`:
  `node_a8`, `a8`, `uImage`; `rpi3`: `node_rpi3`, `rpi3`, `zImage`)
- `open_linux_default_images`: default image per type, `yocto:walnascar`
  for `a8` and `rpi3` (dunfell and oci are options);
  per node `node_properties.open_linux_default_image`
- the Yocto distros of the site are `yocto_open_distros` (`yocto_vars.yml`,
  `[walnascar, dunfell]` by default, 2 at most: asserted by
  `download_yocto`, `upload_yocto` and `rootfs_images_nodes`); the targets
  are derived from the nodes of the site, `yocto_open_site_distros`: the
  types of `yocto_open_targets` with nodes on the site (group, archi and
  gw_type of `open_linux_rootfs_targets`, nodes with `production: NO` not
  counted: Saclay `a8`, Grenoble `a8` and `rpi3`, a site without open A8
  gets no A8 image), each with the distros that build it. Only these are
  downloaded and uploaded; the site manager offers those of a ready type
  that are on the site host (a configured distro not uploaded is not
  offered, with a warning of the deployment).

Select the image of a site in its group_vars
(`env/<env>/group_vars/<site>.yml`, dicts merged):

```yaml
open_linux_rootfs_tags:
  a8: "1.0.0"
```

Or a single node (canary, rollback), in `nodes-properties.yml`:

```yaml
            node-a8-1.site1.example.org:
              node_properties:
                open_linux_rootfs_tag: "1.0.0-rc1"
```

The tags are the tags of `fitiotlab/iot-lab-open-linux-iotlab`
(iot-lab-open-linux, `make push-open-linux-iotlab TAG=<tag>`, built with the
A8 kernels: `IOTLAB_YOCTO_DIR`).

## Image of an experiment

The open A8 nodes (`node_a8`) and Raspberry Pi 3 nodes (`node_rpi3`)
switch their boot per experiment: kernel and root filesystem come from the
same Yocto build or image version, so that the modules match the kernel.

A type switches on a site once it is ready (`rootfs_images_nodes`,
`readiness.yml`, read only, at every deployment): the nfs container exists with the
`/iotlab/tftpd` volume (a new site switches at its second deployment, once
`restart_docker` created the container), and the effective default of every node of the type is
on the site host (the Yocto build complete with its kernel and its
unpacked `rootfs/`, or the deployed version with the kernel of the
target, see Default image below).

The readiness is computed on the images of the run: `rootfs_images_nodes`
runs once per play as a dependency of its first role among
`deploy_rootfs_images`, `configure_dhcp`, `configure_rpi_netboot`,
`setup_nodes`, `configure_docker` and `configure_site_manager`, then
`upload_yocto` (`open.yml`) and `deploy_rootfs_images` compute it again at
their end (`readiness.yml`) when it already ran. `setup_host.yml` runs
`configure_dhcp` after `download_yocto`, `upload_yocto` and
`deploy_rootfs_images` (`playbooks/local/setup.yml`: the Yocto open
images in its `pre_tasks`), so that a Yocto build uploaded or a tag
deployed in the run makes its type ready for `configure_dhcp`,
`setup_nodes`, `configure_docker` and `configure_site_manager` of that
same run, not at the next one.

Then `setup_nodes` writes, for
every node of the type at once, the boot configuration
`/iotlab/data/images/<ip>/boot.json`:

```json
{"target": "a8", "kernel": "uImage", "default": "yocto:walnascar", "yocto": ["walnascar", "dunfell"], "oci": true}
```

- `target`: directory of the boot files in the Yocto builds and in the
  image versions; `kernel`: the file of the DHCP filename
- `default`: `open_linux_default_images[<type>]` or
  `node_properties.open_linux_default_image`; `setup_nodes` fails when it
  is not one of the offers of the node
- `yocto`: `yocto_open_site_distros[<type>]` of the site; `oci`: the node has a
  tag (its `rootfs` link)

Default image: the configured default of a node is
`node_properties.open_linux_default_image`, else
`open_linux_default_images[<type>]`. Its effective default, the `default`
of `boot.json` and of the offers of the site manager:

1. the configured default when it is on the site host (`yocto:<distro>`:
   the build uploaded by `upload_yocto`, complete, with its kernel and
   its unpacked `rootfs/`; `oci`: the deployed version of its tag with the
   kernel of the target);
2. else `oci` when the node has a tag (`open_linux_rootfs_tags[<type>]` or
   `node_properties.open_linux_rootfs_tag`) whose version is deployed with
   the kernel of the target: the deployment warns, naming the type, the
   nodes and the Yocto default not on the site. Once the build is
   uploaded, the next deployment makes it the default again (`boot.json`;
   the TFTP link of an idle node moves at the end of its next experiment);
3. else the node is not resolved and its type not ready (below).

A site that booted the IoT-LAB OCI image on its open A8 before the image
choice (a tag, no Yocto build uploaded) thus switches with the default
`oci`: the users never get a "site default" they can't name. The type
default offered to the users (`open_linux_images_by_archi`) follows the
same rule: `open_linux_default_images[<type>]` when its Yocto distro is on
the site host, else `oci`.

A type never switched on the host (no `boot.json` for any of its nodes)
and not ready keeps the boot of before the image choice, with a warning of
the deployment naming the reason, never a failure: no `boot.json`, DHCP
`filename "uImage"` for an A8 without tag (`"<ip>/uImage"` and the tag link
with one), `"uImage"` for a Raspberry Pi 3, no remap rule in
`tftp-open-linux` (the Raspberry Pi 3 load the shared `rpi3/` directory).
A type already switched (a `boot.json` on the host) that is no longer
ready fails the deployment (`check_switched.yml` of `rootfs_images_nodes`,
at the start of `configure_dhcp`, `setup_nodes`, `configure_docker` and
`configure_site_manager`, on the readiness of that time: not before the
images of the run are on the host), naming the nodes whose default is not on the
site with no `oci` fallback, or the missing nfs volume (a switched type
whose Yocto default is gone but whose nodes have a deployed version stays
switched, default `oci`, with the warning): going back silently would take the
`boot.json` of nodes in experiments (their `stop.py` resets the TFTP link
from it). Upload or deploy the default again, or change the default.

The site manager gets the offers per OAR archi (`open_linux_images_by_archi`,
`rootfs_images_nodes`) and passes the image of the experiment as the first
argument of `start.py` and `stop.py` (Experiment start).

TFTP link `/iotlab/data/tftpd/<ip>` (`/iotlab/tftpd/<ip>` in the nfs
container), relative to the TFTP root:

- `yocto/<distro>/<target>.<image>-<time>`: the build `upload_yocto`
  points `/iotlab/data/images/yocto/<distro>/<target>` to, resolved at the
  start of the experiment. `tftp-open-linux` sees the builds in
  `/var/tftpd/yocto` (volume of `/iotlab/data/images/yocto`, read only).
- `oci/open/<flavour>/<version>/<target>`: the deployed version of the node
  (never the tag: a new deployment doesn't move the kernel of a running
  experiment).

`start.py` sets it before the mounts, `stop.py` back to the default. A
choice the node can't boot (not offered, not uploaded, not deployed) falls
back to the default (an image of the user first to the IoT-LAB OCI image of
the site, `oci`, when the node offers it), with the reason in
`~/.iot-lab/<exp_id>/log/user-image.log`. `setup_nodes` creates the link
only when it is missing (first deployment, `ln -s` without `-f`), to the
default resolved again to its current build or version, never under a
running experiment. The cleanups of `upload_yocto` and of
`deploy_rootfs_images` keep the builds and versions a link names. These
nodes never get the `idle` marker.

### Switch of a site

`restart_docker` does not recreate the nfs container but restarts it in
place: the restart loses the mounts made in the container (disks of the
experiments, overlays) and `cleanup_disks.py`, at its start, then deletes
the `.img` of the running experiments. Run `restart_docker` (and a full
deployment, which ends with it) only in a window without experiments on
the open Linux nodes of the site; outside such a window, deploy with
`--tags setup_nodes,configure_site_manager` and recreate only the site
manager (`docker compose -f /iotlab/docker-compose.yml up -d --no-deps
--force-recreate site-manager` on the site host); when the map file changes,
add the `configure_docker` tag and recreate `tftp-open-linux` the same way;
when the DHCP configuration changes, add the `configure_dhcp` tag (its
handler restarts `dhcp`). The `/iotlab/tftpd` volume comes with a
recreation by hand, which drops every export, so in a window without
experiments too. Until then the types are not ready and nothing changes.

1. Private inventory: link `open_linux_images_vars.yml` (README.md); the
   Yocto targets follow the open nodes of the site, `yocto_open_distros`
   (a list, 2 distros at most) only if the site differs from the default.
2. Images, scripts and compose file, nothing changes for the running nodes
   (the types are not ready: the nfs container lacks the volume). The
   scripts are deployed only once the running nfs container has the disk
   tools (`python3`, `mkfs.ext4`, `losetup`, `/dev/loop-control`): before
   its recreation, `release_experiment` warns "nfs container not recreated
   yet: scripts deployed at the run after the recreation" and leaves the
   scripts of the site unchanged; step 4 deploys them.

   ```
   ansible-playbook playbooks/site/setup_host.yml -l <site>-host \
       --tags download_yocto,upload_yocto,release_experiment,configure_nfs,configure_docker
   ```

3. Window without experiments, before the experiments resume, steps 3 and 4
   together. On the site host, recreate the nfs container (`idle.py --all`
   restores the idle nodes at its start; an nfs image with `mkfs.ext4` and
   `losetup`, Prerequisites, and the container sees the loop devices of
   the host at its creation) and check it:

   ```
   docker compose -f /iotlab/docker-compose.yml up -d --no-deps --force-recreate nfs
   docker inspect --format '{{ json .Mounts }}' nfs | grep /iotlab/tftpd
   ```

4. One full deployment, `--check --diff` first: the ready types switch
   (`boot.json`, links, DHCP, the map file of `tftp-open-linux`, recreated by
   `restart_docker` at the end):

   ```
   ansible-playbook playbooks/site/setup_host.yml -l <site>-host
   ```

   Check: no "keep their boot of before the image choice" warning,
   `boot.json` of every open A8 and Raspberry Pi 3 node, their
   `/iotlab/data/tftpd/<ip>` links, `filename "<ip>/uImage"` and
   `"<ip>/zImage"` in `/iotlab/conf/dhcp/dhcpd.conf`, the `rpi3` rule in
   `/iotlab/conf/tftp/open-linux.map`.

A default uploaded later (step 2 skipped a distro) switches its type at the
next deployment; the map file only changes `tftp-open-linux` when
`restart_docker` recreates it.

## Prerequisites

### nfs container image with python3

The scripts are Python 3 (`python3-ldap` for the web portal keys), the
current `fitiotlab/iot-lab-nfs` image is Debian 10 with Python 2 only.
`release_experiment` checks the configured image
(`fitiotlab/iot-lab-nfs:{{ docker_nfs_version }}`) and fails without
touching the scripts of the site if it can't run them, so a site keeps its
Python 2 scripts until its nfs image is updated.

The image is built from `docker/nfs`. Its package installation
becomes:

```dockerfile
RUN apt-get update && apt-get install -y --no-install-recommends \
        libnss-ldap \
        nfs-kernel-server \
        openssh-server \
        python3 \
        python3-ldap \
        supervisor \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*
```

(Python 3.7 or later, tested with 3.7 and 3.14.) Then, on the site host:

```bash
ansible-playbook playbooks/site/setup_host.yml -l <site>-host \
    --tags configure_docker -e docker_nfs_version=<tag>
docker compose -f /iotlab/docker-compose.yml up -d --no-deps --force-recreate nfs
ansible-playbook playbooks/site/setup_host.yml -l <site>-host --tags release_experiment
```

(the `docker compose` command on the site host: `restart_docker` restarts
the nfs container in place, with its old image). Recreating the nfs
container is visible to the gateways and the running experiments: do it
outside experiments. `release_experiment` also checks the running nfs
container and deploys the scripts only once it has the disk tools (the
run after the recreation).

The disk of an experiment needs `mkfs.ext4` (`e2fsprogs`) and `losetup`
(`mount`) in the image, installed explicitly by `docker/nfs/Dockerfile`
(not in every Debian base image), and the loop devices: the nfs container
is `privileged: true` in the compose files of the sites and of the local
testbed (unchanged). `release_experiment` checks the commands in the image
with python3. A leftover disk, if one is ever left (`cleanup_disks.py`
removes the unmounted ones at the start of the container), is removed on
the site host, in a window without the experiment:

```
docker exec nfs sh -c 'grep experiments-rootfs /proc/self/mountinfo; ls -l /iotlab/images/experiments-rootfs/; losetup -l'
docker exec nfs umount /iotlab/images/experiments-rootfs/<exp>
docker exec nfs rm /iotlab/images/experiments-rootfs/<exp>.img
docker exec nfs rmdir /iotlab/images/experiments-rootfs/<exp>
```

After a lazy unmount (disk busy at the stop), `losetup -l` in the
container shows the loop device with a `(deleted)` backing file: the
space is freed when the kernel releases it. Once nothing uses it any more
(no node root, nfsd restarted), `docker exec nfs losetup -d /dev/loop<N>`
detaches it.

### overlay over NFS

The `overlay` mode needs, on the site host kernel: overlayfs with
`nfs_export` (Linux 4.16 and later) and the `overlay` module loaded
(`lsmod | grep overlay`, normally loaded on demand by the mount in the
privileged nfs container). Validate it on a test site first (below); use the
`copy` mode where it doesn't work.

## Deployment

### First deployment on a site

1. Update the nfs image and deploy the scripts (Prerequisites).
2. If the site has no gateway images yet: the read-only export and volume of
   `/iotlab/oci` ([GATEWAY_ROOTFS.md](GATEWAY_ROOTFS.md#first-deployment-on-a-site)).
3. Select a tag for one node, deploy:

   ```bash
   export ANSIBLE_CONFIG=conf/<env>/ansible.cfg
   ansible-playbook playbooks/site/deploy_rootfs_images.yml -e target_site=<site> --check --diff
   ansible-playbook playbooks/site/deploy_rootfs_images.yml -e target_site=<site>
   ```

   With `--check`, the images are only listed (not pulled nor unpacked),
   with the DHCP and per-node link changes.

4. Submit an experiment with the node: it boots the image (open A8 and
   Raspberry Pi 3: with `image=oci`, their default stays
   `open_linux_default_images`, Image of an experiment).

The open Linux nodes boot the deployed version at their next experiment, no
reboot to schedule. The deployment fails if the image has no A8 kernel
(image built without `IOTLAB_YOCTO_DIR`).

### Validation on a test site

On a test site, with a tag on one open A8 node (`node-a8-1` here),
during an experiment on it:

```bash
# deployed version, links of the node, DHCP
ssh -F conf/<env>/ssh_config <site>-host \
    'ls -l /iotlab/data/oci/open/debian-armhf/ /iotlab/data/images/<ip>/rootfs /iotlab/data/tftpd/<ip>/;
     cat /iotlab/data/oci/open/debian-armhf/*/.complete /iotlab/data/oci/open/debian-armhf/*/.base-version;
     grep "<hwaddr>" /iotlab/conf/dhcp/dhcpd.conf'

# overlay and exports of the node, script logs
ssh -F conf/<env>/ssh_config <site>-host \
    'docker exec nfs findmnt /iotlab/images/<ip>/image; docker exec nfs exportfs -v | grep -A1 <ip>;
     docker logs --tail 50 nfs 2>&1 | grep -i experiment'

# on the node (ssh from the ssh frontend as the user, or from the site host)
ssh root@node-a8-1 'cat /etc/os-release | head -2; uname -r; findmnt /; findmnt /root/shared;
    systemctl --failed; systemctl status iotlab-flash-idle iotlab-serial-redirection; ip -6 addr; free -m'
```

Expected: Debian trixie, `/` on NFS, an empty `systemctl --failed`, the
user shared directory mounted, the IPv6 address of the node.

Overlay over NFS, to validate on the node before using the `overlay` mode in
production:

- `apt-get update && apt-get install -y <package>`, reboot the node
  (`iotlab-node --reboot -l <site>,a8,<id>`): the package is still there, the ssh host keys
  didn't change.
- Two nodes of the same experiment: a file written on one is not on the
  other.
- Directory renames: with `nfs_export`, renaming a directory of the image
  (lower layer) fails with `EXDEV`, `mv` and package upgrades fall back to
  copy and delete. Check usual workflows: `apt-get upgrade`, `pip install`,
  building in `/root`.
- Stop the experiment while the node runs: the node loses its root
  filesystem (stale NFS handle), as with Yocto, and the next experiment
  starts clean.
- Performance against a Yocto experiment: boot time (power on to ssh), an
  `apt-get install`, `dd if=/dev/zero of=/root/f bs=1M count=200`. The extra
  lookups of the overlay are negligible next to the 100 Mbit/s network of
  the A8; the first write of a file of the image copies it to the upper
  layer (copy up), once.

If one of them fails, set `open_linux_rootfs_mode: copy` in the site
group_vars and run `release_experiment` again.

### Rollback

Remove the tag (node or site), run `deploy_rootfs_images.yml` again: the
open A8 and Raspberry Pi 3 nodes no longer offer `oci` (`boot.json`, no
`rootfs` link), their default must then be a Yocto distro (checked by
`setup_nodes`). A running experiment keeps its root filesystem until it
stops.

### Cleanup

As for the gateway images (GATEWAY_ROOTFS.md, Cleanup), the same command
also removes the open Linux versions no tag points to anymore, keeping the
`rootfs_images_keep` most recent ones. A version mounted as lower layer of
a running experiment overlay is never removed (checked in the nfs
container), nor a version the TFTP link of an open A8 or Raspberry Pi 3
node names (`oci/open/<flavour>/<version>/<target>`). Copies (`copy` mode)
don't depend on the version.

## Linux nodes without gateway (PoE)

Open Linux nodes of the `node_custom` group with `gw_type: none`: nothing
sits in front of them, no gateway, no control node, no serial console. They
are powered by a PoE port of the switch (with a splitter) and boot over the
network. Their type of `open_linux_rootfs_targets` is selected by their
archi and `gw_type: none` (OAR property `gw_type`, which also selects the
`PoeLinuxNodeDriver` of the site manager):

| Type          | archi                  | Image                                      | Boot                                   | Docker |
|---------------|------------------------|--------------------------------------------|----------------------------------------|--------|
| `jetson-nano` | `jetson-nano:<GPU>`    | `iot-lab-open-linux-jetson-nano` (Ubuntu 18.04, Jetson Linux R32) | U-Boot of the board, scripts of the image (no SD card) | yes |
| `jetson-orin` | `jetson-orin:<GPU>` | `iot-lab-open-linux-jetson-orin` (Ubuntu 22.04, Jetson Linux R36) | UEFI PXE, GRUB of the image (`uefi-pxe`) | yes |
| `rpi4`        | `rpi4:<radio or none>` | `iot-lab-open-linux-iotlab` (armhf)        | U-Boot of the SD card (`uboot-sd`)     | yes    |
| `rpi5`        | `rpi5:<radio or none>` | `iot-lab-open-linux-iotlab` (arm64)        | EEPROM netboot (`eeprom-netboot`)      | yes    |

The Jetson type is the one tested; the Raspberry Pi types reuse
the boot chains of the Raspberry Pi gateways, not tested yet as open nodes.

Inventory (`node-custom-<id>`, `10.0.<subnet + 6>.<id>`; `custom-<id>` must
not be a gateway with an open Linux node):

```yaml
        <site>_nodes_node_custom:
          hosts:
            node-custom-7.<site>.<dns.domain>:
              node_properties:
                archi: jetson-nano:maxwell   # or jetson-orin:ampere, rpi4:none, rpi5:none
                gw_type: none          # no gateway: PoE powered (power command)
                cn_type: 'no'
                power_control: '1'     # start, stop, reset: power command
                custom_id: '7'
                node_id: '7'
                hwaddr: <MAC of the board>
                midspan_ip: <switch>
                midspan_port: '<port>'
                midspan_stack: '<stack>'
                ...
```

and a tag, required (no Yocto image to fall back to):

```yaml
open_linux_rootfs_tags:
  jetson-nano: "<tag>"
  rpi4: "<tag>"          # iot-lab-open-linux-iotlab, as the a8 type
```

A `gw_type: none` node with the archi of one of these types in another
group (e.g. `custom`, the gateways) is an error of the deployment. The
OAR property `gw_type` is written by `setup_oar_resources` (`add_nodes`).

### Boot of the Jetson

- DHCP: no `filename`. The U-Boot of the board, without SD card, falls
  through to its network boot targets: the PXE one finds no configuration,
  the dhcp one loads `boot.scr.uimg` from the TFTP root
  (`/iotlab/data/tftpd`, linked by `setup_nodes`), the first stage script
  of the image, the same for every node and version. It runs the second
  stage of the node, `<ip>/boot.scr` (boot files of its image), which loads
  `<ip>/initrd` and `<ip>/Image`, checks them against their CRC32 (computed
  when the image is built) and loads them again on a failure or a mismatch:
  the TFTP transfers of the U-Boot of the board lose packets, and a
  damaged kernel hangs the board. After 5 attempts the board resets
  instead of stopping at the U-Boot prompt. NFS root
  `/iotlab/images/<ip>/image` from the DHCP root-path, with `nolock` (the
  NVIDIA initrd mounts the root with mount.nfs, without rpc.statd). The
  device tree is the one of the boot firmware.
- The board must have nothing bootable of its own: U-Boot tries the SD
  card and the internal eMMC before PXE. A production module (P3448-0002,
  `900-13448-0020`) has a 16 GB eMMC with a preinstalled Jetson Linux that
  boots instead of the image (its own host key, root asks for a password).
  Remove the SD card, and on an eMMC module rename
  `/boot/extlinux/extlinux.conf` of the eMMC system (or set
  `boot_targets` in U-Boot, serial console): U-Boot then falls through to
  PXE. `tcpdump -ni brnodes 'ether host <mac> or host <ip>'` on the site
  host shows how far the boot goes (DHCP, TFTP `RRQ`, NFS).

### Boot of the Jetson Orin

- DHCP filename `<ip>/grubaa64.efi`: the PXE client of the UEFI firmware
  of the board (QSPI flash) loads the GRUB of the image from the TFTP
  directory of the node. Its embedded first stage runs `<ip>/grub.cfg`,
  which loads `<ip>/Image` and `<ip>/initrd` over TFTP and boots the
  kernel through its EFI stub, with the device tree of the firmware: the
  board must be flashed with the Jetson Linux release of the image (R36.4,
  JetPack 6.2).
- Kernel command line: `root=/dev/nfs nfsroot=<root-path>,tcp,nolock
  ip=:::::eth0:on`. The DHCP `root-path` option is read by GRUB
  (`net_<interface>_rootpath`). The Ethernet drivers are modules: the
  NVIDIA initrd loads them, runs dhclient on `eth0` and mounts the NFS
  root; the kernel itself doesn't configure the network, so
  `iotlab-boot-setup` gets the DNS servers from a DHCP request that
  configures nothing.
- The firmware boots USB, NVMe and SD devices before the network, and
  tries HTTP boot and PXE over IPv6 before PXE over IPv4 (about 1.5 min
  lost per boot). Once per board, with no storage device on it: on the
  debug UART console (115200 8N1), ESC at power on, *Boot Maintenance
  Manager* > *Boot Options* > *Change Boot Order*, `UEFI PXEv4` first,
  save. `efibootmgr` from Linux doesn't last: the firmware re-creates and
  re-sorts its network entries at each boot. A firmware (QSPI) update
  probably resets the order: check it after an update.
- Not tested on a board yet.
  Tested under QEMU (virt machine, edk2 firmware with PXE): UEFI PXE, both
  GRUB stages with a root-path on another server than TFTP, kernel EFI
  stub, NVIDIA initrd NFS mount, systemd, `iotlab-boot-setup`, ssh. Not
  covered there: the device tree of the board firmware, the Ethernet
  drivers as modules (the QEMU network driver is built in), the Tegra
  services.

### Restrictions of the experiments (UEFI nodes)

Users are root on their nodes. On the UEFI nodes (Jetson Orin), changing the
boot order or disabling network boot from Linux would leave the node unable
to boot from the testbed until someone reaches it. The kernel command line
and the initrd come from the TFTP server, not from the user image: the
experiments boot with `efi=noruntime` (no firmware runtime services: no
firmware variable changes, no firmware updates from Linux) and without
kexec (disabled by the initrd before the root filesystem starts).

The idle root filesystem is not restricted, for the administrators
(`efibootmgr`): the experiment scripts write
`/iotlab/data/tftpd/iotlab-state/<ip>.cfg` (mounted in the nfs container on
`/iotlab/tftpd-state`) when they set up the idle root filesystem, and
remove it at the start of an experiment. No file: restricted.

Limits: NVIDIA's kernel has no lockdown, does not enforce module
signatures and has `/dev/mem`: a determined root user can still reach the
hardware.

### Boot of the Raspberry Pi 4 and 5

- Raspberry Pi 4 (`uboot-sd`): the SD card of the Raspberry Pi gateways
  (`roles/nodes/rpi_gateway`: U-Boot and its first stage script). DHCP
  filename `<ip>/zImage`, the first stage script loads `<ip>/boot.scr`, the
  second stage script of the image (`rpi4` boot files: kernel, device
  trees, `uEnv.txt` overlays). The kernel command line has `ro`: the init
  of the image remounts the root of the experiment read-write (writable
  export), no RAM overlay.
- Raspberry Pi 5 (`eeprom-netboot`): the EEPROM bootloader, `BOOT_ORDER`
  with network boot and `TFTP_PREFIX` per MAC address, as the gateways. The
  open node subnet gets the "Raspberry Pi Boot" DHCP vendor option when a
  node of this type is in the site; `configure_rpi_netboot` links the
  per-MAC TFTP directory to the `rpi5` boot files of the image
  (`oci/open/...`) and writes its `cmdline.txt`.
- `configure_sm_power_boot_delays` (site manager, per archi): 30 s of
  silence for these boards, not measured yet.

### All the nodes without gateway

- The node always boots its image, also outside the experiments: the ports
  stay powered as for every node, and the OAR ping checker sees an idle
  node alive (a dead board becomes Suspected).

### Idle root filesystem

`setup_nodes` writes the `idle` marker in `/iotlab/images/<ip>/`. Outside
the experiments the node runs on an idle root filesystem: an overlay on the
deployed version with the admin and servers keys only
(`experiments-rootfs/idle/<ip>`), exported to the node.

- `start.py` leaves it (unexport, unmount, removal) and sets up the root
  filesystem of the experiment, as for the A8 nodes.
- `stop.py` removes the root filesystem of the experiment and sets up a new
  idle one: nothing of the user remains.
- ssh host keys: the same in all the root filesystems of a node (idle and
  experiments), generated once by the scripts in
  `/iotlab/images/<ip>/ssh-host-keys/` (not exported) and copied in each,
  so that `known_hosts` stays valid across the reboots. A user, root on the
  node during an experiment, can read them: they identify the node, not a
  secret of the site (the Yocto images shared theirs between all nodes).
- `idle.py` sets up the idle nodes not set up yet: run by `setup_nodes`
  after a deployment, and by the nfs container at its start (`--all`, the
  mounts and exports of the previous container are lost). A node already
  idle keeps its version until the end of its next experiment.
- After a restart of the nfs container, the idle root filesystem of a node
  is mounted and exported again unchanged: the same lower and upper layers
  and the same NFS filesystem id (`fsid` and `lower` saved in
  `experiments-rootfs/idle/<ip>/`). The file handles of the running node
  stay valid: it waits during the restart, then goes on, without a power
  cycle. With a new id, its handles would be stale and the board would
  hang until power cycled. The idle root filesystem is built again (new
  id) only if that state is missing, its version was removed, or the
  remount fails; then power cycle the node
  (`iotlab-node-power cycle <node>`).

### Power cycle

The site manager power cycles the node after the setup of the experiment
(start) and after the teardown (stop), so that it boots its new root
filesystem, and waits for it to answer (ssh): the experiment is Running
once the node is usable, Terminated once it is idle again (3 to 4 minutes
each, the reboot of the node). `install_poe_control` installs `/usr/local/bin/iotlab-node-power`
on the site host (`tools/poe_control/iotlab_node_power.py`), run by
`iotlab-site-command`, the forced command of the site manager key in the
authorized_keys of root (`install_site_command`,
`tools/site_command`, power and user image commands only):

    ssh -p 2222 root@<site host> cycle <node>      # on, off, cycle

It only accepts the nodes of `/etc/iotlab/node-power.json` (`gw_type: none`
nodes with a `midspan_ip`, and their aliases), and runs `poe_control.py`
with the switch type of the site and the switch password of
`/etc/iotlab/node-power.secret`: the site manager has no switch
credentials and can't reconfigure the switch. The firewall of the site host
accepts the site manager on its ssh port (2222).

The start, stop and reset commands of the users on these nodes (iotlab-node
--start, --stop, --reset) power them on, off and cycle them with the same
command, instead of the gateway REST API (site manager). A node powered off
during an experiment is powered back by its power cycle at the end.

A node stays off at least 15 seconds (`MIN_OFF_SECONDS`): a cycle waits that
long, and an `on` soon after an `off` (stop then start of a node by its
user) waits for the rest (time of the last power off in
`/run/iotlab-node-power/<node>`). After a shorter cut, a Jetson may stay
powered but not start (no link, no DHCP).

While the node is off, the power command also resets its NFS connections
in the nfs container (`ss -K`, one reset to a node without power): left
alone, nfsd closes them later with a FIN retransmitted for a minute, which
reaches the node while U-Boot loads its kernel. `ss -K` needs a site host
kernel with `CONFIG_INET_DIAG_DESTROY`; a failure is logged
(`journalctl -t iotlab-node-power`) and the power command goes on.

Suspected: packets received by the node while its U-Boot hands over to
Linux may hang its boot (the network card would still write into the U-Boot
buffers, memory of the kernel by then). The site manager sends nothing to a
rebooting node for `POWER_BOOT_DELAY` seconds (150, the kernel alone takes
about 90s to load over TFTP); avoid pinging or connecting to a Jetson during
its first two minutes of boot. To be confirmed by comparing boots with and
without traffic.

At the end of an experiment the node reboots after OAR ends the job: the
site manager waits for the node to answer (within the epilogue timeout)
before returning, so that the ping checker never sees it rebooting.

### Docker disk

Docker can't keep its storage on the NFS root (overlay2): the image mounts
an NBD disk on `/var/lib/docker` (`iotlab-docker-disk.service`, export
`docker` of `nfsserver`). Docker is in the open Linux images
(`open-linux-base`), but only runs on the nodes of the `docker_disk` types:
`setup_nodes` writes `conf/docker_disk` in their configuration directory
(`/var/local/config/docker_disk` on the node), the condition of the Docker
units. Not on the A8 nodes (their kernel has no cgroups, veth, bridge or
NBD). The nbd-server of the nfs container
(`configure_nfs`, `nbd-server.config`) serves `/iotlab/nbd/<client
address>.img`; `start.py` creates an empty sparse disk for the nodes with
the `docker-disk` marker (`open_linux_docker_disk_size`, 16G), `stop.py`
removes it. A node without a disk (idle) can't connect: Docker doesn't
start outside the experiments. The nfs image needs nbd-server (iot-lab-nfs
built from `docker/nfs`).

### Logs of the experiment

In the directory of the experiment in the home of the user
(`~/.iot-lab/<exp id>`, created by the site manager at the start;
`~/.iot-lab` is a link to the real directory `~/.senslab`, made by
`home_users_sync`, the only link `stop.py` follows in a home), beside the
measures (`consumption/`, `radio/`, `sniffer/`, `event/`), named after the
node as booked (`a8-12`, `jetson-nano-1`):

- `log/<node>.log`: power and boot events of the node written by the site
  manager (start, stop, power on/off/cycle of the user, node up or not up
  after a power cycle), UTC timestamps.
- `journal/<node>/`: the journal of the node (persistent on the open Linux
  images, `/var/log/journal`, 64 MB at most), copied by `stop.py` before
  the cleanup of the root filesystem, 128 MB at most:
  `journalctl -D journal/<node>/<machine id>`. It covers the boots of the
  experiment root filesystem; the active journal is copied while the node
  runs, its last entries may be incomplete. `<node>` is `conf/name` of the
  node (`setup_nodes`: the open Linux `node-a8-12` is booked as `a8-12`),
  its host name before the next `setup_nodes`.

Not done: a trace of the boot of the node (DHCP, TFTP, NFS packets of the
site host) per experiment, and a capture ring for the administrators;
open questions: text or pcap format, scope (what the user may see of the
traffic of the site services), volume.

## Site manager

Nodes without gateway (OAR `gw_type` `none`): `PoeLinuxNodeDriver` (no
gateway REST API), the Linux distribution scripts for every open Linux
driver (not only A8), and the power cycle of the node after the setup
(start) and after the teardown (stop), see Linux nodes without gateway.
Boot delay and timeout per archi: `POWER_BOOT_DELAYS`,
`POWER_BOOT_TIMEOUTS` (`configure_sm_power_boot_delays`,
`configure_sm_power_boot_timeouts`).

Open A8 and Raspberry Pi 3 nodes: the site manager passes the image of the
experiment (`default`, `yocto:<distro>`, `oci`, or the path of the user
image it pulled), `start.py` and `stop.py` read the boot of each node from
its `boot.json` (Image of an experiment). An older site manager passing the
Yocto archive of its driver gets the default of each node.

`LEGACY_YOCTO_ARCHIVES` (`configure_sm_legacy_yocto_archives`): the Yocto
archive the site manager passes for the nodes of an archi without offers
(a switch type not ready). Rendered for the switch types neither offered
nor with a tag (`open_linux_rootfs_tags`) only, empty otherwise: the nodes
of a type with a tag boot their deployed version, never an archive that
may not be on the site.

User images: see User images. The site manager doesn't pass one yet.

## User images

A user boots their own open Linux image, built `FROM` the IoT-LAB open
Linux image of the node type and pushed to a registry, e.g.
`docker.io/<namespace>/<image>:<tag>`.

In place, on the site:

- `iotlab-user-image pull <user> <exp_id> <flavour> <reference> [<max size>]`
  (site host, root, `tools/user_image`, role `install_user_image`):
  1. reads the size of the image for the platform of the flavour in the
     registry (`docker manifest inspect --verbose`, compressed layers),
     before pulling it;
  2. pulls it, checks it, unpacks it in
     `/iotlab/data/user-images/<user>/<exp_id>/<flavour>/<version>/` (12
     first characters of the image ID), keeps the Docker image in the
     cache of the host (a refused one is removed);
  3. prints the path in the nfs container (`/iotlab/user-images/...`).

  Docker cache: the next image built on the same IoT-LAB image only
  downloads its own layers (measured on a site host: 8.6 s for a 458 MB Orin
  image whose base layers were in the cache, 14.5 s for a 234 MB Nano image
  without). The pulled user images are listed with their last use in
  `/iotlab/data/user-images/.docker-cache.json`; `iotlab-user-image gc`
  (after each pull, and a daily cron) removes the ones unused for
  `install_user_image_cache_max_age_days` (7), then the least recently used
  beyond `install_user_image_cache_max_images` (20). The other images of
  the host (deployed root filesystems, services) are never removed. Log:
  `pulled in <N>s` separates the download from the unpack.

  Exit status: 0 the path printed, 1 refused or failed, 2 usage, 3 too
  large: the nodes boot the IoT-LAB OCI image of the site (`oci`) when the
  site offers it for their archi, else their default image (the site
  manager passes `oci` or the default instead of the user image path). Log: `journalctl -t
  iotlab-user-image`.
- Checks: registry in `install_user_image_registries` (`docker.io` by
  default), download size (`install_user_image_max_download_size`, 4 GiB,
  exit 3), platform, unpacked size (`Size` of `docker image inspect`;
  `install_user_image_max_size`, 8 GiB,
  or the `<max size>` argument in bytes when lower: `MAX_USER_IMAGE_SIZE`
  of the site manager, 6 GB by default; exit 3, "image too large: <size>
  bytes, at most <max>" on stderr), label `org.iot-lab.linux-base.version` present (built on an
  IoT-LAB image).
- The unpacked size is the `Size` of `docker image inspect`: the site hosts
  must use the classic overlay2 image store of Docker, the one the size
  limit was set with (not the containerd image store). Check on each site
  host:
  `docker info -f '{{.Driver}} {{.DriverStatus}}'` shows `overlay2` and no
  `io.containerd.snapshotter`.
- The images are untrusted: unpacked from `docker export` by GNU tar (no
  writes through the links of the archive), no site layer, the files Docker
  adds to the export removed without following links (`/etc` as a link is
  refused). Not exported: mounted in the nfs container only, a node gets
  the overlay of its experiment.
- `start.py <user image path> <user> <exp_id>_<n> <ips>`: the user image is
  the lower layer of the overlay of the nodes, instead of their deployed
  version. Refused (error): image of another user or another experiment,
  incomplete image, node without a deployed version. An open A8 or
  Raspberry Pi 3 node (`boot.json`) that can't boot the image boots the
  IoT-LAB OCI image of the site (its deployed version, "IoT-LAB OCI image:
  <reason>" in the user image log) when it offers `oci`, else its default
  ("default image: <reason>"). A node without `boot.json` that can't boot
  the image boots its deployed version, the OCI image of the site
  ("IoT-LAB OCI image: <reason>"). Nodes of another flavour or base version than the image boot their
  deployed version (warning in `journalctl -t nfsd`). A node booting the image boots the
  kernel and initrd of its deployed version (TFTP): the modules of the
  image must match, and the restrictions of the experiments (UEFI nodes)
  hold.
- Retention: one copy per experiment. `stop.py` with the same image path
  removes it once the nodes are cleaned up, with the empty directories of
  the experiment, unless an overlay of another start group of the
  experiment still has it as lower layer (mount table): the stop of the
  last group removes it.

Test by hand on a site host:

```bash
iotlab-user-image pull <user> <exp_id> jetson-orin docker.io/<namespace>/<image>:<tag>
docker exec nfs python3 /iotlab/images/start_stop_experiment/start.py /iotlab/user-images/<user>/<exp_id>/jetson-orin/<version> <user> <exp_id>_0 <node ip>
docker exec nfs python3 /iotlab/images/start_stop_experiment/stop.py /iotlab/user-images/<user>/<exp_id>/jetson-orin/<version> <user> <exp_id>_0 <node ip>
```

End to end (branches feat/user-images of cli-tools, iot-lab-testbed-manager
and iot-lab-site-manager):

1. `iotlab-experiment submit -l <site>,<archi>,<ids>,image=<reference>`
   (checked by the CLI and the testbed manager, one image per node);
2. the testbed manager sends `imageassociations` to the site manager with
   the nodes of the site;
3. the site manager pulls each image once per flavour on the site host
   (`ssh -p 2222 root@<site host> user-image pull <user> <exp_id> <flavour>
   <reference> <max size>`, `iotlab-site-command`; deploy
   `install_user_image` and `site_command` before a site manager that passes
   `<max size>`: an older site host refuses the command, exit 2), the flavour of an archi from
   `USER_IMAGE_FLAVOURS` (`configure_sm_user_image_flavours`: every type of
   `open_linux_rootfs_targets`, A8, Raspberry Pi, Jetson);
4. the nodes booting the image get its path for `start.py` and `stop.py`
   (saved with the experiment); the others boot the IoT-LAB OCI image of
   the site (`oci`) when the site offers it for their archi, else their
   default image: archi without flavour,
   image too large (exit 3: "<node>: image <reference> too large (<size>,
   at most <max>), IoT-LAB OCI image used", or "default image used"),
   refused or failed pull, no site host, more than `MAX_IMAGES` images (the
   OCI image of the site is deployed, never pulled: not counted). The user
   finds why in `~/.iot-lab/<exp_id>/log/user-image.log`.

Not done yet (plans in `/work/iot-lab/plans`):

- Private images and a registry of IoT-LAB as a cache of the user images
  (pull time within the 480 s of the OAR prologue, Docker Hub limits).
- Images of experiments that never stopped cleanly stay in
  `/iotlab/data/user-images`.
- Address spoofing between the nodes (branch `feat/nodes-antispoof`, see
  Security).

## Security

- **Symbolic links**: the root filesystems are images (built by users
  later), the ssh directory of a user is writable by the user. `start.py`
  runs as root on the site host: it reads the user keys and writes the keys
  in the root filesystem without following symbolic links (each path
  component opened with `O_NOFOLLOW`); a link fails the key setup of the
  node, it never reads or writes out of these trees. The Python 2 scripts
  followed them (a `.ssh/id_rsa` link of a user was copied to its node).
- **No site configuration in the open Linux images**: the gateway site
  layer (`site_layer.yml`) writes with paths that follow links, it is only
  applied to the gateway images.
- **Exports**: per node only (`<ip>:` exports), the experiment root
  filesystems are never exported to a subnet: users are root on their
  nodes.
- **Kernel**: only the kernel of the deployed image boots, never
  `uImage-mtd-rw` on an open node.
- **A8 NAND**: the A8 kernel has `CONFIG_DEVMEM=y` without
  `CONFIG_STRICT_DEVMEM`: root on an open A8 node can reach the NAND
  controller through `/dev/mem` despite the read-only partitions (already
  the case with the Yocto images). Disable `/dev/mem` in the A8 kernel
  (iot-lab-yocto) once checked nothing uses it.
- **User images**: unpacked without following links, with a size limit,
  never through `deploy_rootfs_images` (its `export_fixup.yml` and site
  layer paths follow directory links, e.g. an image with `/etc` as a
  link), see User images.

## Raspberry Pi 3 open nodes

The five open Raspberry Pi 3 nodes of Grenoble (`node-rpi3-1` to
`node-rpi3-5`, group `grenoble_nodes_node_rpi3`) must boot by TFTP
(`rpi3/zImage`) for the Yocto or OCI image of their experiment. Their SD card
is checked first, read only (model, files, `boot.scr` strings, nothing
written, nothing asserted):

```
source ~/.venvs/ansible8/bin/activate
ansible-playbook playbooks/nodes/uboot/rpi/check_open_rpi.yml
```

The Ansible 8 venv is the one of the Raspberry Pi gateways (setup in the
README). The hosts are `node-rpi3-1.grenoble.iot-lab.info` to
`node-rpi3-5.grenoble.iot-lab.info`; `-l <fqdn>` limits the run to some of
them. The card is mounted read only and without an fstab entry.

The check relies on the report only switch `rpi_gateway_report_only: true` of
the `nodes/rpi_gateway` role (default false: the other playbooks still
assert). The fallback update writes the boot files and the first stage script
(`boot.scr.rootfs`, which loads `<ip>/boot.scr` from the TFTP server) on the
cards, then checks them:

```
ansible-playbook playbooks/nodes/uboot/rpi/update_uboot_open_rpi.yml
```

Run it only if the TFTP log shows that the boards do not ask for
`rpi3/zImage`. It needs `node_properties.gw_detail` (`rpi3b` or `rpi3bplus`)
in the Grenoble inventory first.

## Limitations and open points

- **Raspberry Pi 3 open nodes**: SD card check and fallback update of
  Grenoble, see Raspberry Pi 3 open nodes.
- **Kernel and tag**: a node rebooted during an experiment after a
  deployment of a new version of its tag boots the new kernel on the root
  filesystem of the previous version. The A8 kernel has no modules, so this
  only matters for the kernel features; deploy outside experiments if in
  doubt.
- **nfs image**: Python 3 needed (Prerequisites), built from
  `docker/nfs`.
- **Image size**: the official image is 2.3 GB (development tools, Java);
  with the `copy` mode, a smaller default image would reduce the setup time
  and space per node.
- **Gateway images on `iot-lab-linux-base`**: the gateway images
  (iot-lab-gateway) still build their own system and tools; rebasing them on
  `iot-lab-linux-base` would share the kernels and tools versions with the
  open Linux nodes.
