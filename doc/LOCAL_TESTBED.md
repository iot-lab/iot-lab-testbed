# Local Testbed

Build your own testbed: the entry point of this repository, meant for
anyone.

A small IoT-LAB on one Linux machine, between quick tests on a desk and
tests on a full testbed: the services of the main server and of
one site run in Docker on this machine, the nodes are on a switch
connected to a dedicated Ethernet interface (USB adapter or second NIC).
One user (you), no SSH frontend, no VPN: the CLI talks to the REST API on
`127.0.0.1`, the web portal is on `http://localhost:8080/testbed/` (no
login: you), and this machine reaches the nodes directly.

What runs:

| Services | Compose file |
|---|---|
| dns (bind), ldap, testbed-manager, www (Apache: web portal, API), oar-postgres, oar-server, oar-frontend, oar-api | `/iotlab/docker-compose.main.yml` (project `iotlab-main`) |
| site-manager, site-command, dhcp, tftp, tftp-open-linux, nfs, cron, websocket | `/iotlab/docker-compose.site.yml` (project `iotlab-site`) |

Not here: https and certbot, the legacy testbed manager (`/rest`), the
cameras, the streaming of the measures, monitoring, the frontend (srvssh),
the VPN.

Everything (configuration, data, compose files) is under `iotlab_dir` of `conf/local/local.yml` (default `/iotlab`, files owned by root, 10 to 30 GB).
Only the host side moves: the paths inside the containers and seen by the nodes stay
`/iotlab`. Below, `/iotlab` stands for this directory.

## iotlab-local

`./iotlab-local` is the front end of the testbed: it runs the playbooks below
with the right configuration, checks your sudo password first, and explains
what fails.

```bash
./iotlab-local preflight                # what to fix before the setup
./iotlab-local setup                    # preflight, install or update, check
./iotlab-local start | stop [--force]
./iotlab-local check [<node>]           # what doesn't work, and the fix
./iotlab-local logs <service> [-f]
./iotlab-local power <node> on|off|cycle
./iotlab-local sdcard <node> <device>   # write the SD card of a Raspberry Pi
```

Why the sudo password: the setup turns this machine into the site of the
testbed. It runs as root to create the bridge of the nodes network
(NetworkManager), the forwarding and NAT rules of the nodes, the node names
in `/etc/hosts`, the NFS and loop kernel modules, a boot unit, and
`/iotlab`, owned by root. It installs no package and doesn't touch the
hostname, DNS, NTP, firewall or disks of this machine: the full list is in
[What the setup changes](#what-the-setup-changes), and how to undo it in
[Removing the testbed](#removing-the-testbed). The password is the one of
your login on this machine; the playbooks ask for it with `-K`.

`power` needs a PoE switch, and asks for no confirmation: it interrupts the
experiment of the node, and powering a gateway also cuts its open node. All the
output of a playbook is in `~/.local/share/iotlab-local/<playbook>.log`, and a
failed run ends with what failed, why and what to do.

## Requirements

- Debian 12/13 or Ubuntu 24.04 and later, x86_64, with NetworkManager.
  Ubuntu 25.10 and later: the sudo is sudo-rs, whose password prompt
  Ansible doesn't recognize; the playbooks use the classic sudo,
  `sudo.ws` (package `sudo`, installed beside sudo-rs), when it is there.
- Docker with the compose plugin, rsync, iptables.
- Ansible (ansible-core 2.15 or later) and the collections of
  `requirements.yml`:

  ```bash
  ansible-galaxy collection install -r requirements.yml
  ```

- An Ethernet interface for the nodes only, not connected to any other
  network: the testbed runs a DHCP server on it. The playbook refuses an
  interface with an IPv4 address or the default route.
- An ssh key pair in `~/.ssh` (`id_ed25519`, `id_ecdsa` or `id_rsa`).
- The kernel NFS server module (`nfsd`): no NFS server of your own on this
  machine.
- The testbed manager and site manager images are the published ones
  (`tm_version`, `docker_sm_version` of `env/local`): pulled
  at the first start. The site manager has the no frontend mode of the
  local testbed since 2.0.0-rc1.

## Nodes

Two power modes (`power.mode` of `conf/local/local.yml`):

- `manual`: the nodes are on their own power supply, any switch. Gateways
  with their open node (MCU board) and, behind a gateway with a control
  node, an open Linux node.
- `poe`: a managed PoE switch of the IoT-LAB types (`cisco`, `sg350`,
  `juniper`, `tplink`), or any switch of the POWER-ETHERNET-MIB through
  SNMP (`snmp`). Also the open Linux nodes without gateway
  (`node_custom`, `gw_type: none`: Jetson Nano, Jetson Orin, Raspberry Pi
  4 and 5), power cycled at the start and at the end of each experiment.

Each gateway boots the gateway image over the network once and stays up:
an experiment talks to the gateway code, it doesn't power the gateway.

One-time boot setup:

| Node | Boot |
|---|---|
| Raspberry Pi 2, 3, 4 (gateway, or open Linux node for the 4) | SD card with U-Boot and the first stage script, written by `playbooks/local/sdcard.yml` (below) |
| Raspberry Pi 5 | EEPROM network boot (`rpi-eeprom-config`, BOOT_ORDER with network first), no SD card |
| A8 | U-Boot of the NAND (IoT-LAB A8 hardware) |
| Jetson Nano | U-Boot network boot of its QSPI firmware (iot-lab-local-boot, jetson-nano) |
| Jetson Orin | UEFI PXE boot over IPv4 first in its boot order ([OPEN_LINUX_ROOTFS.md](OPEN_LINUX_ROOTFS.md)) |

### Gateway with several open nodes

A Raspberry Pi 3 gateway with up to four open nodes on USB (DWM1001 and
DWM3001 with their J-Link OB, as in Toulouse): one `custom` node per open
node in `conf/local/local.yml`, all with the MAC address of the gateway
(`hwaddr`), each with the USB serial number of its J-Link (`usbserial`,
`cat /sys/bus/usb/devices/*/serial` on the gateway, or `lsusb -v`), and
`gw_detail: virtual` on all but the gateway itself (example in
`conf/local/local.yml.example`). In `poe` mode, the `port` of the gateway,
on one of them.

The gateway gets the address of its node; the others are added by
`gateway-server-network`, one gateway server per open node, as on the sites
([INSTALL_SITE.md](INSTALL_SITE.md), Gateways with several open nodes).
`./iotlab-local check` checks each open node at its address; one that
doesn't answer while its gateway does means a missing `open_node<N>/` in
the configuration of the gateway: run `./iotlab-local setup` again.
After adding or changing a `usbserial`: `./iotlab-local setup`, then
reboot the gateway (power cycle): its udev rules
(`/dev/iotlab/tty_<usbserial>`, the serial port of each open node) are
read at boot.

The preflight refuses a MAC address shared by nodes of another group than
`custom`, without `usbserial`, with the same `usbserial`, or with more than
one gateway (`gw_detail` other than `virtual`).

### SD card of a Raspberry Pi

```bash
export ANSIBLE_CONFIG=conf/local/ansible.cfg
ansible-playbook playbooks/local/sdcard.yml -e node=custom-1
```

It writes `~/.local/share/iotlab-local/sdcard/<node>.img` (one FAT32
partition: firmware, `config.txt`, `u-boot.bin`, and
`roles/nodes/rpi_gateway/files/bootscr/boot.scr.rootfs` as `boot.scr`,
which loads `<node address>/boot.scr` from the TFTP server) and prints
the `dd` command; it never writes to a device. Needs `mkfs.fat`
(dosfstools), `mcopy` (mtools) and `sfdisk`, no root. Boot files:
`roles/nodes/rpi_gateway/files/boot-sd` (Raspberry Pi 2 and 3) and
`roles/nodes/rpi_gateway/files/boot-sd-rpi4` (Raspberry Pi 4), the ones of
the testbed ([RPI_BOOT_FILES.md](RPI_BOOT_FILES.md)), or
`-e sdcard_boot_dir=<directory>`.

### PoE switch

```yaml
power:
  mode: poe
  switch:
    type: tplink          # cisco, sg350, juniper, tplink, snmp
    ip: 172.16.207.250    # in 172.16.<nodes_subnet>.0/21
    user: admin           # cisco (default root); juniper: always iotlab
    password: "..."
nodes:
  - group: node_custom
    node_id: 7
    alias: jetson-nano-1
    hwaddr: "48:b0:2d:00:00:07"
    archi: jetson-nano:maxwell   # jetson-orin:ampere, rpi4:none, rpi5:none
    gw_type: none
    cn_type: "no"
    port: 7               # PoE port of the switch (stack: default 1)
```

Give the switch a static management address in the nodes network, not
one of the services (`.192` to `.197` and `.254` of
`172.16.<nodes_subnet + 7>`): the site-command container reaches it
there. The password stays in `/iotlab/conf/site-command/etc` (root only).
The community of an snmp switch stays there too. Cisco and TP-Link
switches also accept the key
`~/.local/share/iotlab-local/secrets/ssh_switch.pub` (RSA, generated on
the first run). The host key of the switch is accepted at the first
connection.

#### SNMP switch

`type: snmp` drives the PoE of the ports through SNMP v2c, with the
POWER-ETHERNET-MIB of RFC 3621 (`pethPsePortAdminEnable.<stack>.<port>`,
1 on, 2 off, read back after each change): no CLI needed on the switch.

```yaml
power:
  mode: poe
  switch:
    type: snmp
    ip: 172.16.207.250
    community: "..."      # read-write SNMP v2c community
```

On the switch (the menus depend on the vendor):

- management address: static, as above;
- SNMP v1/v2c: a read-write community, enabled, open only to the
  site-command container (`172.16.<nodes_subnet + 7>.197`,
  `172.16.207.197` by default); replace or disable any default
  read-write community (such as `private`).

`port` of a node: the number of the port on the switch (index of the
MIB), `stack` 1. Check the switch before the setup, from this machine
(package `snmp`):

```bash
snmpget -v2c -c <community> 172.16.207.250 1.3.6.1.2.1.105.1.1.1.3.1.<port>   # 1: powered
snmpset -v2c -c <community> 172.16.207.250 1.3.6.1.2.1.105.1.1.1.3.1.<port> i 2 # off
```

The community is in clear on the nodes network (SNMP v2c): keep this
network to the testbed.

Power a node by hand:

```bash
sudo docker exec site-command iotlab-node-power cycle jetson-nano-1
```

The open Linux nodes without gateway boot their idle image (released
tags: `open_linux_rootfs_tags`) outside the experiments.

## Setup

```bash
cp conf/local/local.yml.example conf/local/local.yml
vi conf/local/local.yml        # nodes_interface, nodes
export ANSIBLE_CONFIG=conf/local/ansible.cfg
ansible-playbook -K playbooks/local/setup.yml
```

`-K` asks for your sudo password: the playbook configures this machine as
root. Run it again after a change of `conf/local/local.yml`: it is
idempotent. Tags restrict a run (`--tags compose`, `--tags
configure_dhcp`, ...); the checks of the `local/preflight` role always run.

### What the setup changes

What the playbook changes on this machine:

- NetworkManager connections `iotlab-nodes` (bridge `br-iotlab-nodes`,
  the router addresses of the nodes, `172.16.<subnet+7>.254/21`,
  `10.0.<subnet+7>.254/21`, `fdab:ad1e:1071:4800:ff::/64`, never the
  default route) and `iotlab-nodes-port` (the nodes interface, port of
  the bridge);
- `/usr/local/sbin/iotlab-local-net` and the
  `iotlab-local-net.service` unit (at boot): the macvlan Docker network of
  the services on the bridge (`iotlab_nodes`), IPv4 forwarding, three
  `DOCKER-USER` rules (forward the nodes out, their replies in, the web
  shell of the websocket service to the nodes) and the NAT of the nodes;
  nothing is flushed;
- the `nfs` and `nfsd` modules (`/etc/modules`) and the `loop` module
  (`/etc/modules-load.d/loop.conf`), for the disks of the experiments;
- a block of node names (and aliases) in `/etc/hosts`;
- `/iotlab` (configuration, data, compose files);
- the web portal, built in a `node` container as you, in
  `/tmp/testbed-webportal` (removed after the build).

Nothing else: no package installed, no hostname, DNS, NTP, firewall or
disk configuration, no IoT-LAB admin key.

## Stopping and starting

The testbed starts at boot (`iotlab-local-net.service`). To stop it, and
start it again later without deploying anything:

```bash
export ANSIBLE_CONFIG=conf/local/ansible.cfg
ansible-playbook -K playbooks/local/stop.yml
ansible-playbook -K playbooks/local/start.yml
```

`stop.yml` refuses to stop while OAR has jobs (stop the experiments
first, or `-e local_stop_force=true`). It removes the containers of the
site, then of the main server (`docker compose down`, the data stays in
`/iotlab`), disables the boot unit (the testbed stays stopped across
reboots), and removes the nodes network: the Docker network
`iotlab_nodes`, the `DOCKER-USER` and NAT rules of the bridge, and the
`iotlab-nodes` connections (bridge `br-iotlab-nodes`), the nodes
interface is free for something else. `-e local_stop_network=false` keeps
the nodes network. The network script, the unit and the `/etc/hosts`
block stay.

`start.yml` sets the nodes network up again (the `local/network` role of
the setup), enables the boot unit, starts the main server, then the site,
and mounts the idle root filesystems of the nodes without gateway. The
services are not deployed again: run `setup.yml` after a change of
`conf/local/local.yml`. Nodes left powered on during the stop may need a
power cycle; OAR may have marked them `Suspected` (`oarnodesetting -s
Alive` in the oar-server container).

To start from scratch, stop the testbed before deleting `iotlab_dir` and
`~/.local/share/iotlab-local`: containers still running would keep their old
passwords.

## Removing the testbed

There is no uninstall command. `stop.yml` (above) removes the containers,
the nodes network and its rules, and disables the boot unit; then, as
root, remove what stays:

```bash
sudo rm /etc/systemd/system/iotlab-local-net.service /usr/local/sbin/iotlab-local-net
sudo systemctl daemon-reload
sudo sed -i '/# BEGIN IOT-LAB LOCAL TESTBED NODES/,/# END IOT-LAB LOCAL TESTBED NODES/d' /etc/hosts   # the node names
sudo sed -i '/^nfsd\?$/d' /etc/modules                # unless NFS is used for something else
sudo rm /etc/modules-load.d/loop.conf
sudo rm -r /iotlab                                    # iotlab_dir: configuration and data
rm -r ~/.local/share/iotlab-local                     # secrets, env file and logs
sudo docker image ls | grep -E 'fitiotlab|iot-lab'    # then docker image rm the images you don't need
```

## Secrets

No vault: the environment `env/local` doesn't link the vault of the
testbed (`secrets.yml`), and the playbook refuses to run if it does. The
service passwords, the ssh key pairs (site manager, nodes, switch, web
shell) and
the sshd host keys of the gateways are generated on the first run in
`~/.local/share/iotlab-local/secrets` (yours, mode 0700) and kept by the
next runs.

## Default user

Your login, uid and ssh public key, a plain user (not admin). Its password
is in `~/.local/share/iotlab-local/secrets/user`. The experiment results are
written in `/iotlab/data/users/<login>/.iot-lab/<exp_id>/` (a link to `.senslab`), owned by your
uid.

The LDAP entries are loaded on the first start of the ldap container
only: after a change of the user (login, key), reset the database (the
users are lost):

```bash
sudo docker compose -f /iotlab/docker-compose.main.yml stop ldap
ansible-playbook -K playbooks/local/setup.yml -e ldap_reset=true --tags ldap,compose
```

The admin account of the testbed is `webportal` (password in
`secrets/ldap_webportal`): the OAR prologue and epilogue and the websocket
service use it. The administration goes through the containers
(`oarnodesetting` in oar-server, `./iotlab-local power`, the LDAP of the
ldap container as `cn=Manager,dc=senslab,dc=info`, password in
`secrets/ldap_admin`) or through the API on 8081 with that account, e.g.
`curl -u "webportal:$(cat ~/.local/share/iotlab-local/secrets/ldap_webportal)"
http://127.0.0.1:8081/api/experiments/total/all`.

A testbed set up before (default user in the admin group of the LDAP, a
portal with a login): remove your login from the admin group, without
reset,

```bash
printf 'dn: cn=admin,ou=Group,dc=senslab,dc=info\nchangetype: modify\ndelete: memberUid\nmemberUid: %s\n' "$USER" |
  sudo docker exec -i ldap ldapmodify -x -H ldap://localhost -D cn=Manager,dc=senslab,dc=info \
    -w "$(cat ~/.local/share/iotlab-local/secrets/ldap_admin)"
```

(or the reset above), then build the portal again (`-e
local_webportal_build=always`, Web portal).

## Using it

```bash
source ~/.local/share/iotlab-local/env    # IOTLAB_API_URL, IOTLAB_PASSWORD_FILE, IOTLAB_DOMAIN
iotlab-status --nodes
iotlab-experiment submit -n test -d 20 -l local,custom,1,firmware.elf
nc custom-1 20000                         # serial port of the open node
ssh root@custom-1                         # the gateway, with your key
```

Your `~/.iotlabrc` (IoT-LAB credentials) is never touched: the CLI reads
the local credentials from `IOTLAB_PASSWORD_FILE`.

The CLI builds the node names of `-l <site>,<archi>,<ids>` with the domain
of `IOTLAB_DOMAIN` (`iotlab.internal`): cli-tools 3.4.0 or later. An older
CLI uses the domain of the IoT-LAB testbed and the testbed manager refuses
the nodes (`Invalid experiment nodes part`): select them by their
properties instead, e.g. `-l
1,archi=nrf52840dk:multi+site=local,firmware.elf`.

Node names: `<group>-<node_id>.local.iotlab.internal` (site `local`,
domain `iotlab.internal`), short names in `/etc/hosts`. A node with an
`alias` is known to the API, `iotlab-status` and `-l` by its alias: the
`nrf52840dk-1` alias of `custom-2` is `-l local,nrf52840dk,1`, its serial
port `nc nrf52840dk-1 20000` (pyserial: `socket://nrf52840dk-1:20000`).

Logs: `journalctl -t site-manager`, `-t testbed-manager`, `-t dhcpd`,
`-t nfsd`, `-t oar-server`, `-t bind`, `-t site-command`,
`-t iotlab-node-power`, `-t iotlab-user-image`, `-t apache2`, `-t websocket`.

## Web portal

Open `http://localhost:8080/testbed/` (`http://localhost:8080/` redirects
there): no login, you are the default user. Apache authenticates every
request of `/api` as this user with the password of
`~/.local/share/iotlab-local/secrets/user`, as the CLI.

**Anything that can reach `127.0.0.1:8080` acts as you**: every account
and process of this machine, and anyone it lets in (an SSH tunnel). It is
meant for a single-user machine. On a shared machine, the other users get
your experiments, nodes and tokens: don't run the local testbed there.

The credentials are in `/iotlab/conf/apache2/iotlab-local/api-auth.conf`
(`<iotlab_dir>/conf`, root, mode 0600, directory 0700), mounted in the
`www` container and read by the Apache master process (root) at its
start. The portal build holds no credential. Apache always replaces the
`Authorization` header and drops the cookies of `/api` (a session of an
older portal never takes over), and refuses a request of `/api` with a
`Host` other than `localhost` or `127.0.0.1` (DNS rebinding), with the
`Origin` of another page, or from another site (`Sec-Fetch-Site`): the
pages of other sites open in your browser can't use the API as you.

The `www` container (Apache) listens on `127.0.0.1:8080` only
(`local_www_port`), plain HTTP:

| Path | To |
|---|---|
| `/testbed` | the portal files, `/iotlab/data/www/testbed-webportal` |
| `/api` | the testbed manager (the same API as the CLI on 8081) |
| `/ws/local` | the websocket service of the site (serial, web shell, sniffer) |

The portal is testbed-webportal Vue 3 built in its local mode (`npm run
build:local`, `testbed_webportal_build_mode: local`): it reads your user
from `/api/user` and shows "Local testbed API unreachable" (with a retry)
instead of a login page when it can't. It has no login, signup, password
reset, logout nor administration page, nor the password change and the
account deletion of the account page. It keeps the experiments, the
nodes, the monitoring profiles, the firmwares, the terminals and your
personal API tokens. The token issuer is `http://localhost:8080/api`. The
testbed manager is `2.0.0-rc8` or later.

Through `/api`: nodes and their state, experiments (submit with a
firmware, details, stop), the account and its tokens. Through `/ws/local`
(the portal opens `ws://localhost:8080/ws/local/...`, the origin of the
page): the serial terminal, the web shell of the open Linux nodes and the
sniffer panel (nodes with a control node). Not in the local testbed:
signup and password reset mails (no mail server), the camera, the
streaming of the measures.

Build: `main/deploy_testbed_webportal`, in a `node` container (Docker for
your account, a few minutes for `npm install`), when no portal is deployed
(`local_webportal_build: missing`); `always` builds it again, `never`
skips it:

```bash
ansible-playbook -K playbooks/local/setup.yml --tags webportal -e local_webportal_build=always
```

The setup clones the portal from its public repository
(`testbed_webportal_url`) at `testbed_webportal_version` (by default a
commit of its `release-candidate` branch): nothing to clone or to set. To
build your own changes, commit them in a local clone and set in
`conf/local/local.yml`

```yaml
testbed_webportal_url: /path/to/testbed-webportal
testbed_webportal_version: my-branch
```

(a branch, a tag or a commit), then build again with the command above.
The setup stops on a failed build. The released versions (v1.5 and
earlier) call `https://<host>/api` and don't work here, nor the versions
without `build:local`.

New password of the default user: change it through the API (any
password of the policy: an upper case letter, three lower case ones, a
digit, a special character), keep it in `secrets/user`, then redeploy the
Apache configuration only (`--tags www` restarts `www`; the portal is not
built again; the CLI credentials follow). The password change revokes your
personal API tokens.

```bash
cd ~/.local/share/iotlab-local
old=$(cat secrets/user); new="Iot-lab1-$(openssl rand -hex 12)"
curl -fsS -u "$USER:$old" -X PUT -H 'Content-Type: application/json' \
  -d "{\"old_password\": \"$old\", \"new_password\": \"$new\", \"confirm_new_password\": \"$new\"}" \
  http://127.0.0.1:8081/api/user/password
(umask 077 && printf '%s\n' "$new" > secrets/user)
cd - && ansible-playbook -K playbooks/local/setup.yml --tags www
```

(`$USER`: your login, or `local_user.login` of `conf/local/local.yml`.)

From another machine: an SSH tunnel keeps the name `localhost`
(`ssh -L 8080:localhost:8080 <this machine>`, then
`http://localhost:8080/testbed/` there); the tunnel gives your account to
anything that reaches its local port. Never publish the port on another
address: plain HTTP, and no login.

## Site commands

The site manager runs as uid 1000 without the Docker socket or the switch
password: the node power and the user image pulls run in the
`site-command` container (`HOST_POWER`, `192.168.<servers_subnet>.198`), as on the
testbed site hosts. Its sshd (port 2222) only accepts the site manager
key, restricted to `iotlab-site-command` (`on|off|cycle <node>`,
`user-image pull ...`). The container is root on this machine through
the Docker socket.

Its image is published, `fitiotlab/iot-lab-site-command`. To test a
change of `docker/site-command`, set `local_site_command_version: local`
in `conf/local/local.yml`: the playbook builds the image at each run.

User images (`image` association of the open Linux nodes in
`iotlab-experiment submit`, cli-tools `feat/user-images`):
pulled by the Docker of this machine, unpacked in
`/iotlab/data/user-images`. They share the image cache of your own
Docker: a refused image is removed (`docker image rm <reference>`), and
the cache is cleaned after each pull (`iotlab-user-image gc`: the images
pulled for the testbed only).

## Nodes removed from the configuration

A node removed from `conf/local/local.yml` leaves DHCP, DNS, `/etc/hosts`
and the power table at the next run, not OAR: its resource stays (Absent
or Suspected). Remove it in the oar-server container (`oarnodesetting -s
Dead -h <node>.local.iotlab.internal`).

## Updating

`git pull`, then the playbook again. The compose files only pull the
missing images: update the published ones with

```bash
sudo docker compose -f /iotlab/docker-compose.main.yml pull
sudo docker compose -f /iotlab/docker-compose.site.yml pull
```

then the playbook (`--tags compose`). The web portal is built again when
asked (`-e local_webportal_build=always`).

## Addresses

| Network | Addresses |
|---|---|
| Services (`iotlab_default`, bridge `br-iotlab-srv`) | `192.168.<servers_subnet>.0/24` (default 0): ldap .1, dns .2, OAR .3-.6, www .7, testbed manager .9, site manager .193, tftp .195, nfs .196, cron .197, site-command .198, websocket .199, this machine .254 |
| Gateways (`iotlab_nodes`, macvlan on `br-iotlab-nodes`) | `172.16.<subnet>.0/21` (m3 +2, a8 +4, custom +6 on the third byte), services on `172.16.<subnet+7>`: dns .192, site manager .193, dhcp .194, tftp .195, nfs .196, site-command .197, websocket .198, this machine .254 |
| Open nodes (behind a gateway, or without gateway in `node_custom`) | `10.0.<subnet>.0/21`, this machine `10.0.<subnet+7>.254` |
| IPv6 (unique local) | `fdab:ad1e:1071:4800::/64`, per-node `/64` from `fdab:ad1e:1071:4801::` |

`servers_subnet` (default 0) and `nodes_subnet` (default 200, a multiple
of 8) move the IPv4 ranges. The playbook stops when one of them is already
routed on this machine (your home or office network, a VPN, another
Docker network): `192.168.0.0/24` is the network of many home routers.
To change them after a first run, stop the testbed first
(`playbooks/local/stop.yml`: it removes its Docker networks), then run
the setup playbook.

Ports on `127.0.0.1` only: 8081 (REST API, CLI), 8080 (www: web portal,
API, websocket).

The websocket service reaches the open Linux nodes (10.0) through this
machine, masqueraded by Docker: the key of the web shell on the nodes is
accepted from its two addresses and from `10.0.<subnet+7>.254`
(`release_experiment_shell_from` of `env/local`).

The open A8 nodes get a route to their M3 prefix
(`fdab:ad1e:1071:48xx::/64`) through the node, as on the sites (border
router experiments), without IPv6 forwarding on this machine.

DNS: the dns container forwards to the resolver found at setup time
(`dns_forwarder` to set one). On a laptop that moves between networks, it
falls back to a full resolution from the root servers when that resolver
is gone (slower, and blocked on some networks): set `dns_forwarder` to a
public resolver, or run the playbook again (`--tags install_bind,compose`).

## Troubleshooting

Start with `./iotlab-local check`: it names the first step that fails on each
node, with the fix.

| Symptom | Cause | Fix |
|---|---|---|
| sudo refuses the password | it is the password of your login on this machine, not an IoT-LAB one | `sudo -v` to check it |
| A gateway stalls on `Loading: #T T T` in U-Boot and resets, it answers ping or DHCP only | frames lost on the way to the node, here a USB hub between the machine and the USB Ethernet adapter | plug the adapter directly into the machine; then check the cable and the switch port |
| The setup stops on `Wait for OAR server container` | containers of an earlier session are running | `./iotlab-local stop`, then `./iotlab-local setup` |
| `password authentication failed for user "oar"` in `docker logs oar-server` | the OAR database keeps the password of its creation, the secrets in `~/.local/share/iotlab-local/secrets` are newer | `./iotlab-local stop`, delete `<iotlab_dir>/data/oar-postgres/pgdata` (all the OAR jobs are lost), `./iotlab-local setup` |
| `Nodes network FAILED` | no link on the interface of the nodes | plug the adapter and its cable to the switch |
| `no DHCP request from this node` | the node is off, not cabled, or its MAC address is wrong in `local.yml` | check them; `./iotlab-local power <node> cycle` |
| `it doesn't finish its boot` | the node boots, then stops: kernel, device tree, or a bad SD card | connect a serial console |
| `the node still runs its previous image` | a node keeps the image it booted | power cycle it |
| `no serial port of the open node` | USB cable, or a board the image doesn't know | check the cable; a newer image in `gateway_rootfs_tags` |
| `state Suspected` | the node didn't answer at some point | it comes back within a minute once it answers |
| `Invalid nodes state` when submitting | same as above | `./iotlab-local check <node>` |
| `HTTP Error 401` of the CLI | the environment of the local testbed is not loaded | `source ~/.local/share/iotlab-local/env` |
| SD card I/O errors | card or reader | try another one: `./iotlab-local sdcard` verifies what it writes |
| The setup stops on `Clone testbed-webportal repository` or `Checkout requested version` | no access to github.com, or `testbed_webportal_url` is a local clone without this version | check the access, or remove `testbed_webportal_url` from `conf/local/local.yml` (Web portal) |
| `http://localhost:8080/testbed/` answers 403 Forbidden | the portal is not built | `--tags webportal -e local_webportal_build=always`, or `./iotlab-local logs www` |
| The portal shows "Local testbed API unreachable", the API refused the local user (HTTP 401) | the Apache configuration doesn't hold the password of `secrets/user` | `ansible-playbook -K playbooks/local/setup.yml --tags www` |
| The portal shows "Local testbed API unreachable", no answer or HTTP 502/503 | the testbed manager or the LDAP is down | `./iotlab-local check`, `./iotlab-local logs testbed-manager` |
| The portal shows a login page | a portal built before the local mode | `--tags webportal -e local_webportal_build=always` |
| `/api` answers 403 Forbidden in the browser | the page is not on `localhost` or `127.0.0.1`, or a page of another site calls it | open `http://localhost:8080/testbed/` |

## Not supported

- User scripts (`iotlab-experiment script`) and the experiment firewall:
  no frontend.
- https.

## CI

`playbooks/local/render.yml` renders the configuration of
`tests/local/local.yml` into a directory, nothing applied
(`.github/workflows/checks.yml`).
