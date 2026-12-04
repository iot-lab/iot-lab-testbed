# Adding or Updating Nodes on a Site

Node resources are described in the inventory
(`env/<env>/hosts/resources/<site>/nodes-properties.yml`, with `<env>` the
inventory, `example` in this repository, and, for custom
hardware exposing several archis, `nodes-alias.yml`). Every service that
needs to know about them (DNS, DHCP, netboot, the node configuration trees on
the site host, OAR) is generated from those files, so adding nodes is: edit
the inventory, then run one playbook.

The same playbook applies a change to existing nodes (coordinates, archi,
midspan port, control node type, ...): everything is regenerated from the
inventory and the roles are idempotent.

For the addressing scheme (which IPv4/IPv6 address a node gets from its
archi and id), see [RESOURCES_NETWORK_SITE.md](RESOURCES_NETWORK_SITE.md).
For the inventory file format, see the "Add node resources" section of
[INSTALL_SITE.md](INSTALL_SITE.md).

## Procedure

### 1. Edit the inventory

`env/<env>/hosts/resources/<site>/nodes-properties.yml`, in the subgroup of
the node archi (`<site>_nodes_m3`, `_a8`, `_custom`, `_node_a8`, ...):

```yaml
            m3-3.site1.example.org:
              node_properties:
                archi: m3:at86rf231
                hwaddr: 02:00:00:00:03:03
                midspan_ip: 192.168.1.100
                midspan_port: '7'
                node_id: '3'
                uid: ''
                x: '1.0'
                y: '3.0'
                z: '1.0'
```

`hwaddr` is what DHCP matches to hand out the fixed address, `node_id` what
the address is derived from, `midspan_*` what the PoE playbooks use.

Nodes whose open node has GPIO lines wired for timestamped events describe
them in `gpios` (written to `conf/gpios` of the gateway, OAR property `gpio`:
number of lines):

```yaml
              node_properties:
                archi: m3:at86rf231
                gpios:
                  - {name: gpio0, source: control_node, line: 1}
                  - {name: gpio1, source: control_node, line: 2}
```

`source: control_node`: line of the IoT-LAB control node (M3, A8-M3, lines 1
and 2; line 3 is the PPS of the A8-M3, not a user line). `source: gateway`:
GPIO of a Raspberry Pi gateway, `line` its offset or name (`GPIO17`), `chip`
its gpiochip (default `/dev/gpiochip0`). Name the lines `gpio0` to
`gpio<n-1>`, numbered from zero on every board: users select them by these
names in the `events` section of their profile, the events of the measures
carry them, and the user documentation of the node gives the pin of the open
node behind each name. On the IoT-LAB control node, `gpio0` is line 1 and
`gpio1` line 2 (control_node_serial names the events of line n
`gpio<n-1>`).

Limitation of the IoT-LAB control node: line 1 (PA0, `gpio0`) and the
consumption sensor alert (PC0) share the EXTI line 0 of the STM32. Enabling the
events of line 1 stops the consumption measures until the next reset of the
control node, at the start of the next experiment. Line 2 (`gpio1`) has no
such conflict: use it in the profiles measuring the consumption.

The streaming of the measures follows `streaming_enabled` of the main host
(`conf/streaming_url` of the gateways, see [STREAMING.md](STREAMING.md)). Custom
hardware also needs its alias in `nodes-alias.yml`:

```yaml
        site1_nodes_rpi_pico:
          hosts:
            rpi-pico-1.site1.example.org:
              ansible_host: custom-1.site1.example.org
```

### 2. Run the playbook

```bash
export ANSIBLE_CONFIG=conf/<env>/ansible.cfg
ansible-playbook playbooks/nodes/add_nodes.yml -e target_site=<site> --check --diff
ansible-playbook playbooks/nodes/add_nodes.yml -e target_site=<site>
```

`target_site` is the site name (`site1` in `env/example`), not a host or
a group. The playbook runs on the site host and on its main server, in this
order:

| Play | Role / task | Effect |
|---|---|---|
| site host | `site/host/configure_dhcp` | `dhcpd.conf` (fixed addresses from `hwaddr`, per-archi subnets, netboot options); restarts the `dhcp` container when the file changes |
| site host | `site/host/configure_rpi_netboot` | netboot tree for eeprom-netboot gateways (Raspberry Pi) |
| site host | `site/host/setup_nodes` | per-node configuration tree in the NFS export (hostname, board type, open/control node type, image symlink, IPv6 for A8) |
| main server | `main/install_bind` | DNS zone of this site only (the zones of the other sites of the main server are left unchanged) and the reverse zones; restarts the `dns` container when they change |
| main server | `main/setup_oar_resources` | `oarnodesetting -a` for the resources missing from OAR, property update for those already registered (this site only) |
| main server | `PUT /api/nodes` | reloads the testbed manager node cache and asks the site managers to reload their node properties |
| main server | `oarnodes` | prints the resources OAR knows for the site |

Useful variations:

```bash
# only part of the work
ansible-playbook playbooks/nodes/add_nodes.yml -e target_site=<site> --tags configure_dhcp
ansible-playbook playbooks/nodes/add_nodes.yml -e target_site=<site> --tags install_bind,setup_oar_resources
ansible-playbook playbooks/nodes/add_nodes.yml -e target_site=<site> --tags verify

# no testbed manager refresh (credentials unavailable): the cache expires
# by itself within NODE_CACHE_TTL_SECONDS (10 minutes)
ansible-playbook playbooks/nodes/add_nodes.yml -e target_site=<site> -e nodes_refresh_api=false

# show the dhcp/node inventory the roles compute
ansible-playbook playbooks/nodes/add_nodes.yml -e target_site=<site> -e dhcp_debug=true
```

The `PUT /api/nodes` call uses the `webportal` account
(`ldap.webportal_passwd` of the inventory, in a vault) against `https://<www_server>/api`.
Both the Java and the FastAPI testbed managers serve that endpoint, and the
call never fails the playbook: its outcome is printed, and
`-e nodes_refresh_api=false` skips it entirely.

The refresh reloads the main server's cache first, then asks each site
manager of that main server to reload its own node properties, one site after
another. A site manager that does not answer aborts the remaining ones and
makes the call return 500 naming that site, so a site that is down blocks the
refresh of the healthy ones; the cache reloads by itself within
`NODE_CACHE_TTL_SECONDS` in any case.

### 3. Boot the nodes

New gateways must be powered on (or power cycled) to request their address:

```bash
# PoE-managed sites
ansible-playbook playbooks/nodes/switch/reboot_nodes.yml --limit '<node fqdn>,<node fqdn>'

# otherwise, over ssh through the site host
ansible all -i '<gateway ip>,' -u root \
    --ssh-common-args='-o ProxyJump=<site>-host -o StrictHostKeyChecking=no' \
    -m raw -a reboot
```

OAR resources are registered in state `Absent`/`Suspected` until its ping
checker sees them (`FINAUD_FREQUENCY`, 20 minutes by default). To make them
usable immediately, on the main server:

```bash
docker exec oar-server bash -c "oarnodesetting -h <node fqdn> -s Alive"
```

## Verification

```bash
# addresses handed out and node config trees, on the site host
ssh -F conf/<env>/ssh_config <site>-host \
    'grep -B2 -A6 "<node hwaddr>" /iotlab/conf/dhcp/dhcpd.conf; ls /iotlab/data/images/<node ip>/conf'
ssh -F conf/<env>/ssh_config <site>-host 'docker logs --tail 20 dhcp'

# name resolution, from a container using the testbed DNS
ssh -F conf/<env>/ssh_config <main>-host \
    'docker exec dns dig +short <node fqdn>'

# OAR
ssh -F conf/<env>/ssh_config <main>-host \
    'docker exec oar-frontend bash -c "oarnodes -s" | grep <node>'

# API and CLI tools
curl -sk https://<www_server>/api/nodes | python3 -m json.tool | grep -A3 <node>
iotlab-experiment info -l --site <site>
```

Then a real experiment on the new node:

```bash
iotlab-experiment submit -d 5 -l <site>,<archi>,<id> && iotlab-experiment wait
iotlab-node --reset
iotlab-experiment stop
```

## Removing nodes

Removing a node from `nodes-properties.yml` and re-running the playbook
removes it from DNS, DHCP and the node configuration trees, but **not from
OAR**: the role only adds and updates resources. Delete the resource by hand
on the main server:

```bash
docker exec oar-server bash -c "oarnodesetting -h <node fqdn> -s Dead"
docker exec oar-server bash -c "oarremoveresource <resource id>"   # ids: oarnodes -J (oar-frontend)
```

## Notes

- The roles rewrite `dhcpd.conf` and the whole node configuration tree from
  the inventory. Anything added by hand on a site host is lost; on a
  production site, run `--check --diff` first and read the diff.
- New gateway hardware (a `gw_type` not yet present on the site) also needs
  its Yocto images: run `playbooks/site/setup_host.yml --tags upload_yocto`
  before this playbook, otherwise `configure_rpi_netboot` skips those nodes
  and warns about the missing boot files. Gateways booting a root
  filesystem image (a tag selected for their type, see
  [GATEWAY_ROOTFS.md](GATEWAY_ROOTFS.md)) need the image deployed instead:
  `playbooks/site/deploy_rootfs_images.yml`.
- The DNS zone serial is a constant in `db.bind.j2`; the zone is picked up
  because the `dns` container is restarted, not because the serial changed.
  A secondary DNS server, if one is ever added, would not notice the update.
- A8 nodes have two inventory entries: the A8 Linux board
  (`<site>_nodes_a8`) and its M3 co-processor (`<site>_nodes_node_a8`). The
  latter is not registered as an OAR resource.
