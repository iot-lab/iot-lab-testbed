# Streaming of the measures

Users choose in their experiment profile to stream the measures of their
nodes (consumption, radio, GPIO events) to a time series database of the
testbed (destination `iotlab`), to their own endpoints (destinations of
the user), or both, in addition to (or instead of) the experiment files.

```
gateway: control_node_serial -> Fluent Bit --(experiment token, TLS)--> www (Apache)
main server: www /streaming -> streaming-proxy -> VictoriaMetrics cluster
users: https://<www_server>/streaming/select/... (IoT-LAB login)
```

- the streaming proxy (iot-lab-streaming-proxy) checks the experiment token of
  each write with the testbed manager and stores the measures in the tenant
  of the experiment owner (VictoriaMetrics account ID: the user uidNumber)
- users read their tenant only, with their IoT-LAB login:
  `/streaming/select/prometheus/api/v1/...` (Prometheus API, Grafana data
  source) and `/streaming/select/vmui/` (VictoriaMetrics UI)
- retention: `streaming_retention` (30 days), the same for all users, active
  or not. A deactivated user keeps its data until then; the data of a deleted
  user is deleted at once (testbed manager), an administrator can delete the
  data of a user. Streaming is best effort: the experiment files are the
  complete record, they have no retention and are the responsibility of the
  users.
- GPIO events of line 1 of the IoT-LAB control node stop the consumption
  measures, see [ADD_NODES.md](ADD_NODES.md)
- update of the monitoring profile of a running node: consumption, radio and
  GPIO events apply at once, the outputs (files, streaming) stay those of the
  start of the experiment
- destinations of the users: HTTPS endpoints of InfluxDB line protocol
  (their InfluxDB, VictoriaMetrics, Telegraf...), set with the testbed
  manager API (`/api/user/streaming/destinations`, `iotlab-profile
  destinations`), named in the profile (`streaming.destinations`, `iotlab`
  by default, at most 2 others). The proxy forwards the writes there, best
  effort, after its egress checks: public addresses only, never
  `streaming_egress_denied_networks`. Statistics:
  `/streaming/experiments/<id>/destinations`, test:
  `POST /streaming/destinations/<name>/test` (IoT-LAB login).
- at most `streaming_max_nodes` (50) streaming nodes per experiment, a
  stream period of at least 1 ms with `iotlab` (testbed manager).

## Main server

In the main server variables:

```yaml
streaming_enabled: true
# random token shared by the proxy and the testbed manager (admin API of
# the proxy, proxy authentication on the testbed manager)
streaming_admin_token: <token>
# networks of the gateways, the only clients of /streaming/insert: the
# gateways networks, or the public addresses of the site hosts when the
# gateways reach the main host through the NAT of their site host
# (env/example/group_vars/main_host.yml)
streaming_gateway_networks:
  - 172.16.0.0/12
# public networks of the testbed hosts: never a destination of a user
streaming_egress_denied_networks:
  - 192.0.2.0/24
# key of the secrets of the destinations of the users (in a vault), see
# roles/main/configure_streaming/defaults/main.yml
streaming_secret_key: <Fernet key>
```

The users' destinations need outbound HTTPS from the main server (the
proxy container), allowed by `configure_iptables` (OUTPUT ACCEPT).

```bash
ansible-playbook playbooks/main/setup_host.yml --tags configure_streaming,configure_www,configure_testbed_manager,configure_docker,restart_docker
```

`roles/main/configure_streaming` runs vmstorage, vminsert, vmselect and the
streaming proxy (docker compose project `streaming`, `<conf_root_path>/streaming`);
only the proxy is on the iotlab network. Apache publishes `/streaming`:
`/streaming/insert` to the gateway networks only, `/streaming/admin` to
nobody (the testbed manager calls the proxy directly).

## Sites

The gateways of all the sites of a main host stream when `streaming_enabled`
is true on it: `roles/site/host/setup_nodes` writes
`https://<www_server>/streaming` to `conf/streaming_url` of the gateways, both
values read from `main_server`. The address of the site must be in
`streaming_gateway_networks`. To keep a site off, in its group vars:

```yaml
setup_nodes_streaming_url: ""
```

```bash
ansible-playbook playbooks/nodes/add_nodes.yml -e target_site=<site>
```

GPIO lines with events: `gpios` in `nodes-properties.yml`, see
[ADD_NODES.md](ADD_NODES.md).
