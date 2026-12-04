FROM debian/eol:buster

LABEL maintainer="admin@iot-lab.info"

ENV LDAP_LOG_LEVEL=256

RUN apt-get update -y \
    && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y \
        ldap-utils \
        rsync \
        slapd \
    && \
    rm -rf /var/lib/apt/lists/*

# Remove existing SLAPD configuration
RUN rm -rf /etc/ldap/slapd.d

RUN mkdir /docker-entrypoint-initdb.d

COPY docker-entrypoint.sh /usr/local/bin/
RUN chmod +x /usr/local/bin/docker-entrypoint.sh
ENTRYPOINT ["docker-entrypoint.sh"]

CMD ["run_slapd"]
