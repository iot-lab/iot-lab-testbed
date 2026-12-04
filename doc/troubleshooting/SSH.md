# Troubleshooting: SSH from the site manager

The SSH connections of the site manager: test, errors, repair.

Part of the [troubleshooting guide](../TROUBLESHOOTING.md), which has the
address plan of a site used in the examples.

The site manager runs commands over SSH, as root, with its key
(`/home/senslabeh/.ssh/id_rsa` in the container, from
`/iotlab/conf/site-manager/ssh/` on the site host, `ssh_sm_private_key` of
the inventory, in a vault):

| Target | Address | Daemon | Used for | Key authorized by |
|--------|---------|--------|----------|-------------------|
| SSH frontend (srvssh) | `192.168.1.4:2222` | `sshd-sm` on the frontend | firewall rules and scripts of the experiments | `/root/.ssh/authorized_keys` of the frontend (`setup_frontend.yml`, `configure_site_manager`) |
| nfs container | `192.168.1.196:2222` | sshd of the container | Linux distribution (`start.py`, `stop.py`) | `/iotlab/conf/nfs/ssh/authorized_keys` (`setup_host.yml`, `configure_nfs`) |
| site host | `192.168.1.223:2222` | sshd of the host | power of the nodes without gateway, pull of the user images | `/root/.ssh/authorized_keys` of the host, forced command `iotlab-site-command` (`install_site_command`): `iotlab-node-power`, `iotlab-user-image` |

Symptoms in the site manager log (`journalctl -t site-manager`): `SSH
connection to root@<address>:2222 failed: <cause>`, `SSH command failed on
<address> (exit N)`, or a `firewall setup`, `Linux distribution setup` or
power phase `failed`: the experiment starts with the nodes reported failed.

Test the connection from the container, exactly as the site manager does
(on the site host):

```bash
docker exec site-manager python -c "
import paramiko, sys
c = paramiko.SSHClient(); c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(sys.argv[1], port=2222, username='root', key_filename='/home/senslabeh/.ssh/id_rsa', timeout=10)
_, out, err = c.exec_command(sys.argv[2])
print(out.read().decode(), err.read().decode())" 192.168.1.4 hostname
```

Expected: the host name of the frontend (`192.168.1.196 hostname`: the
nfs container). The site host only accepts the commands of its forced
command `iotlab-site-command`: test it with `192.168.1.223 check`, which
answers `expected: <on|off|cycle> <node> or user-image pull <user> <exp_id>
<flavour> <reference>` once authenticated, without running anything (a real
command, `cycle <node>`, power cycles the node).

By error:

| Error | Cause | Check and repair |
|-------|-------|------------------|
| `timed out`, `No route to host` | target down or unreachable | frontend: `virsh list` (guest running); nfs: `docker ps`; site host: firewall rule `INPUT -s 192.168.1.193 --dport 2222` (`iptables -S INPUT \| grep 2222`); from the container: `docker exec site-manager python -c "import socket; socket.create_connection(('192.168.1.4', 2222), 5)"` |
| `Connection refused` | no sshd on port 2222 | frontend: `systemctl status sshd-sm` then `systemctl restart sshd-sm` (redeploy: `setup_frontend.yml --tags install_openssh`); nfs: `docker exec nfs ss -ltn \| grep 2222`, restart the container |
| `Authentication failed` | key not authorized on the target | compare `ssh-keygen -lf /iotlab/conf/site-manager/ssh/id_rsa.pub` with `ssh-keygen -lf <authorized_keys of the target>`; redeploy the key (table above), or append the public key to that file by hand; frontend log: `journalctl -u sshd-sm` |
| `Permission denied` reading the key, `No such file` | key file in the container | `docker exec site-manager ls -l /home/senslabeh/.ssh/`: `id_rsa` owned by uid 1000, mode 600; redeploy: `setup_host.yml --tags configure_site_manager`, then recreate the container |
| exit 2 on the site host | command refused | not a command of `iotlab-site-command` (its usage on stderr); a power command refused: `journalctl -t iotlab-node-power -n 5` (`invalid action`, `not a PoE powered node`), node missing from `/etc/iotlab/node-power.json`, redeploy `install_poe_control`; the forced command still `iotlab-node-power`: redeploy `install_site_command` |
| exit 1 or 3 of `user-image pull` | user image refused, too large | see [User images](USER_IMAGES.md) |

Frontend unreachable over SSH, from the site host:

```bash
virsh list --all                     # srvssh running
virsh console srvssh                 # login prompt (Ctrl+] to leave)
virsh reboot srvssh
```

`virsh console` needs a serial console in the guest: if it shows nothing,
use the graphical console (`virsh domdisplay srvssh`).

Host keys of the targets are not checked (paramiko `AutoAddPolicy`): a
reinstalled frontend or a new nfs container is never the cause.

Redeploy everything the SSH connections need, for one site:

```bash
ansible-playbook playbooks/site/setup_frontend.yml -l site1-srvssh --tags install_openssh,configure_site_manager
ansible-playbook playbooks/site/setup_host.yml -l site1-host --tags configure_nfs,install_poe_control,configure_site_manager
```

then on the site host `cd /iotlab && docker compose -f docker-compose.yml
up -d --force-recreate site-manager`.
