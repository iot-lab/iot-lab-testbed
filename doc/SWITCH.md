# Starting / Stopping / Rebooting Nodes

IoT-LAB nodes are powered through PoE ports on the site switches. The playbooks
under `playbooks/nodes/switch/` drive those ports to start (enable PoE), stop
(disable PoE) or reboot (stop then start) the selected nodes.

## Switch-agnostic playbooks

The playbooks and the `nodes/switch` role do not embed any knowledge of the
switch model. They build a per-switch port mapping from the `node_properties`
of the selected nodes (`midspan_ip`, `midspan_port`, `midspan_stack`) and then
include the task file matching the switch type:

```
roles/nodes/switch/tasks/
    main.yml        # builds the port mapping, dispatches on switch_type
    juniper.yml
    cisco.yml
    sg350.yml
    tplink.yml
    snmp.yml        # POWER-ETHERNET-MIB (RFC 3621) through SNMP v2c
```

The dispatch is driven by `switch_type`, which is declared per site in the
inventory (`env/<env>/group_vars/<site>.yml`), not in the playbook:

```yaml
# env/example/group_vars/site1.yml
host:
  switch_type: cisco
```

The supported types are `cisco`, `sg350`, `juniper` and `tplink`. The
accounts of the switches are the `switch` dict of the inventory
(`env/example/group_vars/all/example_vars.yml`, in a vault in a real
deployment).

Because the type lives in the inventory, the same command works for any site:
to start nodes you always run `start_nodes.yml`, regardless of whether the site
uses a Juniper, Cisco, SG350, TP-Link or SNMP switch.

`snmp` is any switch of the POWER-ETHERNET-MIB: no CLI,
`pethPsePortAdminEnable.<stack>.<port>` set through SNMP v2c, with the
read-write community `switch.snmp_pwd` of the site (vault). It supports
the `start` and `stop` actions only (a reboot is a stop then a start).
The site host needs the net-snmp tools (`snmp` package, installed by
`site/host/install_poe_control`).

Adding support for a new switch model only requires a new
`tasks/<type>.yml` file and the matching `switch_type` in the site group
vars.

## Prerequisites

Select the inventory first (the inventory and config come from it):

```bash
export ANSIBLE_CONFIG=conf/example/ansible.cfg
```

Scope every run with `-l/--limit`. Nodes are grouped per site as `<site>_nodes`,
and per architecture as `<site>_nodes_<archi>` (for example
`site1_nodes_m3`, `site1_nodes_custom`).

## Single site

Start, stop or reboot all the nodes of a site:

```bash
ansible-playbook playbooks/nodes/switch/start_nodes.yml  --limit site1_nodes
ansible-playbook playbooks/nodes/switch/stop_nodes.yml   --limit site1_nodes
ansible-playbook playbooks/nodes/switch/reboot_nodes.yml --limit site1_nodes
```

`reboot_nodes.yml` runs the stop pass, waits a few seconds for the PoE power
to drain, then runs the start pass on the same selection.

After a start (or the start pass of a reboot), the role waits
`poe_post_start_sleep` seconds (default 5) and then checks from the site host
that every selected node answers to ping, retrying up to `poe_ping_retries`
times (default 5). Nodes still unreachable are listed at the end of the run
but do not fail the playbook.

## By batch

Restrict the batch with host patterns passed to `--limit`. Patterns combine
groups (`:` union, `:&` intersection, `:!` exclusion) and hostname globs.

Reboot only the `m3` nodes of a site:

```bash
ansible-playbook playbooks/nodes/switch/reboot_nodes.yml \
    --limit site1_nodes_m3
```

Start a contiguous range using a glob inside a group (intersection):

```bash
ansible-playbook playbooks/nodes/switch/start_nodes.yml \
    --limit "site1_nodes_m3:&m3-1.site1*"
```

Stop several architectures at once (union):

```bash
ansible-playbook playbooks/nodes/switch/stop_nodes.yml \
    --limit "site1_nodes_a8:site1_nodes_m3"
```

Reboot a whole site except one architecture (exclusion):

```bash
ansible-playbook playbooks/nodes/switch/reboot_nodes.yml \
    --limit "site1_nodes:!site1_nodes_custom"
```

A run is limited to a single site: the switches are only reachable from their
own site host, so the role rejects a `--limit` spanning several sites. To
drive several sites, run the playbook once per site.

Nodes are inventory hosts named by their FQDN
(`<archi>-<n>.<site>.<dns.domain>`, `m3-1.site1.example.org` in `env/example`), so a batch can also be expressed directly
on hostnames.

Start a contiguous range of the same architecture with a numeric range
(`[start:end]`, inclusive; an optional step is allowed, e.g. `[1:20:2]`):

```bash
ansible-playbook playbooks/nodes/switch/start_nodes.yml \
    --limit "m3-[1:20].site1.example.org"
```

List several specific nodes, comma-separated:

```bash
ansible-playbook playbooks/nodes/switch/reboot_nodes.yml \
    --limit "m3-1.site1.example.org,m3-5.site1.example.org,m3-42.site1.example.org"
```

`,` and `:` are interchangeable as pattern separators; prefer `,` when mixing
with numeric ranges so the `:` inside `[1:20]` stays readable.

Only nodes that expose a `midspan_ip` and `midspan_port` are acted on; nodes
without PoE mapping in their `node_properties` are silently skipped.

## Other switch operations

Two more playbooks share the same role and selection model. They are Juniper
specific:

```bash
# Show LLDP neighbors on the site switches
ansible-playbook playbooks/nodes/switch/show_lldp_neighbors.yml \
    --limit site1_nodes

# Move node ports to another VLAN
ansible-playbook playbooks/nodes/switch/change_vlan.yml \
    --limit site1_nodes -e vlan_new=101 -e vlan_old=100
```
