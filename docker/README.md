# Docker images of the IoT-LAB services

Sources of the `fitiotlab/iot-lab-*` images run by iot-lab-testbed on the
main and site hosts (`roles/*/configure_docker`, `docker-compose.yml`
templates). One directory per image, `fitiotlab/iot-lab-<directory>`, with
its `Dockerfile` and the files its build copies. The runtime configuration
of the services (dhcpd.conf, exports, slapd.conf...) is not part of the
images: the roles generate it and mount it in the containers.

| Directory | Image | Service |
|---|---|---|
| `apache2` | `fitiotlab/iot-lab-apache2` | web server of the main host |
| `cron` | `fitiotlab/iot-lab-cron` | users home directories cleanup and sync |
| `dhcp` | `fitiotlab/iot-lab-dhcp` | DHCP server of the nodes (site host) |
| `ldap` | `fitiotlab/iot-lab-ldap` | LDAP server of the users |
| `leshan` | `fitiotlab/iot-lab-leshan` | LwM2M server (Eclipse Leshan) |
| `nfs` | `fitiotlab/iot-lab-nfs` | NFS server of the nodes, experiment scripts (site host) |
| `oar-api` | `fitiotlab/iot-lab-oar-api` | OAR REST API |
| `oar-frontend` | `fitiotlab/iot-lab-oar-frontend` | OAR frontend |
| `oar-server` | `fitiotlab/iot-lab-oar-server` | OAR server |
| `site-command` | `fitiotlab/iot-lab-site-command` | site commands of the site manager: node power, user images (local testbed) |
| `tftp` | `fitiotlab/iot-lab-tftp` | TFTP server of the nodes (site host) |

The other `fitiotlab` images used by iot-lab-testbed are built in their own
repositories: iot-lab-mosquitto, iot-lab-site-manager,
iot-lab-testbed-manager, iot-lab-websocket.

The Dockerfiles come from iot-lab-dev (`install_lib/template/docker`,
commit 36d1edb9).

## Build

    $ make -C docker dhcp                 # fitiotlab/iot-lab-dhcp:latest
    $ make -C docker dhcp TAG=<tag>
    $ make -C docker all TAG=<tag>        # every image
    $ make -C docker list                 # the images

Push an image (`docker login` first), then select its tag in the inventory
(`docker_<service>_version`, defaults in `roles/*/configure_docker`):

    $ make -C docker push-dhcp TAG=<tag>

The CI (`.github/workflows/docker.yml`) builds every image when the
`docker` directory changes. When a git tag is pushed, it also publishes
the `site-command` image with this tag (secrets `DOCKERHUB_USERNAME` and
`DOCKERHUB_TOKEN` of the repository); then select it for the local
testbed (`local_site_command_version`,
`env/local/group_vars/all/local_vars.yml`).
