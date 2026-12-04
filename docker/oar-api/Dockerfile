FROM debian/eol:buster

LABEL maintainer="admin@iot-lab.info"

RUN apt-get update -y \
  && DEBIAN_FRONTEND=noninteractive apt-get install -y \
  patch git wget zsh gcc make tar python-docutils \
  perl perl-base libdbi-perl libjson-perl libyaml-perl libwww-perl libcgi-fast-perl libdbd-pg-perl \
  openssh-client openssh-server \   
  apache2 \
  apache2-suexec-custom \
  apache2-dev \
  libnss-ldap \
  && rm -rf /var/lib/apt/lists/*

# Change OAR debian tgz CGI-DIR to match Apache serve-cgi-bin.conf
ENV CGIDIR=/usr/lib/cgi-bin
# Patch OAR sources to fix oar user uid/gid and share volume
# permissions between all containers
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
RUN make api-build \
  && make api-install \
  && make api-setup

# Lift the recursion limits of Storable 3.x (Perl 5.28, buster) in the
# copy of the resource tree: OAR's tree grows deeper with each node listed
# in a job, and the default limits (512, 256 for hashes) made jobs of more
# than 165 named nodes crash the scheduler (the default queue then
# disabled) and refused them at submission above 401 (measured
# 2026-10-27, iot-lab-benchmarks). Storable 2.x (stretch) had no limit.
RUN perl -0pi -e 's/(\n  return\(dclone\(\$tree_ref\)\);)/\n  local \$Storable::recursion_limit = -1;\n  local \$Storable::recursion_limit_hash = -1;$1/' \
    /usr/local/lib/site_perl/OAR/Schedulers/ResourceTree.pm \
  && grep -q 'recursion_limit_hash = -1' /usr/local/lib/site_perl/OAR/Schedulers/ResourceTree.pm

# Keep an API process for 1000 requests instead of 50: each one restarting
# drops the requests queued on it ("Server disconnected" on the clients);
# 500 experiments deleted at once lost about 190 of them (measured
# 2026-10-27, iot-lab-benchmarks)
RUN sed -i 's/^if (\$fcgi_cycle_count > 50) {/if ($fcgi_cycle_count > 1000) {/' \
    /usr/local/lib/oar/oarapi.pl \
  && grep -q 'fcgi_cycle_count > 1000' /usr/local/lib/oar/oarapi.pl


RUN sed -i 's/\(^passwd.*\)/\1 ldap/g' /etc/nsswitch.conf \
  && sed -i 's/\(^group.*\)/\1 ldap/g' /etc/nsswitch.conf \
  && sed -i 's/\(^shadow.*\)/\1 ldap/g' /etc/nsswitch.conf

RUN a2enconf oar-restful-api \
  && a2enmod rewrite \
  && a2enmod suexec

RUN sed -i "s/\/var\/www/\/usr\/lib\/cgi-bin\/oarapi/g" /etc/apache2/suexec/www-data

RUN echo "ServerName localhost" | tee /etc/apache2/conf-available/fqdn.conf \
  && a2enconf fqdn

ENV APACHE_CONFDIR /etc/apache2
ENV APACHE_ENVVARS $APACHE_CONFDIR/envvars

# logs should go to stdout/stderr
RUN set -ex \
  && . "$APACHE_ENVVARS" \ 
  && ln -sfT /dev/stderr "$APACHE_LOG_DIR/error.log" \
  && ln -sfT /dev/stdout "$APACHE_LOG_DIR/access.log"

# fcgid module bug
# install deprecated mod_fastcgi for Apache 2.4
RUN cd /usr/src \      
  && git clone https://github.com/ByteInternet/libapache-mod-fastcgi.git
WORKDIR /usr/src/libapache-mod-fastcgi
RUN patch --input=debian/patches/byte-compile-against-apache24.diff \
  && apxs -ciao mod_fastcgi.so *.c

WORKDIR /
# remove sources
RUN rm -rf /usr/src/libapache-mod-fastcgi \
  && rm -rf /usr/src/oar-$OAR_VERSION

COPY apache2-foreground /usr/local/bin/

EXPOSE 80

ENTRYPOINT ["bash", "/usr/local/bin/apache2-foreground"]
