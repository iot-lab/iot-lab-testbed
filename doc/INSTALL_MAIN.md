# Main Server Installation

The main server runs the web portal, the REST API (testbed manager), OAR,
LDAP, DNS and the OpenVPN server of the sites. The commands below use the
example inventory, `env/example` (main host `main-host`, `main.example.org`):
copy `env/example` and `conf/example` to start an inventory of your own, or
use a private repository (see the README of this repository).

## Clone the iot-lab-yocto repository

The `upload_yocto` role expects the [iot-lab-yocto](https://github.com/iot-lab/iot-lab-yocto)
repository to be cloned at the same level as this repository.

```bash
git clone https://github.com/iot-lab/iot-lab-yocto.git ../iot-lab-yocto
```

## Export the Ansible configuration

From the root of the repository, export the `ANSIBLE_CONFIG` environment
variable to point to the configuration of the inventory:

```bash
export ANSIBLE_CONFIG=conf/example/ansible.cfg
```

## Add a host entry in the SSH config

Add a `Host` block for the new server in the SSH config of the inventory
(`conf/example/ssh_config`, the `ssh_args` of `ansible.cfg`, and
`iotlab_ssh_config` of the inventory for the commands run on the
controller):

```
Host <name>-host
    HostName <fqdn or IP>
    User root
    Port 2222
```

Example:
```
Host main-host
    HostName main.example.org
    User root
    Port 2222
```

The bootstrap below moves the SSH server of the main and site hosts to port
2222, and their firewall only accepts 2222 on the WAN: `conf/example/ssh_config`
has `Port 2222` for `main-host` and `site1-host`. The bootstrap itself
connects on port 22 (`ansible_port: 22` in the playbook overrides the
`Port` of the SSH config). The SSH frontends (`site1-srvssh`) keep port 22
behind their site host. A wildcard block (`Host *-host` with `User root`
and `Port 2222`) saves repeating these lines for every host.

## Add the host to the Ansible inventory

In `env/example/hosts/main`, the main host is the only member of the
`main_host` group:

```ini
[main_host]
main-host
```

## Create the host group variables

Create `env/example/group_vars/main_host.yml` with the machine-specific
configuration.

Required keys: `host` (network interface and IPs), `services` (internal container IPs),
`site_name`, `www_server` and `api_server`. See `env/example/group_vars/main_host.yml`
for a complete example.

`www_server` and `api_server` must be two distinct public FQDNs resolving to this host.

The variables defined here override `env/common/group_vars/all/global_vars` for this host
only. Ansible merges dicts (`hash_behaviour = merge`), so only the keys you specify are
overridden - for example `lvm.lv_main_size` overrides the global default while keeping the
other `lvm.*` keys unchanged.

The keys of the testbed (administrators, site manager, nodes) are files of
`site_keys_dir`: create them first, as described in
[env/example/files/site_keys/README.md](../env/example/files/site_keys/README.md).

## Token authentication of the API

The testbed manager signs the API tokens and the session cookie of the web
portal with `tm_jwt_private_key` (secret, in the vault of the environment):
the PEM of an EC P-256 key, generated with
`openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256`. Empty, the
tokens are disabled and the API accepts HTTP Basic only. `tm_jwt_key_id`
names the key (change it with the key). `tm_forwarded_allow_ips` (default:
the address of the www container) is the proxy trusted for the client
address and scheme; without it every request seems to come from Apache.

The access log of the testbed manager records `<login> <scheme>` with scheme
`basic`, `basic-token`, `bearer` or `cookie`: to count who still uses
passwords, keep the non-401 lines only.

A password changed through the testbed manager (`/api`) revokes the tokens
and sessions of the user. A password changed elsewhere (the Java `/rest` API
until its shutdown, the LDAP tools) does not: remove
`<experiments>/<login>/.iotlab-tokens.json` by hand (experiments directory:
`/iotlab/data/testbed-manager/experiments`).

Deployment order of the token authentication:

1. the signing key in the vault of the environment (`tm_jwt_private_key`),
   then the testbed manager (its environment file and the headers of the
   Apache proxy, role `configure_www`);
2. the streaming proxy;
3. the web portal, last: it logs in with the session cookie only and has no
   fallback when the testbed manager has no key.

A rollback of the testbed manager to a version without tokens means a
rollback of the web portal too.

## Bootstrap SSH admin access

Run the `bootstrap_admin_ssh` playbook against the new server. This playbook connects on port 22 (fresh install default), deploys the admin authorized keys, and reconfigures SSH to use port 2222.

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
ansible-playbook playbooks/bootstrap_admin_ssh.yml -e "target_host=main-host" -u <user> -b -K
```

After this step the server is reachable on port 2222 as root. Verify:

```bash
ssh -F conf/example/ssh_config main-host
```

## Run the setup_host playbook

```bash
ansible-playbook playbooks/main/setup_host.yml -l main-host
```

To run only specific roles use `--tags`:

```bash
ansible-playbook playbooks/main/setup_host.yml -l main-host --tags configure_docker
```

## Access the webportal

Once `setup_host.yml` has completed, the main server is accessible at `http://<www_server>`
(`www_server` is set in the host's group variables, `main.example.org` in
`env/example/group_vars/main_host.yml`).

To log in and bootstrap the testbed, use the `webportal` account. Its
password is `ldap.webportal_passwd` of the inventory (a `CHANGE_ME`
placeholder in `env/example/group_vars/all/example_vars.yml`, in a vault in
a real deployment).

## Web site

Apache serves the web site at `/` of `www_server` in one of two ways
(`www_site_source`, role `configure_www`):

- `proxy` (default): Apache proxies `/` to `www_site_proxy_url`
  (`https://iot-lab.github.io/`, the site published on GitHub Pages).
- `local`: Apache serves `/iotlab/data/www/site` (`/var/www/site` in the
  `www` container), a build of the
  [iot-lab-www](https://github.com/iot-lab/iot-lab.github.io) Jekyll site
  copied by `playbooks/main/deploy_www_site.yml`: to test a version of the
  site that is not published yet.

The other paths do not change: `/testbed` (web portal), `/api`, `/rest`,
`/legacy`, `/streaming`, `/ws`, `/camera`, `/yocto-images` and the
`/.well-known` directory of certbot. A page of the site under one of these
paths is hidden by them, as with the proxy (the `/testbed` page of the site).

Switch a host to the local site, in its group variables:

```yaml
www_site_source: local
www_site_url: https://github.com/iot-lab/iot-lab.github.io.git  # or a local path
www_site_version: <branch, tag or commit>
```

Then apply the Apache configuration and the mount of the `www` container
(`restart_docker` recreates the containers of the compose file), and build
and deploy the site:

```bash
ansible-playbook playbooks/main/setup_host.yml -l main-host --tags configure_www,configure_docker,restart_docker
ansible-playbook playbooks/main/deploy_www_site.yml -l main-host
```

`deploy_www_site.yml` clones `www_site_url` at `www_site_version` on the
machine running Ansible, builds it with Jekyll in a Docker container
(`www_site_build_image`, `bundle install` then
`JEKYLL_ENV=production bundle exec jekyll build`, with `url` set to
`https://<www_server>`, `www_site_jekyll_url`), and copies `_site/` to the
host with rsync (files of a previous build removed). It refuses to run when
`www_site_source` is not `local`. Run it again for a new version of the
site; the Apache configuration does not change.

Back to the proxy: remove `www_site_source` (or set it to `proxy`) and run
the `setup_host.yml` command above again. `/iotlab/data/www/site` stays on
the host, unused: remove it by hand.
