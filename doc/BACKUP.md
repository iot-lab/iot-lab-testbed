# Backup / Restore

## Main Server Data

The main server runs its services in Docker. Its data (LDAP, OAR, SSH and
VPN keys, experiments) is backed up to the machine running Ansible, under
`~/backups/iot-lab/<platform>/main`.

> **Tip:** During a migration you can temporarily add a second main server entry in the inventory (`env/<env>/hosts/main`):
>
> ```ini
> [main_host]
> main-host      ansible_host=main.example.org      ansible_port=2222
> new-main-host  ansible_host=new-main.example.org  ansible_port=2222
> ```

Create a backup from the current main server (downloads data to your local machine):

```bash
ansible-playbook playbooks/main/backup/docker/backup_create.yml -l main-host
```

Restore a backup to the new main server (uploads data from your local machine):

```bash
ansible-playbook playbooks/main/backup/docker/backup_restore.yml -l new-main-host
```

The tokens of the users are files of the experiments directory
(`<login>/.iotlab-tokens.json`, with a `.lock` sidecar). A restore of a
backup brings back the tokens revoked since: after the restore, remove
`*/.iotlab-tokens.json` and `*/.iotlab-tokens.json.lock` from the restored
homes (`/iotlab/data/testbed-manager/experiments`); the users create their
tokens again.

A password changed outside the API of the testbed manager (the Java `/rest`
API until its shutdown, the LDAP tools) does not revoke the tokens of the
user: remove `<login>/.iotlab-tokens.json` of the experiments directory by
hand (`/iotlab/data/testbed-manager/experiments/<login>/.iotlab-tokens.json`).

## Site Frontend Snapshot (srvssh)

`playbooks/site/backup/snapshot_create.yml` takes a rollback point for a site
frontend before a destructive run of `install_frontend`, typically a Debian
distrib migration. `playbooks/site/backup/snapshot_restore.yml` rolls it back.

Both playbooks target the `sites` group and act on the site host, so limit them
to the `*-host` entry of the site, not to the `*-srvssh` guest.

### What is in the snapshot

| Item | Stored as |
|---|---|
| srvssh disk | LVM snapshot `srvssh-snapshot` in `vg_server`, or a qcow2 copy on non-LVM sites |
| libvirt domain | `/iotlab/backup/frontend/srvssh.xml` |
| Site configuration | `/iotlab/backup/frontend/site-conf.tar.gz` (`/iotlab/conf`) |
| Site-manager data | `/iotlab/backup/frontend/site-manager-data.tar.gz` |

User home directories (`/iotlab/data/users`) are deliberately left out. They
live on the site host and reach the frontend over NFS, so rebuilding the guest
does not touch them.

### Create a snapshot

The guest is shut down so the image is consistent, then restarted:

```bash
ansible-playbook playbooks/site/backup/snapshot_create.yml -l <site>-host
```

The playbook refuses to overwrite an existing snapshot. Pass
`-e snapshot_force=true` to replace it, or `-e snapshot_restart_guest=false`
to leave the guest down.

The LVM snapshot is created at the full size of the origin volume, read from
LVM rather than assumed from `lvm.lv_guest_size`, because `install_frontend`
rewrites the whole disk and a snapshot that runs out of copy-on-write space
becomes unusable. Check that `vg_server` has that much free before starting, plus
another `lv_guest_size` for the new guestbase if a migration follows:

```bash
ssh <site>-host vgs
```

### Restore a snapshot

```bash
ansible-playbook playbooks/site/backup/snapshot_restore.yml -l <site>-host
```

This stops the guest, puts the saved disk back, restores the libvirt definition
(`virt-clone` gives the rebuilt guest a fresh UUID and MAC, so the saved one
has to replace it), unpacks the configuration archives, clears the stale
`known_hosts` entries on the host, restarts the guest and bounces the `nfs` and
`site-manager` containers.

On LVM sites the rollback is a snapshot merge, which consumes the snapshot: it
can only be restored once. Take a fresh snapshot before retrying.

Revert `kvm.guest_distrib` in the site group vars before restoring, otherwise
the next `setup_frontend.yml` run applies the tasks of the new distrib to the
restored guest.

### Delete a snapshot

Once the rebuilt frontend has been accepted, drop the rollback point to free
its copy-on-write volume:

```bash
ansible-playbook playbooks/site/backup/snapshot_delete.yml -l <site>-host
```

This removes the snapshot volume, the saved domain definition and the two
archives. Pass `-e snapshot_delete_archives=false` to keep the archives.

The playbook only removes a volume that LVM reports as a snapshot whose origin
is the frontend guest, so it cannot be talked into removing the live volume.
It is idempotent: with no snapshot present it reports and exits.

Do not do this until the site has run on the new frontend long enough to trust
it. Deleting the snapshot is irreversible and leaves nothing to restore.

These snapshots exist to protect the rebuild of a site frontend on a new
Debian release (`kvm.guest_distrib` of the site, then `setup_host.yml --tags
install_frontend` and `setup_frontend.yml`).

## Site Host SSH Keys (before a reinstall)

A reinstall of a site host OS gives it new SSH keys, and other equipment
trusts the old ones:

| Key | Trusted by | Without it |
|---|---|---|
| `/root/.ssh/id_rsa`, `id_rsa.pub` | the PoE switches of the site (key login of `poe_control.py`, the password is only a fallback), the frontend guest (`install_frontend` copies `id_rsa.pub` into its `authorized_keys`) | no PoE control: no node reboot, `playbooks/nodes/switch/*` fail |
| `/etc/ssh/ssh_host_*` | the `known_hosts` of the maintainers and of the main host | host key warnings on every ssh to the site host |

Save them before the reinstall, on the site host, then copy the archive off
the host (it holds private keys: keep it on an encrypted disk):

```bash
tar czf /root/site-ssh-keys.tar.gz -C / root/.ssh/id_rsa root/.ssh/id_rsa.pub etc/ssh/ssh_host_*
scp <site>-host:/root/site-ssh-keys.tar.gz .
```

Restore them after the reinstall, before `setup_host` (so `install_frontend`
copies the old public key into the frontend):

```bash
scp site-ssh-keys.tar.gz <site>-host:/root/
ssh <site>-host 'tar xzf /root/site-ssh-keys.tar.gz -C / && chmod 600 /root/.ssh/id_rsa /etc/ssh/ssh_host_*_key && systemctl restart ssh'
```

Check that a switch accepts the key without a password (the switch
addresses are the `midspan_ip` of the site nodes):

```bash
ssh <site>-host 'ssh -o IdentityAgent=none -o BatchMode=yes <switch ip> exit && echo key accepted'
```
