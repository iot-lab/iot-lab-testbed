# Troubleshooting

Commands worth knowing to debug a site, with what a healthy system shows,
split by topic in [troubleshooting/](troubleshooting/).
Examples use `site1` of `env/example`: servers subnet `n` = `1`
(`host.brservers_subnet`), nodes subnet `N` = `8` (`n` x 8, unless
`host.brnodes_subnet` is set). Run the commands on the host named in each
section.

Address plan of a site (`S` = `N + 7`, `15` on `site1`):

| Network | Range | Site host | Services |
|---------|-------|-----------|----------|
| servers (`brservers`) | `192.168.n.0/24` | `192.168.n.254` | containers `.193` to `.202`, host via macvlan `.223`, SSH frontend `.4` |
| gateways (`brnodes`) | `172.16.N.0/21` | `172.16.S.254` | DHCP `.194`, TFTP `.195`, NFS `.196` |
| open nodes (`brnodes`) | `10.0.N.0/21` | `10.0.S.254` | TFTP (open Linux) `10.0.S.195` |
| VPN (`tun0`, `vpn_network` of `roles/main/install_vpn`) | `10.8.0.0/24` | `10.8.0.x` | main server `10.8.0.1` |
| main containers (`iotlab` bridge) | `192.168.0.0/24` | - | OAR server `.3`, testbed manager `.9` |

## Topics

| Document | Content |
|----------|---------|
| [Network](troubleshooting/NETWORK.md) | Addresses, routes, IPv6, VPN and firewall of a site host. |
| [Services](troubleshooting/SERVICES.md) | Expected containers on the site host and the main server, OAR node states. |
| [NFS exports](troubleshooting/NFS.md) | The root filesystems exported to the nodes, and their expected values. |
| [SSH from the site manager](troubleshooting/SSH.md) | The SSH connections of the site manager: test, errors, repair. |
| [Boot of a gateway or an open Linux node](troubleshooting/BOOT.md) | DHCP, TFTP and NFS steps of a boot, root filesystem, Docker disk, Jetson Orin UEFI boot and power of a node. |
| [Switch](troubleshooting/SWITCH.md) | Link and PoE errors of a node port, Cisco and Juniper. |
| [Host health](troubleshooting/HOST.md) | Disk space, time and name resolution of the site host and the main server. |
| [Logs](troubleshooting/LOGS.md) | Where each component logs, and how to follow an experiment. |
| [User images](troubleshooting/USER_IMAGES.md) | Open Linux images of the users: follow an experiment with an image, why a node booted its default image, the image cache. |
