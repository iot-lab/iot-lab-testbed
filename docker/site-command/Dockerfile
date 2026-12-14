# Site commands of the site manager (tools/site_command): an sshd on port
# 2222 whose only entry is the forced command of the site manager key, with
# what the commands need: the Docker CLI (user images, nfs container),
# python3 and pexpect (PoE switches), the net-snmp tools (PoE switches of
# type snmp, POWER-ETHERNET-MIB), nsenter and ss (NFS connections of a
# powered off node). Mounted at run time (roles/local/site_command): the
# commands in /usr/local/bin, their configuration in /etc/iotlab, the keys
# of root in /etc/site-command (entrypoint.sh).
#
# Debian 12: the OpenSSH client of Debian 13 has no DSA (ssh-dss) host key
# support, still needed by the TP-Link switches.

FROM docker:29.0.0-cli AS docker-cli

FROM debian:bookworm-slim

LABEL maintainer="admin@iot-lab.info"

ENV DEBIAN_FRONTEND noninteractive

# ca-certificates: registries of the user images (docker manifest inspect
# runs in the client)
RUN apt-get update && apt-get install -y --no-install-recommends \
  ca-certificates \
  iproute2 \
  openssh-client \
  openssh-server \
  python3 \
  python3-pexpect \
  snmp \
  && apt-get clean \
  && rm -rf /var/lib/apt/lists/* \
  && rm -f /etc/ssh/ssh_host_*

# /usr/bin: /usr/local/bin is for the mounted commands
COPY --from=docker-cli /usr/local/bin/docker /usr/bin/docker

RUN mkdir -p /run/sshd \
  && mkdir -m 0700 /root/.ssh

COPY sshd_config /etc/ssh/sshd_config
COPY ssh_config /etc/ssh/ssh_config.d/iotlab.conf
COPY entrypoint.sh /usr/local/sbin/entrypoint.sh

EXPOSE 2222

ENTRYPOINT ["/usr/local/sbin/entrypoint.sh"]
