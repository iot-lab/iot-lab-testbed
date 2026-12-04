# Troubleshooting: Network

Addresses, routes, IPv6, VPN and firewall of a site host.

Part of the [troubleshooting guide](../TROUBLESHOOTING.md), which has the
address plan of a site used in the examples.

On the site host:

```bash
ip -br addr                     # interfaces and addresses
ip -br link | grep DOWN         # interfaces down (expected: none)
ip route                        # routes
ip -6 addr; ip -6 route         # IPv6
```

Expected:

- `eno1` (or `host.iface`): public address, default route via
  `host.gateway`
- `brservers`: `192.168.1.254/24`; `macvlan_servers`: `192.168.1.223/27`
- `lo` and `tun0` in state `UNKNOWN`: normal (no carrier detection)
- `brnodes`: `172.16.15.254/21` and `10.0.15.254/21`
- `tun0`: `10.8.0.x`, with routes `192.168.0.0/16`, `172.16.0.0/16`,
  `10.0.0.0/16` via the VPN for the main server and the other sites
- IPv6: `ipv6.ipaddr6` on the public interface, `ipv6.brnodes_ipaddr6` on
  `brnodes`, default route via `ipv6.gateway6`

Reachability:

```bash
ping -c2 10.8.0.1                       # main server, through the VPN
ping -c2 <gateway or node address>      # a node of the site
ip route get <address>                  # interface used to reach an address
```

## VPN

```bash
systemctl status openvpn@client         # site host (openvpn@server on the main server)
tail -20 /var/log/openvpn/client.log    # main server: /var/log/openvpn/openvpn.log
```

Expected: `active (running)`, `Initialization Sequence Completed` in the
log, `tun0` up.

The main server only routes to a site the networks of its
`/etc/openvpn/ccd/<client certificate name>` file (`iroute`, e.g.
`ccd/site1.example.org`): three lines, servers `/24`, gateways `/21`,
open nodes `/21`, as in `env/common/templates/openvpn/ccd.j2`. A wrong line there: main to site traffic
dropped silently (seen on `tun0` of the main server, never on the site).

To follow a ping across the VPN:

```bash
tcpdump -ni tun0 icmp                           # main server and site host
tcpdump -ni any 'icmp and host <address>'       # site host: tun0 In, brnodes Out
```

## Firewall

```bash
iptables -L FORWARD -n -v --line-numbers | head -30
iptables -L INPUT -n -v | head -30
iptables -t nat -S POSTROUTING
ip6tables -L FORWARD -n -v | head -20
```

Expected: policy `DROP`, the first rules accepting `RELATED,ESTABLISHED`
and ICMP, then the per-service rules of `/etc/network/iptables` (generated
by `configure_iptables`). Packet counters of a rule that should match and
stay at 0, or growing counters of the policy (`policy DROP N packets`),
point to a missing rule. Reload: `/etc/init.d/iptables restart`.

On the SSH frontend, the rules of the running experiments: `iptables -S
OUTPUT | grep uid-owner` (one line per node port, `--uid-owner <user>`),
ending with the `REJECT` rule of the nodes interface.
