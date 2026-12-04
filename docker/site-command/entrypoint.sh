#!/bin/sh
# Keys of root from /etc/site-command (mounted, any owner): authorized_keys
# (site manager key, forced command) and id_rsa (client key for the
# switches, optional). Host keys of the sshd, generated at the first start
# in the state volume (/var/lib/site-command). Then sshd in the foreground,
# logs on stderr, on SSHD_LISTEN_ADDRESS only when set (the servers network,
# not the nodes network).
set -eu

install -m 600 /etc/site-command/authorized_keys /root/.ssh/authorized_keys
if [ -f /etc/site-command/id_rsa ]; then
    install -m 600 /etc/site-command/id_rsa /root/.ssh/id_rsa
fi

keys=/var/lib/site-command/ssh
mkdir -p "$keys"
chmod 700 "$keys"
for type in ed25519 ecdsa rsa; do
    key="$keys/ssh_host_${type}_key"
    if [ ! -f "$key" ]; then
        ssh-keygen -q -t "$type" -N '' -C site-command -f "$key"
    fi
done

if [ -n "${SSHD_LISTEN_ADDRESS:-}" ]; then
    exec /usr/sbin/sshd -D -e -o ListenAddress="$SSHD_LISTEN_ADDRESS"
fi
exec /usr/sbin/sshd -D -e
