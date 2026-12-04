# Keys of the example deployment

The playbooks read the keys of the testbed from this directory
(`site_keys_dir` in `env/example/group_vars/all/example_vars.yml`).
No key is committed: create them here, git ignores them (`.gitignore`).

| File | Content | Used by |
|------|---------|---------|
| `admin_authorized_keys` | public keys of the administrators, one per line | `root` of the hosts, the frontends, the gateways and the open Linux nodes |
| `servers_authorized_keys` | public keys of `root` of the site hosts, one per line | `root` of the gateways and the open Linux nodes |
| `ssh_sm_id_rsa.pub` | public key of the site manager (`ssh_sm_public_key`) | the site manager commands of the site hosts and the frontends |
| `ssh_nodes_id_rsa.pub` | public key of the nodes key pair | the gateway images |
| `sshd_gateway_keys.tar.gz.vault` | sshd host keys of the gateways, `sshd_gateway_keys/ssh_host_*` | the gateway images |

Commands, from this directory:

```sh
# Administrators: append the public key of each one
cat ~/.ssh/id_ed25519.pub >> admin_authorized_keys

# Site hosts: site/setup_host.yml generates the root key of each site host
# and appends it to servers_authorized_keys of this directory (site_keys_dir).
# The file must exist first: the variables read it, and the task that appends
# to it does not create it
touch servers_authorized_keys

# Site manager key pair: the private key goes in ssh_sm_private_key
ssh-keygen -t rsa -b 4096 -N '' -C site-manager -f ssh_sm_id_rsa
# Nodes key pair: the private key goes in ssh_nodes_private_key
ssh-keygen -t rsa -b 4096 -N '' -C nodes -f ssh_nodes_id_rsa

# sshd host keys, the same on every gateway
tmp=$(mktemp -d)
mkdir -p "${tmp}/etc/ssh" "${tmp}/sshd_gateway_keys"
ssh-keygen -A -f "${tmp}"
mv "${tmp}"/etc/ssh/ssh_host_* "${tmp}/sshd_gateway_keys/"
tar -C "${tmp}" -czf sshd_gateway_keys.tar.gz.vault sshd_gateway_keys
rm -rf "${tmp}"
# Optional: encrypt it, the playbooks decrypt it with the vault password
ansible-vault encrypt sshd_gateway_keys.tar.gz.vault
```

Then copy the private keys `ssh_sm_id_rsa` and `ssh_nodes_id_rsa` into
`ssh_sm_private_key` and `ssh_nodes_private_key` (in a vault in a real
deployment) and delete them from this directory.
