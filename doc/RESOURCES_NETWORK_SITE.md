# Testbed Resources Network Addressing

This document describes the IPv4 and IPv6 addressing scheme used for testbed resources (gateway
nodes, Open Linux Nodes).

## IPv4

For each site we use a private subnet topology, all derived from a single per-site identifier,
`host.brservers_subnet` (set in the site's `env/<env>/group_vars/<site>.yml`):

- a subnet for KVM guests and network devices (switch, POE injector): `192.168.x.0/24`
- a subnet for gateway nodes (M3, A8, custom): `172.16.x.0/21`
- a subnet for Open Linux Nodes (A8 open nodes): `10.0.x.0/21`

```
brnodes_subnet = host.brservers_subnet * 8
```

> Warning: `brservers_subnet` must be unique across all sites - it directly determines this site's
> `192.168.x.0/24`, `172.16.x.0/21` and `10.0.x.0/21` ranges. Picking a value already used by
> another site silently overlaps that site's address space (no allocation check is enforced by
> the role). Check every existing `host.brservers_subnet` under `env/<env>/group_vars/<site>.yml`
> before assigning a new one. The main host uses 0. Two inventories that deploy separate
> testbeds (separate main hosts) are separate networks, so uniqueness is only required within
> one inventory.

With `host.brservers_subnet` allocated as follows (number of sites = 2^5 - 2 = 30,
number of gateway nodes per site = 2^11 - 2 = 2046):


### Exception: explicit `host.brnodes_subnet` override

A site may set `host.brnodes_subnet` explicitly; it then replaces the derived value in every
role (`brnodes_subnet: "{{ host.brnodes_subnet | default(host.brservers_subnet | int * 8) }}"`
in each role's `defaults/main.yml`, the VPN CCD routes, and the bind zones).

For example, a site with `brservers_subnet: 7` and `brnodes_subnet: 64` has its nodes in
`172.16.64.0/21` and `10.0.64.0/21` instead of the derived `.56` ranges. It is meant for sites
whose nodes were numbered before this scheme: prefer the derived value for a new site. The
override must be a multiple of 8 (`/21` boundary) and must not collide with another site's
`brservers_subnet * 8` (64 corresponds to `brservers_subnet: 8`, which then no site may use).

### Per-archi offset inside the /21

Within a site's `172.16.x.0/21` (or `10.0.x.0/21`) block, each node architecture gets its own
`/24`-ish offset, defined in `nodes_archi` (`env/common/group_vars/all/global_vars`):

```yaml
nodes_archi:
  m3:          { subnet: "172.16", subnet_start: 2 }
  a8:          { subnet: "172.16", subnet_start: 4 }
  custom:      { subnet: "172.16", subnet_start: 6 }
  node_a8:     { subnet: "10.0",   subnet_start: 4 }
```

Each archi reserves 2 octets worth of address space (so up to 512 nodes per archi per site)
starting at `brnodes_subnet + subnet_start`. 

Example for `site1` of `env/example` (`brservers_subnet: 1`, so `brnodes_subnet = 8`):

| Archi | node_id | IPv4 |
|---|---|---|
| m3 | 100 | `172.16.10.100` (8+2) |
| a8 | 5 | `172.16.12.5` (8+4) |
| custom | 5 | `172.16.14.5` (8+6) |
| node_a8 | 5 | `10.0.12.5` (8+4) |


## IPv6

### Site prerequisite

Each site needs a public IPv6 prefix (e.g. a `/52` to `/60`, depending on what your IT team
allocates), split into the following `/64` blocks:

- a `/64` for the infrastructure (host KVM, `brservers` bridge, `srvssh`)
- a `/64` shared by all Open A8 Linux Nodes
- a `/64` per Open Node A8 M3 co-processor (e.g. 228 A8 nodes -> a `/56` worth of `/64`s)
- a `/64` per M3 / custom gateway node (e.g. 320 M3 nodes -> a `/55` worth of `/64`s)

A worked example of a large site uses two separate routed blocks (the documentation prefix
`2001:db8::/32` stands for the public prefix of the site; `env/example/group_vars/site1.yml`
is a smaller site, with one `/60`):

```
2001:db8:1:3000::/56   (open_a8_prefix6 block, 256 x /64)
  3000        : /64 shared by all Open A8 Linux nodes (one IPv6 per A8)
  3001-30fe   : one /64 per A8 M3 co-processor, allocated sequentially
  30ff        : /64 for infrastructure (brservers bridge, srvssh, KVM guests)

2001:db8:1:3100::/57   (srvssh_prefix6 block, 128 x /64)
  3100-317f   : one /64 per standalone M3 / custom gateway node (not behind an A8)
```

### `ipv6` attributes

The `ipv6` dict (set per-site in `env/<env>/group_vars/<site>.yml`) drives the IPv6
interface, routing and firewall templates under `configure_network` and `configure_iptables`.
Values for the worked example above:

| Attribute | Example value | Meaning |
|---|---|---|
| `ipaddr6` | `2001:db8:1:14::2` | Public IPv6 address of the site host's WAN interface. |
| `gateway6` | `2001:db8:1:14::1` | the default IPv6 gateway provided by the site's network. |
| `netmask6` | `64` | Prefix length for the `ipaddr6`/`gateway6` WAN block. |
| `open_a8_prefix6` | `2001:db8:1:3000` | The `/64` block shared by all Open A8 Linux Nodes. |
| `brnodes_ipaddr6` | `2001:db8:1:3000:ff::` | Address of the `brnodes` bridge, used as the gateway the A8 nodes route through. |
| `open_a8_m3_base_prefix6` | `2001:db8:1:3001` | Base prefix for the per-A8 M3 co-processor `/64`s. |
| `brservers_ipaddr6` | `2001:db8:1:30ff:ff::` | Address of the `brservers` bridge (KVM guests), and the default IPv6 gateway used by `srvssh`. |
| `srvssh6` | `2001:db8:1:30ff::5` | IPv6 address of the `srvssh` frontend guest. |
| `srvssh_prefix6` | `2001:db8:1:3100::/57` | The separate `/57` block (one `/64` per standalone M3/custom gateway node) routed via `srvssh6` from the main host. |

### Per-node M3 co-processor routing

Each Open Node A8 shares a single `/64` (`open_a8_prefix6`) for its Linux address; its embedded
M3 co-processor (the `node-a8-X` host) instead gets a whole dedicated `/64`, derived from
`open_a8_m3_base_prefix6` plus the A8's `node_id` (in hex), and reached by routing through the
A8's own address in `open_a8_prefix6`. This is generated per-site in
`roles/site/host/configure_network/templates/routes6_brnodes.sh.j2`.
