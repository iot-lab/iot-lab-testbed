# Troubleshooting: Host health

Disk space, time and name resolution of the site host and the main server.

Part of the [troubleshooting guide](../TROUBLESHOOTING.md), which has the
address plan of a site used in the examples.

## Disk space

On the site host:

```bash
df -h / /iotlab
du -sh /iotlab/data/* | sort -h | tail
docker system df
```

Expected: `/iotlab` well below 90% used. The root filesystem images, the
per-experiment root filesystems, the Docker disks of the open Linux nodes
(`/iotlab/data/nbd`) and the unpacked user images of the running
experiments (`/iotlab/data/user-images`) live there. A full disk shows up
as failing experiment starts or NFS errors on the nodes, not as a clear
message. `docker system df` lists the space taken by the Docker images,
the user images kept in the cache among them (at most 20, unused for at
most 7 days: `iotlab-user-image gc`); `docker image prune -a` frees the
unused ones (the cache pulls them again).

On the main server, the same `df -h / /iotlab` and `docker system df`.

## Time

On the site host, the main server and the frontend (ntpsec, servers from
the `ntp` variable):

```bash
timedatectl
ntpq -p
```

Expected: `System clock synchronized: yes`; in `ntpq -p` one server marked
`*` (selected), with an offset of a few ms. A drifting clock breaks the TLS
certificates checks, the VPN and the OAR timeouts. Repair: `systemctl
restart ntpsec`, or redeploy the `configure_ntp` role.

## Name resolution

The site manager resolves the node names with the DNS of the main server
(`dns` container, `192.168.0.2`, over the VPN). OAR and the site manager
use names: a missing record looks like an unreachable node.

```bash
docker exec site-manager getent hosts node-custom-8.site1.example.org   # site host
docker exec oar-server getent hosts node-custom-8.site1.example.org     # main server
```

Expected: the address of the node (`10.0.14.8`). Nothing printed: the
record is missing from the zone (check on the main server with `docker
exec dns dig +short <node fqdn>`, redeploy with `--tags install_bind`, see
[ADD_NODES](../ADD_NODES.md)) or the DNS is unreachable from the site (VPN,
see [Network](NETWORK.md)).
