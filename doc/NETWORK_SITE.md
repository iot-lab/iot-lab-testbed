# Site Server Network Architecture

This document describes the host-level network setup applied on a site server, including how
Docker containers get their addresses via `macvlan`. For the addressing scheme used by testbed
resources (nodes), see [RESOURCES_NETWORK_SITE.md](RESOURCES_NETWORK_SITE.md).

## Interfaces and bridges

A site server always exposes two logical networks, regardless of the physical wiring:

- **`brservers`** - the "servers" network. Carries the KVM guests (`srvssh`) and the Docker
  service containers (`srvdhcp`, `srvnfs`, `srveh`, `srvtftp`, `srvcron`, `srvws`, ...).
  IPv4 subnet: `192.168.<brservers_subnet>.0/24`.
- **`brnodes`** - the "nodes" network. Carries the testbed gateway nodes (M3, A8, custom) and,
  on a second IPv4 subnet aliased on the same bridge, the Open Nodes A8 (Linux). IPv4 subnets:
  `172.16.x.0/21` (gateways) and `10.0.x.0/21` (Open Nodes A8).

Both bridges are plain Linux bridges (`brctl`, STP disabled) with a `macvlan` shim attached on
top of them (see below) - they are not used directly by Docker.

## Network modes

The `configure_network` role supports three modes, selected automatically from the `host`
variables:

| Mode | Selection condition |
|---|---|
| Default | `host.iface` != `host.iface_br`, no `host.iface_brnodes` |
| Dedicated | `host.iface_brnodes` is defined |
| Trunk | `host.iface` == `host.iface_br` |

### Default

One WAN interface (`host.iface`, e.g. `eth0`) and one separate bridge interface
(`host.iface_br`, e.g. `eth1`). Both `brservers` and `brnodes` are created on top of
`host.iface_br` using 802.1Q VLAN sub-interfaces (`host.iface_br.<vlan id>`), tagged with
`host.brservers_vlan` / `host.brnodes_vlan`.

```yaml
host:
  iface: eth0
  iface_br: eth1
  brservers_vlan: 500
  brnodes_vlan: 501
```

### Dedicated

One WAN interface (`host.iface`) and two dedicated physical (or virtual) interfaces, one per
bridge. Used when the hypervisor provides separate virtual NICs for each network segment.

```yaml
host:
  iface: eth0
  iface_brservers: eth1
  iface_brnodes: eth2
```

### Trunk

Single interface carrying everything: WAN traffic and both bridge VLANs on the same NIC. An
extra `brwan` bridge is created (also VLAN-tagged, `host.brwan_vlan`) to carry the WAN address
that the Default/Dedicated modes put directly on `host.iface`. Used when only one network
interface is available.

```yaml
host:
  iface: eth0
  iface_br: eth0
  brwan_vlan: 100
  brservers_vlan: 500
  brnodes_vlan: 501
```

### Interfaces maintained on the host

A site whose WAN none of the modes describes sets `host.manage_interfaces: false`. The role
then leaves `/etc/network/interfaces` as it is on the host, and still loads the kernel
modules, writes `sysctl.conf`, brings up `brservers` and `brnodes` and recreates the Docker
networks. The bridges in the file must then follow the Default mode (names, VLANs, macvlan
shims). `host.iface`, `host.ipaddr` and `host.gateway` must still be the real WAN values:
`configure_iptables` builds its rules from them.

```yaml
host:
  manage_interfaces: false
  iface: tun1
```

For example, a WAN that is a tunnel interface (`tun1`) set up by `/etc/network/interfaces` on
the host.

### Applying the configuration

The role writes `/etc/network/interfaces` and brings up `brservers` and `brnodes`
(`ifup`), but never takes the WAN interface down: it carries the connection of the
playbook. Its IPv6 stanza, and a changed line of a bridge already up (`ifup` is then a
no-op), would only be applied at the next reboot. So, when `ipv6` is set, the role also
applies them live with `ip -6 ... replace` (nothing removed, IPv4 untouched):

- the WAN address `ipv6.ipaddr6` and the default route via `ipv6.gateway6`, on
  `host.iface` (`brwan` in Trunk mode);
- the route of the users' prefixes `ipv6.srvssh_prefix6` via the SSH frontend
  (`ipv6.srvssh6`), on `brservers`.

The other changes of the file (IPv4 of the WAN, VLANs, bridge members) still need a reboot
of the site host, or a manual `ifdown`/`ifup` from its console.

To check on a site host: `ip -6 addr show dev <WAN> scope global`, `ip -6 route show
default` and `ip -6 route get <an address of srvssh_prefix6>` (via the frontend, not the
WAN); `ping -6 -c3 2001:4860:4860::8888` from the host and from the frontend.

## macvlan and container addressing

A network shim (or shim interface) is a virtual interface used in containerized environments,
like Docker, that allows the host operating system to communicate directly with containers
running on a custom `macvlan` network. Docker containers cannot just be attached to `brservers`
/ `brnodes` directly with bridge networking, because the testbed nodes and other infrastructure
on the LAN need to see the containers' real LAN-routable IPs (DHCP/TFTP/NFS servers must be
reachable by their MAC-visible address on the segment).

Example allocation for `brservers_subnet: 1` (`env/example/group_vars/site1.yml`),
IPv4 plan `192.168.1.0/24`:

| Address | Purpose |
|---|---|
| `192.168.1.254` | `brservers` bridge itself (host) |
| `192.168.1.4` | `srvssh` (KVM guest) - a plain bridge member (vnet tap), not a macvlan container |
| `192.168.1.192` | network address of the macvlan `/27` |
| `192.168.1.193`-`222` | usable - all `docker-compose` "services" containers (`srvdhcp`, `srvnfs`, `srveh`, `srvtftp`, `srvcron`, `srvws`) **must** live in this range |
| `192.168.1.223` | `macvlan_servers` shim itself |

The same `.192/27` layout applies on `brnodes` for both the gateway subnet
(`brnodes_macvlan_network`, e.g. `172.16.15.192/27`) and the Open Nodes A8 subnet
(`brnodes_macvlan_a8_network`, e.g. `10.0.15.192/27`).

Note: in a container attached to both networks, Docker picks the default route by the
lexicographic order of network names - `iotlab_default` sorts before `iotlab_nodes`, so such
containers route out via `iotlab_default` (`brservers`) by default
(see comment in `docker-compose.yml.j2`).
