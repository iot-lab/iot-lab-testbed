# Troubleshooting: NFS exports

The root filesystems exported to the nodes, and their expected values.

Part of the [troubleshooting guide](../TROUBLESHOOTING.md), which has the
address plan of a site used in the examples.

The nfs container exports the root filesystems of the nodes. Two kinds of
exports: site-wide ones (`/etc/exports`, from `configure_nfs`) and per node
ones, added and removed by the experiment scripts (`exportfs -o`).

```bash
docker exec nfs exportfs -v                         # all the exports (kernel table)
docker exec nfs exportfs -v | grep -A1 10.0.14.8   # the exports of one node
docker exec nfs cat /etc/exports                    # the site-wide ones
docker exec nfs ss -tn | grep -c ':2049 '           # NFS connections of the nodes
```

`exportfs -v` prints a long path and its client on two lines, and adds
default options to those below (`wdelay`, `hide`, `sec=sys`...).

Expected site-wide exports (gateways network `172.16.N.0/21`):

| Path | Client | Options | Use |
|------|--------|---------|-----|
| `/iotlab/images` | `172.16.N.0/21` | `rw,no_root_squash` | gateways: root filesystem (`<ip>/image` link) and configuration |
| `/iotlab/oci` | `172.16.N.0/21` | `ro,no_root_squash` | gateway and open Linux images (lower layers) |
| `/iotlab/users` | `172.16.N.0/21` | `rw,all_squash,anonuid=1000,anongid=1000` | users' files on the gateways |
| `/senslab/users` | site host (brservers) and SSH frontend | `rw,no_root_squash` | users' homes on the frontend |

The open Linux nodes (`10.0.N.0/21`) have no site-wide export: each gets
its own, for its address only:

| Path | Options | Present |
|------|---------|---------|
| `/iotlab/images/<ip>/image` | `rw,no_root_squash,fsid=<uuid>` | in an experiment and while idle (nodes without gateway) |
| `/iotlab/images/<ip>/conf` | `ro,no_root_squash` | in an experiment and while idle |
| `/iotlab/images/<ip>/shared` | `rw,all_squash,anonuid=<user uid>,anongid=<user gid>` | in an experiment only (user shared directory) |

`fsid=` is there in the overlay root filesystem mode (the default), and is
the same as `/iotlab/data/images/experiments-rootfs/idle/<ip>/fsid` for an
idle node. A node in an experiment without its three exports, or an idle
node without `image` and `conf`, can't boot or loses its root filesystem:
see `journalctl -t nfsd | grep start_stop`. All the per node exports are
lost when the nfs container restarts: `idle.py` sets the idle ones up again
at its start (`idle root filesystem mounted again`), not those of running
experiments.

On a node, its root filesystem: `findmnt /` (NFS from `172.16.S.196`, the
`image` export of its address).

NFS over UDP: the A8 kernels (gateways and open A8 nodes) mount their root
over UDP (root path without `proto=`); nfs-utils 2 serves TCP only unless
told otherwise. The nfs image `trixie-3` and later passes `RPCNFSDOPTS`
(`--udp`, `/iotlab/conf/nfs/nfs-kernel-server`, `configure_nfs`) to
`rpc.nfsd`:

```bash
rpcinfo -p 172.16.S.196 | grep -w nfs           # a udp line next to the tcp ones
grep RPCNFSDOPTS /iotlab/conf/nfs/nfs-kernel-server
```

Without the `udp` line, the A8 nodes get `ICMP ... udp port 2049
unreachable` (tcpdump) and lose or can't mount their root filesystem.

The user images (`/iotlab/data/user-images`, `/iotlab/user-images` in the
nfs container) are never exported: a node only gets the overlay of its
experiment, see [User images](USER_IMAGES.md).
