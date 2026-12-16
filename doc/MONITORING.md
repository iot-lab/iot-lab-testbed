# Monitoring of the hosts

The main host and each site host run their own Prometheus. A monitoring
server, one per platform and deployed outside this repository, federates
them.

```
site host:  node_exporter (systemd, :9100), cadvisor, Prometheus (:9091),
            nginx (:9090, https, basic auth) <- DNAT tcp/9090 from sup.external_ip
frontend:   node_exporter (:9100), scraped by the Prometheus of its site host
main host:  node_exporter, cadvisor, Prometheus, nginx, as a site host
monitoring server (sup.external_ip): Prometheus /federate on <host>:9090
```

## Enable it

Off by default (`monitoring_enabled: false` in
`env/common/group_vars/all/global_vars`). For a platform:

```yaml
monitoring_enabled: true
sup:
  external_ip: <public IPv4 of the monitoring server of this platform>
monitoring_federation_password: <in the vault>
```

Then, on each host (`main` or `site`):

```
ansible-playbook playbooks/site/setup_host.yml -l <site>_host \
    --tags install_node_exporter,configure_host_monitoring,configure_iptables,configure_docker,restart_docker
ansible-playbook playbooks/site/setup_frontend.yml -l <site>_guests \
    --tags install_node_exporter,configure_iptables
```

## What the roles do

- `common/install_node_exporter`: the release binary (version and sha256 in
  its defaults), a systemd unit, the textfile collector directory.
- `common/configure_host_monitoring`: `prometheus.yml` (jobs `prometheus`,
  `kvm` for the host, `cadvisor`, `guest` for the frontend), the nginx
  configuration, a self-signed certificate made once, the htpasswd of the
  federation user `admin` hashed from `monitoring_federation_password`, and
  the data directory of Prometheus (`<data_root_path>/prometheus`).
- `configure_docker` (main and site): the `prometheus`, `cadvisor` and
  `nginx` containers on the addresses `services.srvprometheus`,
  `services.srvcadvisor` and `services.srvnginx`. Image versions:
  `prometheus_version`, `cadvisor_version`, `nginx_version` (main) and
  `docker_prometheus_version`, `docker_cadvisor_version`,
  `docker_nginx_version` (site).
- `configure_iptables` (main, site, frontend): DNAT of tcp/9090 from
  `sup.external_ip` to nginx, tcp/9100 to the host and the frontend from
  the Prometheus container.

## Labels

Every series carries `name`, `site` (`site_name`) and `platform`. The host
is `kvm.<host>` (`<host>`: `www_server` on a main host, `<site_name>.<domain>` on a site host), the frontend `srvssh.<site_name>.<domain>`:
the names the alerts of the monitoring server look for.

## Check

```
curl -sku admin:<password> https://<site>.<domain>:9090/api/v1/targets | python3 -m json.tool | grep health
```

from the monitoring server (the only allowed source).
