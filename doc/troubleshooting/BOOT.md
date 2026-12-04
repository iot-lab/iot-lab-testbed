# Troubleshooting: Boot of a gateway or an open Linux node

DHCP, TFTP and NFS steps of a boot, root filesystem and power of a node.

Part of the [troubleshooting guide](../TROUBLESHOOTING.md), which has the
address plan of a site used in the examples.

## Boot sequence

On the site host, watch the boot of a node:

```bash
tcpdump -eni brnodes -vv '(ether host <mac> or udp port 67 or udp port 68) and not port 2049'
journalctl -t dhcpd -f | grep -i <mac>
docker exec nfs ss -tn | grep <ip>          # NFS connection of the node, once mounted
```

The DHCP packets of all the nodes are captured: an answer to a client
setting the broadcast flag (UEFI firmware) goes to `ff:ff:ff:ff:ff:ff`, not
to the MAC address of the node. NFS (port 2049) is left out: it floods the
capture once the node runs. The TFTP containers don't log the requests
(`in.tftpd` without `--verbose`): only tcpdump shows them.

Expected sequence: DHCP `Discover`/`Offer`/`Request`/`ACK` (fixed address of
the node, filename, root-path), TFTP read requests of the boot files
(`<ip>/zImage`, `boot.scr`, `Image`, `initrd`, `grubaa64.efi`...), a second
DHCP from Linux, then the NFS mount (portmap `111`, mountd `4002`) and the
NFS connection. Where the sequence stops tells the failing step:

- no DHCP: no power, no link (switch port), or the node boots something
  else (local storage first in its boot order)
- DHCP without answer: the node is not in `dhcpd.conf` (`grep <mac>
  /iotlab/conf/dhcp/dhcpd.conf`), redeploy `configure_dhcp`
- TFTP errors in the capture: missing boot files or `<ip>` link in
  `/iotlab/data/tftpd` (`ls -lL /iotlab/data/tftpd/<ip>/`; Raspberry Pi 5:
  the per-MAC directory `/iotlab/data/tftpd/<mac with dashes>/`)
- no NFS after the kernel: kernel, initrd or network driver of the node:
  serial console
- `Stale NFS file handle` replies in a loop: the root filesystem of the node
  changed under it, power cycle the node

## Root filesystem

Boot files and root filesystem of a node:

```bash
ls -l /iotlab/data/images/<ip>/                     # rootfs link, idle and docker-disk markers
docker exec nfs findmnt -R /iotlab/images/<ip>/image
ls /iotlab/data/tftpd/iotlab-state/                 # UEFI nodes: unrestricted (idle) boot state
```

Setup and teardown of the open Linux nodes (`start.py`, `stop.py`,
`idle.py` in the nfs container, their log goes to the host journal):

```bash
journalctl -t nfsd --since "-1h" | grep start_stop
```

Expected per experiment: `Start experiment: <user>-<exp>_0 ... SUCCESS`,
`Stop experiment: ... SUCCESS`; for idle nodes after an nfs restart
`idle root filesystem mounted again`.

Docker on an open Linux node: its storage is an NBD disk
(`iotlab-docker-disk.service`, `/var/lib/docker`) that `start.py` creates
for the experiment and `stop.py` removes. On an idle node, `docker ps`
failing (`Cannot connect to the Docker daemon`) is expected. During an
experiment:

```bash
ls -l /iotlab/data/nbd/<ip>.img                       # site host: disk of the node
systemctl status iotlab-docker-disk containerd docker # on the node
ls /var/local/config/docker_disk                      # on the node: Docker enabled for its type
findmnt /var/lib/docker /var/lib/containerd           # on the node: both on /dev/nbd0
journalctl -b -u iotlab-docker-disk -u containerd -u docker | tail -30
```

Known failures of `dockerd` (fixed in the images, check an older image):

- `Couldn't load match 'addrtype'` (Jetson Orin): Ubuntu 22.04 `iptables`
  uses `nf_tables`, which needs `nft_compat`, absent from the NVIDIA
  kernel; the image selects `iptables-legacy` (`update-alternatives
  --display iptables`).
- `failed to mount ... overlay ... invalid argument` at `docker run`
  (Docker 29 and later): the containerd image store `/var/lib/containerd`
  must be on the Docker disk too (`iotlab-containerd/` of the disk, bound by
  `iotlab-docker-disk`), not on the NFS root.

## Jetson Orin (UEFI)

The firmware does PXE, loads `<ip>/grubaa64.efi`, then `<ip>/grub.cfg`,
the kernel and the initrd over TFTP. Only the serial console shows GRUB
and the initrd: debug micro-USB port of the carrier, 115200 8N1, kernel
console `ttyTCU0`.

```bash
picocom -b 115200 /dev/ttyUSB0       # USB to UART converter wired to the debug port
```

Expected: `>>Start PXE over IPv4`, GRUB loading `Image` and `initrd`,
`IoT-LAB: eth0 present after N x 0.2s`, then the NFS root and a login
prompt about 150s after power on.

Boot order: the firmware tries HTTP and PXE over IPv6 before PXE over
IPv4 (about 1.5 min lost). Changes made with `efibootmgr` are lost at the
next boot: the firmware recreates the network entries. To change it for
good, press ESC on the serial console during the firmware start, then
Boot Maintenance Manager > Boot Options > Change Boot Order, put `UEFI
PXEv4` first, commit and save.

## Power

Power of the nodes without gateway (PoE, `gw_type: none`):

```bash
journalctl -t iotlab-node-power -n 20
iotlab-node-power cycle <node>          # manual cycle (as root on the site host)
```

On the switch: see [Switch](SWITCH.md).
