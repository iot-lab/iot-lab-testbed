# Troubleshooting: Logs

Where each component logs, and how to follow an experiment.

Part of the [troubleshooting guide](../TROUBLESHOOTING.md), which has the
address plan of a site used in the examples.

| Component | Where | Command |
|-----------|-------|---------|
| site manager | site host, container `site-manager` | `journalctl -t site-manager -f` |
| gateway code server | gateway (root filesystem image) | `ssh root@<gateway>` then `journalctl -u gateway-server -f` |
| testbed manager | main server, container `testbed-manager` | `journalctl -t testbed-manager -f` |
| OAR | main server, container `oar-server` | `docker exec oar-server tail -f /var/log/oar.log` |
| DHCP, NFS and experiment scripts | site host | `journalctl -t dhcpd -t nfsd -f` |
| TFTP | site host | requests not logged: `tcpdump -ni brnodes udp port 69` |
| user images | site host | `journalctl -t iotlab-user-image -f` (pull, unpack, Docker cache), the site manager (`User image`) and nfsd (`user image`) lines, see [User images](USER_IMAGES.md) |

Setup and teardown of the open Linux nodes (`start.py`, `stop.py`,
`idle.py`) log to `/var/log/start-stop-experiment.log` in the nfs
container, a pipe to the container output: `docker exec nfs tail` on it
hangs. Read it from the host journal: `journalctl -t nfsd | grep
start_stop`.

The containers log to the host syslog with these tags (`docker logs` may
show nothing). The site manager lines carry their context: grep a request
(`req=<id>`, also the `X-Request-ID` response header), an experiment
(`exp=<id>`) or a node (`node=<short name>`):

```bash
journalctl -t site-manager --since "-2h" | grep "exp=4242"
```

Expected for a start or a stop: one `... done in Ns` line per phase, then
`Start experiment <id> done in Ns: N ok, 0 failed`. A warning on that line
means the total got close to the 480s of the OAR prologue and epilogue.

On a gateway:

```bash
systemctl status iotlab-boot-setup gateway-server
curl -s localhost:8080/status            # {"ret": 0}
```
