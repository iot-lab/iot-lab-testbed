FROM debian/eol:buster

LABEL maintainer="admin@iot-lab.info"

RUN apt-get update -y \
  && DEBIAN_FRONTEND=noninteractive apt-get install -y \
  patch wget zsh gcc make tar python-docutils \
  perl perl-base libdbi-perl libdbd-pg-perl \
  perl perl-base libdbi-perl libjson-perl libyaml-perl libdbd-pg-perl \
  openssh-client openssh-server \
  libnss-ldap \
  && rm -rf /var/lib/apt/lists/*

# Patch OAR sources to fix oar user uid/gid and share volume permissions between all containers
ARG OAR_VERSION=2.5.8
ARG OAR_UID=109
ARG OAR_GID=114
RUN cd /usr/src \
  && wget -O - http://oar-ftp.imag.fr/oar/2.5/sources/stable/oar-${OAR_VERSION}.tar.gz | tar xzvf -
WORKDIR /usr/src/oar-$OAR_VERSION
RUN cp setup/common.sh.in setup/common_new.sh.in
RUN sed -i "s/addgroup/addgroup --gid $OAR_GID/g" setup/common_new.sh.in
RUN sed -i "s/adduser/adduser --uid $OAR_UID/g" setup/common_new.sh.in
# diff return 1 when differences were found
RUN diff -u setup/common.sh.in setup/common_new.sh.in > common.patch || true
RUN patch setup/common.sh.in < common.patch
# Install oar-user
RUN make user-build \
  && make user-install \
  && make user-setup
# Install oar-api
RUN make node-build \
  && make node-install \
  && make node-setup

# Lift the recursion limits of Storable 3.x (Perl 5.28, buster) in the
# copy of the resource tree: OAR's tree grows deeper with each node listed
# in a job, and the default limits (512, 256 for hashes) made jobs of more
# than 165 named nodes crash the scheduler (the default queue then
# disabled) and refused them at submission above 401 (measured
# 2026-10-27, iot-lab-benchmarks). Storable 2.x (stretch) had no limit.
RUN perl -0pi -e 's/(\n  return\(dclone\(\$tree_ref\)\);)/\n  local \$Storable::recursion_limit = -1;\n  local \$Storable::recursion_limit_hash = -1;$1/' \
    /usr/local/lib/site_perl/OAR/Schedulers/ResourceTree.pm \
  && grep -q 'recursion_limit_hash = -1' /usr/local/lib/site_perl/OAR/Schedulers/ResourceTree.pm

RUN sed -i 's/\(^passwd.*\)/\1 ldap/g' /etc/nsswitch.conf \
  && sed -i 's/\(^group.*\)/\1 ldap/g' /etc/nsswitch.conf \
  && sed -i 's/\(^shadow.*\)/\1 ldap/g' /etc/nsswitch.conf

RUN mkdir -p /var/run/sshd

ENV OARDIR="/etc/oar"

WORKDIR /
# remove sources
RUN rm -rf /usr/src/oar-$OAR_VERSION

# SSHD server port
EXPOSE 6667

COPY oar-node-foreground /usr/local/bin/
ENTRYPOINT ["bash", "/usr/local/bin/oar-node-foreground"]
