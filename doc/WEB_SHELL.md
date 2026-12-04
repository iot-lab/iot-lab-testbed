# Web shell

Root shell on the open Linux nodes of an experiment through iot-lab-websocket
(route `/ws/<site>/<exp_id>/<node>/shell`). The experiment token decides who opens a shell; the key of the
service only lets it reach the node.

Off on a site without these variables.

## Setup of a site

One key pair for all the sites of an inventory. On the nodes it only works
from the addresses of the websocket container of their site (`from=`):

```bash
ssh-keygen -t ed25519 -N '' -C websocket-shell -f shell_key
```

- `vault_websocket_shell_private_key`, in a vault of the inventory: content
  of `shell_key`
- in the group variables of each site with the web shell:

  ```yaml
  docker_websocket_version: <image with the shell route>
  websocket_shell_public_key: "<content of shell_key.pub>"
  websocket_shell_private_key: "{{ vault_websocket_shell_private_key }}"
  ```

`env/example` sets both keys for all its sites in
`group_vars/all/example_vars.yml` (`CHANGE_ME` placeholders).

```bash
ansible-playbook playbooks/site/setup_host.yml -l <site>-host \
    --tags release_experiment,configure_iptables,configure_docker,restart_docker
```

## What it does

- `release_experiment`: `start_stop_experiment/shell_authorized_key`, the public
  key restricted to the address of the websocket container (`from=`)
- `start_stop.py`: adds this key to `authorized_keys` of the experiment nodes
  (not of the idle nodes), and their host keys to
  `<data>/images/shell/known_hosts`, removed at the stop: the ed25519 key of
  the node on a root filesystem image; on the Yocto image, the public keys of
  the user, its host keys (links of `/var/run/ssh`, iot-lab-yocto). A failure
  on known_hosts is logged and the experiment starts without its shell
- `configure_docker`: `SHELL_KEY` and `SHELL_KNOWN_HOSTS` of the websocket
  container, read only mounts

## Limits

The user is root on the node: removing the key or changing the host key stops
the shell of that experiment. The private key is on the site host, mode 0600.
