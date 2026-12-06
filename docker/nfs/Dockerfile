FROM debian:trixie

LABEL maintainer="admin@iot-lab.info"

ENV TERM xterm
ENV DEBIAN_FRONTEND noninteractive

# libnss-ldapd and nslcd: LDAP users and groups (users of the experiments),
# libnss-ldap is no longer in Debian. python3-ldap: start_stop_experiment.
# nbd-server: Docker disks of the open Linux nodes (Jetson). e2fsprogs and
# mount (mkfs.ext4, losetup): disk of the experiments of start_stop_experiment
RUN apt-get update && apt-get install -y --no-install-recommends \
  e2fsprogs \
  libnss-ldapd \
  mount \
  nbd-server \
  nfs-kernel-server \
  nslcd \
  openssh-server \
  python3 \
  python3-ldap \
  supervisor \
  && apt-get clean \
  && rm -rf /var/lib/apt/lists/*

RUN sed -i 's/\(^passwd.*\)/\1 ldap/g' /etc/nsswitch.conf \
  && sed -i 's/\(^group.*\)/\1 ldap/g' /etc/nsswitch.conf \
  && sed -i 's/\(^shadow.*\)/\1 ldap/g' /etc/nsswitch.conf

# create site-manager user
ARG SM_USER=senslabeh
RUN addgroup --gid 1000 ${SM_USER} \
  && adduser --uid 1000 --gecos '' --disabled-password --ingroup ${SM_USER} ${SM_USER}

# start_stop_experiment script logging with syslog driver and supervisor
RUN ln -sf /proc/1/fd/1 /var/log/start-stop-experiment.log

RUN mkdir -p /run/sshd
RUN sed -i 's/#Port 22/Port 2222/' /etc/ssh/sshd_config
RUN sed -i 's/UsePAM yes/#UsePAM yes/' /etc/ssh/sshd_config
# ssh-rsa (SHA-1) signatures of the Java site manager (JSch), refused by
# default since OpenSSH 8.8
RUN printf '%s\n' "PubkeyAcceptedAlgorithms +ssh-rsa" > /etc/ssh/sshd_config.d/iotlab.conf

COPY supervisor-rpc.nfsd /usr/local/bin/
RUN chmod +x /usr/local/bin/supervisor-rpc.nfsd

COPY supervisord/cleanup-disks.conf /etc/supervisor/conf.d/
COPY supervisord/nbd-server.conf /etc/supervisor/conf.d/
COPY supervisord/nfs-server.conf /etc/supervisor/conf.d/
COPY supervisord/nslcd.conf /etc/supervisor/conf.d/
COPY supervisord/sshd.conf /etc/supervisor/conf.d/
COPY supervisord/supervisord.conf /etc/supervisor/conf.d/

CMD ["/usr/bin/supervisord", "-c", "/etc/supervisor/supervisord.conf"]
