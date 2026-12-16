# Site Server Installation

A site is a site host (site manager, NFS, DHCP, TFTP, cron, websocket
containers, KVM host of the SSH frontend), its SSH frontend (a KVM guest)
and its nodes. The commands below use the example inventory, `env/example`
(site `site1`: site host `site1-host`, `site1.example.org`, SSH frontend
`site1-srvssh`); install the main server first ([INSTALL_MAIN.md](INSTALL_MAIN.md)).

Reinstalling an existing site host: save its SSH keys first and restore them
before `setup_host`, the PoE switches trust its root key (see
[BACKUP.md](BACKUP.md#site-host-ssh-keys-before-a-reinstall)).

## Export the Ansible configuration

From the root of the repository, export the `ANSIBLE_CONFIG` environment
variable to point to the configuration of the inventory:

```bash
export ANSIBLE_CONFIG=conf/example/ansible.cfg
```

## Add a host entry in the SSH config

Add a `Host` block for the new server in the SSH config of the inventory
(`conf/example/ssh_config`, see [INSTALL_MAIN.md](INSTALL_MAIN.md)):

```
Host <name>-host
    HostName <fqdn or IP>
    User root
    Port 2222
```

Example:
```
Host site1-host
    HostName site1.example.org
    User root
    Port 2222
```

## Add the host to the Ansible inventory

Add the site group definition to `env/example/hosts/sites` (or one file
per site in `env/example/hosts/`):

```ini
[<name>:children]
<name>_host
<name>_guests

[<name>_host]
<name>-host

[<name>_guests]
<name>-srvssh

[sites:children]
<name>_host

[sites_frontend]
<name>-srvssh
```

The last two sections register the site into the global `sites` and
`sites_frontend` groups. With one file per site, each site file registers
itself, so there is no central file to edit and the inventory load order
does not matter.

## Create the host group variables

Create `env/example/group_vars/<name>.yml` with the machine-specific
configuration.

Required keys: `main_server` (the main server hostname for this site), `site_name`, `host` (network interface and IPs), `guest` (srvssh IP), `services` (internal container IPs).
See `env/example/group_vars/site1.yml` for a complete example.

`main_server` must match the hostname of the main server that manages this site.

### Network modes

The `configure_network` role supports three modes (Default, Dedicated, Trunk), selected
automatically from the `host` variables, plus a Docker `macvlan` setup for container
addressing. See [NETWORK_SITE.md](NETWORK_SITE.md) for the full explanation.

The role never takes the WAN interface down: the IPv6 of the WAN and the route of the users'
prefixes are applied live, the other changes of the interfaces file at the next reboot of the
host (NETWORK_SITE.md, Applying the configuration).


## Add the srvssh guest entry in the SSH config

Now that `guest.srvssh` is known (from the group variables above), add a `Host <name>-srvssh`
block so Ansible can reach the frontend guest directly (used by `playbooks/site/setup_frontend.yml`)

```
Host <name>-srvssh
    HostName <guest.srvssh IP>
    User root
    ProxyJump <name>-host
    StrictHostKeyChecking no
    UserKnownHostsFile /dev/null
```

Example:
```
Host site1-srvssh
    HostName 192.168.1.4
    User root
    ProxyJump site1-host
    StrictHostKeyChecking no
    UserKnownHostsFile /dev/null
```

## Add node resources

For the IPv4/IPv6 addressing scheme used by testbed resources (nodes), see
[RESOURCES_NETWORK_SITE.md](RESOURCES_NETWORK_SITE.md).

To add nodes to a site that is already installed, or to change the properties
of existing ones, see [ADD_NODES.md](ADD_NODES.md): the inventory files below
are the source, and `playbooks/nodes/add_nodes.yml` applies them to DNS,
DHCP, netboot, the node configuration trees and OAR.

### Node properties

Create `env/example/hosts/resources/<name>/nodes-properties.yml` with the node inventory.
Standard node types (`m3`, `a8`, `custom`) go in dedicated subgroups under `<name>_nodes`.

A8 nodes have two subgroups:
- `<name>_nodes_a8` - the A8 Linux board (`archi: a8:at86rf231`, with `linux_open_node_type: a8-m3`, `midspan_*`, coordinates)
- `<name>_nodes_node_a8` - the M3 co-processor embedded in the A8 (`archi: node-a8:at86rf231`, hostname `node-a8-X`, minimal properties)

See `env/example/hosts/resources/site1/nodes-properties.yml` for a complete example.

### Node aliases

For `custom` nodes that expose multiple archi types, create `env/example/hosts/resources/<name>/nodes-alias.yml`.
Aliases map a logical archi-based hostname to the physical `custom-X` host via `ansible_host`.
See `env/example/hosts/resources/site1/nodes-alias.yml` for a complete example.

Example: `custom-1.site1.example.org` (a Raspberry Pi 4 gateway with an
RPi Pico open node) is also aliased as `rpi-pico-1.site1.example.org`.

### Gateways with several open nodes

A Raspberry Pi 3 gateway can drive up to four open nodes on USB (Toulouse:
DWM1001 and DWM3001 boards, each with its J-Link OB). Declare one `custom`
node per open node, all with the MAC address of the gateway (`hwaddr`):

- the physical gateway with `gw_detail: rpi3bplus` (any value other than
  `virtual`), the others with `gw_detail: virtual` (or empty);
- `usbserial` on each: the USB serial number of its J-Link, which selects
  its serial port (`/dev/iotlab/tty_<usbserial>`) and its probe for openocd.

The roles group the nodes by MAC address (`rootfs_images_nodes`,
`gateway_multi_on`):

- DHCP: one entry, the address of the physical gateway; the other
  addresses are added on the gateway by `gateway-server-network`;
- `setup_nodes`: the configuration directory of the gateway
  (`<images>/<ip>/conf`) gets one `open_node<N>/` per open node, the gateway
  first (`hostname`, `board_type`, `control_node_type`, `ip`, `site`,
  `serial_number`, `gpios`, `streaming_url`) and no `board_type` at its top:
  `gateway-server-daemon` then starts one gateway server per open node,
  bound to its address. The other nodes get no directory and no root
  filesystem of their own. A `board_type` left at the top by an earlier run
  is removed.
- the gateway images (`upload_yocto` for Yocto, `deploy_rootfs_images` for
  the root filesystem images): `/etc/udev/rules.d/iotlab-serial.rules`, one
  rule per node with a `usbserial`, the link `/dev/iotlab/tty_<usbserial>`.
  One file for all the gateways of the site, rewritten at every run. A
  gateway reads it at boot: after a change of `usbserial`, run `setup_host`
  with the tag of its images, then reboot the gateway.

The layout is the one of the former iot-lab-dev deployment tool. The local
testbed supports it too ([LOCAL_TESTBED.md](LOCAL_TESTBED.md), Gateway with
several open nodes).

### Register in the nodes group

Each resources file registers its own groups into the global `nodes` group
with a second top-level key (the `tools/fabric/fabric2ansible.py` generator
emits it automatically). In `nodes-properties.yml`:

```yaml
nodes:
  children:
    <name>_nodes:
```

And in `nodes-alias.yml`, if it was created:

```yaml
nodes:
  children:
    <name>_nodes_alias:
```

## Bootstrap SSH admin access

On the new server, no admin key is trusted yet, so root login must be allowed
by password before running the playbook. Edit `/etc/ssh/sshd_config`:

```
#PermitRootLogin prohibit-password
PermitRootLogin yes
```

then restart the SSH server (e.g. `systemctl restart ssh`).

Run the `bootstrap_admin_ssh` playbook against the new server. This playbook connects on port 22 (fresh install default), deploys the admin authorized keys, and reconfigures SSH to use port 2222. Since no key is trusted yet, use `-k` to authenticate with the root password (requires `sshpass` installed locally, e.g. `apt install sshpass`):

Before running the `bootstrap_admin_ssh` playbook, copy your ssh key on the server:
```bash
ssh-copy-id <user>@<fqdn host>  # will ask the password of the user account created during the install
```

The playbook will request once again the password of the user account created during the server installation.

```bash
ansible-playbook playbooks/bootstrap_admin_ssh.yml -e "target_host=<name>-host" -u <user> -b -K
```

Example:
```bash
ansible-playbook playbooks/bootstrap_admin_ssh.yml -e "target_host=site1-host" -u <user> -b -K
```

After this step the server is reachable on port 2222 as root using the admin key. `PermitRootLogin` can then be reverted to `prohibit-password`.

## Run the setup_host playbook

```bash
ansible-playbook playbooks/site/setup_host.yml -l <name>-host
```

This generates the site host's root SSH key and adds its public key to
`servers_authorized_keys` of `site_keys_dir` (see
[env/example/files/site_keys/README.md](../env/example/files/site_keys/README.md)).
In a private inventory where the keys are versioned, commit that file after
the playbook finishes.

To run only specific roles use `--tags`:

```bash
ansible-playbook playbooks/site/setup_host.yml -l <name>-host --tags install_kvm_guest_base
```

## Monitor KVM guest installation

The `install_kvm_guest_base` role launches a Debian installer via `virt-install` in the background (`--noautoconsole`). Use one of the following methods to watch the installation progress.

### virt-manager over SSH (graphical)

```bash
ssh -F conf/example/ssh_config -X <name>-host
virt-manager &
```

### VNC tunnel 

Get the VNC display number from the host:

```bash
virsh vncdisplay guestbase-trixie
# 127.0.0.1:0
```

The number after `:` is the VNC display number. The TCP port is `5900 + display` (`:0` -> 5900, `:1` -> 5901, etc.).

Open an SSH tunnel from your workstation using the corresponding port:

```bash
ssh -F conf/example/ssh_config -L 5900:127.0.0.1:5900 <name>-host
```

Then connect with a VNC client:

```bash
xtigervncviewer localhost:5900
```

Note: `ssh -X` requires X11 forwarding to be enabled on the server (`X11Forwarding yes` in `/etc/ssh/sshd_config`) and an X11 display on the workstation.

## Run the setup frontend playbook (srvssh KVM guest)


```bash
ansible-playbook playbooks/site/setup_frontend.yml -l <name>-srvssh
```

Example:
```bash
ansible-playbook playbooks/site/setup_frontend.yml -l site1-srvssh
```

To run only specific roles use `--tags`, same as `setup_host.yml`.
