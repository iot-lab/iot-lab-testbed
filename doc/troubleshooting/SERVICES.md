# Troubleshooting: Services

Expected containers on the site host and the main server, OAR node states.

Part of the [troubleshooting guide](../TROUBLESHOOTING.md), which has the
address plan of a site used in the examples.

On the site host:

```bash
docker ps --format 'table {{.Names}}\t{{.Status}}'
```

Expected, all `Up`: `site-manager`, `dhcp`, `tftp`, `tftp-open-linux`,
`nfs`, `cron`, `websocket`. A container `Restarting`, or `Up` for a few
seconds only, is crashing: its log ([Logs](LOGS.md)), e.g. `journalctl -t nfsd -n 50`.

```bash
systemctl status openvpn@client
virsh list                                  # KVM guests: the SSH frontend
```

NFS exports of the nfs container: see [NFS exports](NFS.md).

On the main server:

```bash
docker ps --format 'table {{.Names}}\t{{.Status}}'
docker exec oar-frontend bash -c "oarnodes -s" | head        # node states
docker exec oar-frontend bash -c "oarstat"                    # jobs
```

Expected: `dns`, `ldap`, `www`, `testbed-manager`, `testbed-manager-old`
(legacy Java), `oar-postgres`, `oar-frontend`, `oar-server`, `oar-api` `Up`
(`certbot` only runs when certificates are renewed); nodes `Alive`.

A node `Suspected` though reachable from its site: OAR events of the node,
then `fping` from the OAR server (main to site path):

```bash
docker exec oar-postgres psql -U oar -d oar -c "SELECT to_timestamp(e.date), e.type, e.job_id FROM event_logs e JOIN event_log_hostnames h ON h.event_id = e.event_id WHERE h.hostname LIKE '<node>%' ORDER BY e.date DESC LIMIT 10;"
docker exec oar-server fping -r 0 <node fqdn>
```

`FINAUD_ERROR` without `FINAUD_RECOVER`: the OAR server can't ping the node
(VPN route, firewall). Set it back: `docker exec oar-server bash -c
"oarnodesetting -s Alive -h <node fqdn>"`.
