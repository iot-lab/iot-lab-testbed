# Troubleshooting: Switch

Link and PoE errors of a node port, Cisco and Juniper.

Part of the [troubleshooting guide](../TROUBLESHOOTING.md), which has the
address plan of a site used in the examples.

The port of a node: `midspan_ip` (switch), `midspan_stack` and
`midspan_port` of its `node_properties`: `Gi<stack>/0/<port>` on Cisco,
`ge-0/0/<port>` on Juniper (`tools/poe_control/poe_control.py`). Error
counters only matter when they grow: clear them, reproduce (boot the
node), look again. The Cisco log names the port in full
(`GigabitEthernet2/0/28`): search the log for `2/0/28`.

Cisco (IOS, Catalyst):

```
show interfaces Gi2/0/28 status
show interfaces Gi2/0/28 | include line protocol|duplex|rate|errors|CRC|resets
show interfaces Gi2/0/28 counters errors
clear counters Gi2/0/28
show logging | include 2/0/28
show power inline Gi2/0/28 detail
show mac address-table interface Gi2/0/28
show running-config interface Gi2/0/28
test cable-diagnostics tdr interface Gi2/0/28
show cable-diagnostics tdr interface Gi2/0/28
```

Juniper (Junos, EX):

```
show interfaces ge-0/0/28 terse
show interfaces ge-0/0/28 extensive | match "Link|Speed|Duplex|flapped|errors|CRC|Align|FCS"
clear interfaces statistics ge-0/0/28
show log messages | match ge-0/0/28
show poe interface ge-0/0/28
show ethernet-switching table interface ge-0/0/28
show configuration interfaces ge-0/0/28
request diagnostics tdr start interface ge-0/0/28
show diagnostics tdr interface ge-0/0/28
```

Expected on a healthy port:

- link `connected` / `up up`, auto-negotiated full duplex (`a-full`),
  speed `a-1000` (or `a-100` where limited), stable: no recent `changed
  state to down` in the log (Juniper: `Last flapped` long ago), few
  `interface resets`
- 0 and not growing: CRC, FCS, align, input errors, runts, giants (Cisco
  `Rcv-Err`, Juniper `Input errors`, `CRC/Align errors`)
- the MAC address of the node learned on the port, in the nodes VLAN
- PoE nodes: power `on`, no over current or denied counters, and see
  below for the power values
- TDR: all pairs `Normal` / `OK`

Reading the PoE power (Cisco `show power inline Gi2/0/28 detail`: `Power
drawn from the source`, `Power available to the device`, `Measured at the
port`; Juniper `show poe interface ge-0/0/28`: `Power`, `Class`):

- a running node draws several watts
- below 1W (0.7W measured on a Jetson Orin): the port powers only the PoE
  splitter, the node is not running (splitter output, power button or
  auto power on of the board)
- class 4 device with only 15.4W available: the switch did not negotiate
  30W (no 2-event or LLDP); enough to boot, not for a Jetson under load.
  Cisco: `power inline port 2-event` on the port

Typical faults: growing CRC/FCS errors at 1000Mb/s through a PoE splitter
(limit the port to 100: Cisco `speed auto 10 100` and `duplex auto`, never
a forced `speed 100` / `duplex full` with an auto-negotiating node: duplex
mismatch, late collisions); a link flapping at each boot (cable,
splitter, power); no MAC address learned (wrong VLAN, node not sending).
TDR tests drop the link for a few seconds: run them on an idle node.
