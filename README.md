# iot-lab-testbed

Ansible playbooks and roles, Docker images and tools to deploy an
[IoT-LAB](https://github.com/iot-lab) testbed: the main server (web portal,
REST API, OAR scheduler, LDAP, DNS, OpenVPN server of the sites), the
sites (site manager, NFS root of the nodes, DHCP, TFTP, websocket, SSH
frontend of the users) and the nodes (gateways, root filesystem images of
the gateways and of the open Linux nodes, PoE power).

Two ways to use it:

- a local testbed on one Linux machine, the nodes on a switch connected to
  a dedicated Ethernet interface ([doc/LOCAL_TESTBED.md](doc/LOCAL_TESTBED.md));
- a deployment on several hosts, a main host and one or more sites, from an
  inventory of your own (`env/example` is the starting point), in this
  repository or in a private one that uses this repository as a git
  submodule.

```
conf/local, env/local       local testbed (one machine)
conf/example, env/example   example of a deployment on several hosts
env/common                  variables, templates and files shared by the inventories
playbooks/                  local, main, site, nodes, debug
roles/                      common, main, site, nodes, local
docker/                     images of the services (ldap, oar, dhcp, nfs, tftp, ...)
tools/                      scripts of the nodes, the sites and the local testbed
iotlab-local                front end of the local testbed
doc/                        documentation (index below)
```

## Setup

The machine running Ansible needs Python 3.12 or later, git, rsync
(`ansible.posix.synchronize`) and Docker (the web portal is built on it by
`playbooks/main/deploy_testbed_webportal.yml`, the web site by
`playbooks/main/deploy_www_site.yml`).

Install Ansible in a virtualenv, with passlib (`password_hash()` of the KVM
guests: the `crypt` module is gone from Python 3.13), then the collections of
`requirements.yml`:

```bash
python3 -m venv ~/.venvs/iotlab-ansible
. ~/.venvs/iotlab-ansible/bin/activate
pip install --upgrade pip
pip install --upgrade "ansible-core>=2.20" passlib
ansible-galaxy collection install --upgrade -r requirements.yml
ansible --version
```

The collections go to `~/.ansible/collections` (or `ANSIBLE_COLLECTIONS_PATH`).
Run the `ansible-galaxy` command again after a change of `requirements.yml`,
and activate the virtualenv before running the playbooks.

The playbooks that connect to the gateways (`playbooks/nodes/uboot/rpi/*`)
run with Ansible 8 (ansible-core 2.15), from a virtualenv of its own: the
Raspberry Pi gateways on an old Yocto image have Python 3.8, which recent
ansible-core versions no longer support on the managed hosts.

```bash
python3 -m venv ~/.venvs/ansible8
~/.venvs/ansible8/bin/pip install 'ansible-core>=2.15,<2.16' passlib
~/.venvs/ansible8/bin/ansible-galaxy collection install -r requirements.yml
~/.venvs/ansible8/bin/ansible-playbook playbooks/nodes/uboot/rpi/check_rpi.yml -l <nodes>
```

## Local testbed in five commands

On a Debian or Ubuntu machine with Docker, an Ethernet interface for the
nodes only and the Setup above
([doc/LOCAL_TESTBED.md](doc/LOCAL_TESTBED.md#requirements)):

```bash
cp conf/local/local.yml.example conf/local/local.yml
vi conf/local/local.yml                      # nodes_interface, nodes
./iotlab-local setup                         # preflight, install, check (asks for your sudo password)
source ~/.local/share/iotlab-local/env       # CLI environment of the local testbed
iotlab-status --nodes
```

Then `iotlab-experiment submit ...` as on IoT-LAB, `./iotlab-local check`
when a node doesn't work. Everything else (power modes, SD cards of the
Raspberry Pi, addresses, troubleshooting) is in
[doc/LOCAL_TESTBED.md](doc/LOCAL_TESTBED.md).

## Deployment on several hosts

`env/example` and `conf/example` describe a small deployment: the main
host `main-host` (`main.example.org`), one site `site1` with its site host
`site1-host` and its SSH frontend `site1-srvssh`, three M3 nodes and a
Raspberry Pi 4 gateway with an RPi Pico open node (`custom-1`, alias
`rpi-pico-1`). The addresses are documentation ranges (`192.0.2.0/24`,
`198.51.100.0/24`, `2001:db8::/32`). Copy both directories to start an
inventory of your own (`env/<name>`, `conf/<name>`), then:

1. Create the keys of the testbed in `site_keys_dir`:
   [env/example/files/site_keys/README.md](env/example/files/site_keys/README.md).
2. Replace the `CHANGE_ME` secrets of
   `env/example/group_vars/all/example_vars.yml`, in an Ansible vault for a
   real deployment.
3. Describe how to reach the hosts in `conf/example/ssh_config` (the
   `ssh_args` of `conf/example/ansible.cfg` and `iotlab_ssh_config` of the
   inventory). The main and site hosts are reached on port 2222 (`Port
   2222`): the bootstrap below moves their SSH server there, and their
   firewall only accepts 2222 on the WAN.
4. Install the main server: [doc/INSTALL_MAIN.md](doc/INSTALL_MAIN.md).
5. Install each site: [doc/INSTALL_SITE.md](doc/INSTALL_SITE.md).
6. Add the nodes: [doc/ADD_NODES.md](doc/ADD_NODES.md).

The playbooks run from the root of the repository:

```bash
export ANSIBLE_CONFIG=conf/example/ansible.cfg
ansible-inventory --graph
# once per fresh host: port 22 with the account of the installation, then
# the admin keys, root login by key and sshd moved to port 2222
ansible-playbook playbooks/bootstrap_admin_ssh.yml -e target_host=main-host -u <user> -b -K
ansible-playbook playbooks/bootstrap_admin_ssh.yml -e target_host=site1-host -u <user> -b -K
ansible-playbook playbooks/main/setup_host.yml -l main-host
ansible-playbook playbooks/site/setup_host.yml -l site1-host
ansible-playbook playbooks/site/setup_frontend.yml -l site1-srvssh
ansible-playbook playbooks/nodes/add_nodes.yml -e target_site=site1
```

Useful options: `-l <host|group>` to limit a run, `--tags <role>` to run
one role (the tags are in the playbooks), `--check --diff` to see the
changes first, `-e <variable>=<value>` (for example `-e dhcp_debug=true`
with `--tags configure_dhcp`). `playbooks/debug/print_hostvars.yml -l
<host>` prints the variables of a host.

## Use it from a private repository

A real deployment has secrets (a vault), keys and host names to keep out
of a public repository. A private repository holds them and uses this one
as a git submodule, without copying its playbooks or roles:

```
<private>/
  iot-lab-testbed/              git submodule, pinned commit
  conf/<name>/ansible.cfg       inventory = ../../env/<name>
  conf/<name>/ssh_config
  env/<name>/                   hosts/, group_vars/, files/ (keys)
  env/common/                   private shared variables (vault, ...)
  playbooks/, roles/            private additions, if any
```

```bash
git submodule add https://github.com/iot-lab/iot-lab-testbed.git iot-lab-testbed
```

`conf/<name>/ansible.cfg` is a copy of `conf/example/ansible.cfg` with
three lines changed: `inventory`, `roles_path` (the public roles through
the submodule, before the private ones) and the `ssh_args` path. Keep the
rest: `ignore_patterns = ^files$` stops Ansible from reading the keys of
`env/<name>/files` as inventory sources, `hash_behaviour = merge` is what
the site variables rely on.

```ini
[defaults]
inventory = ../../env/<name>
become = false
# Allow to merge site vars with global vars
hash_behaviour = merge
# nice print
stdout_callback=debug
roles_path = ../../iot-lab-testbed/roles:../../roles
forks = 10

[inventory]
# env/<name>/files holds the keys of the testbed, not inventory sources
ignore_patterns = ^files$

[ssh_connection]
ssh_args = -F conf/<name>/ssh_config
```

Add `vault_password_file = <path>` to `[defaults]` when the inventory has
a vault.

The inventory sets the two roots: `project_root`, the root of the private
repository (the inventory, `download/`, the private files), and
`testbed_root`, the root of the public code (`tools/`, `docker/`, the
local roles):

```yaml
# env/<name>/group_vars/all/iotlab_vars.yml
project_root: "{{ ansible_config_file | dirname | dirname | dirname }}"
testbed_root: "{{ project_root }}/iot-lab-testbed"
```

The name of this file matters: Ansible loads the files of
`group_vars/all` in sorted order, the last one wins, and the public
`global_vars` (linked as `common_vars`, below) also sets `testbed_root`
(to `project_root`), `site_keys_dir` and `shared_files`. The private file
must sort after `common_vars` (`iotlab_vars.yml`, as the IoT-LAB private
repository, or `example_vars.yml` in `env/example`); a name sorting before
it (`acme_vars.yml`) is silently overridden, and `testbed_root` then points
to the private repository, where `tools/` and `docker/` do not exist.

`env/<name>/group_vars/all` links the public shared variables through the
submodule, as `env/example` does inside this repository:

```bash
cd env/<name>/group_vars/all
ln -s ../../../../iot-lab-testbed/env/common/group_vars/all/global_vars common_vars
ln -s ../../../../iot-lab-testbed/env/common/group_vars/all/gateway_rootfs_vars.yml .
ln -s ../../../../iot-lab-testbed/env/common/group_vars/all/open_linux_images_vars.yml .
ln -s ../../../../iot-lab-testbed/env/common/group_vars/all/open_linux_rootfs_vars.yml .
ln -s ../../../../iot-lab-testbed/env/common/group_vars/all/yocto_vars.yml .
```

and overrides, next to them in the private variables file, what is specific
to the deployment:
`site_keys_dir` (the keys, see
[env/example/files/site_keys/README.md](env/example/files/site_keys/README.md)),
`iotlab_ssh_config` (`conf/<name>/ssh_config`), the domain, mail, NTP and
DNS servers, the image versions, and the secrets in a vault
(`ansible-vault create env/<name>/group_vars/all/secrets.yml`, with
`vault_password_file` in `ansible.cfg`). `env/example/group_vars/all/example_vars.yml`
lists the variables to set.

The commands run from the root of the private repository, with the
playbooks of the submodule:

```bash
export ANSIBLE_CONFIG=conf/<name>/ansible.cfg
ansible-playbook iot-lab-testbed/playbooks/site/setup_host.yml -l <site>-host
```

Updating the public code is a submodule bump (`git -C iot-lab-testbed
pull`, then commit the new pinned commit), reviewed like any change.

## License

Apache License 2.0: [LICENSE](LICENSE), copyright notice in
[NOTICE](NOTICE). The license and copyright of each file are declared in
[REUSE.toml](REUSE.toml) ([REUSE](https://reuse.software/) specification),
the license text is in [LICENSES/](LICENSES/Apache-2.0.txt).

## Documentation

| Document | Content |
|----------|---------|
| [doc/LOCAL_TESTBED.md](doc/LOCAL_TESTBED.md) | A local testbed on one machine (CLI, nodes on a switch): start here |
| [doc/INSTALL_MAIN.md](doc/INSTALL_MAIN.md) | Main server installation |
| [doc/INSTALL_SITE.md](doc/INSTALL_SITE.md) | Site server installation |
| [doc/ADD_NODES.md](doc/ADD_NODES.md) | Adding or updating nodes on a site |
| [doc/NETWORK_SITE.md](doc/NETWORK_SITE.md) | Site server network architecture |
| [doc/RESOURCES_NETWORK_SITE.md](doc/RESOURCES_NETWORK_SITE.md) | Testbed resources network addressing |
| [doc/SWITCH.md](doc/SWITCH.md) | Starting, stopping and rebooting nodes (PoE) |
| [doc/GATEWAY_ROOTFS.md](doc/GATEWAY_ROOTFS.md) | Gateway root filesystem images |
| [doc/RPI_BOOT_FILES.md](doc/RPI_BOOT_FILES.md) | SD card boot files of the Raspberry Pi gateways, build of U-Boot |
| [doc/OPEN_LINUX_ROOTFS.md](doc/OPEN_LINUX_ROOTFS.md) | Open Linux root filesystem images, nodes without gateway |
| [doc/STREAMING.md](doc/STREAMING.md) | Streaming of the measures |
| [doc/WEB_SHELL.md](doc/WEB_SHELL.md) | Web shell of the open Linux nodes |
| [doc/BACKUP.md](doc/BACKUP.md) | Backup and restore of the main server, snapshots of a site frontend, keys of a site host |
| [doc/TROUBLESHOOTING.md](doc/TROUBLESHOOTING.md) | Commands to debug a site, and their expected output |
| [env/example/files/site_keys/README.md](env/example/files/site_keys/README.md) | Keys of a deployment |
