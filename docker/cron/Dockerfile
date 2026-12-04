FROM debian/eol:buster

LABEL maintainer="admin@iot-lab.info"

ENV DEBIAN_FRONTEND noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
  cron \
  libnss-ldap \
  python-ldap \
  openssh-client \
  && apt-get clean \
  && rm -rf /var/lib/apt/lists/*

RUN sed -i 's/\(^passwd.*\)/\1 ldap/g' /etc/nsswitch.conf \
  && sed -i 's/\(^group.*\)/\1 ldap/g' /etc/nsswitch.conf \
  && sed -i 's/\(^shadow.*\)/\1 ldap/g' /etc/nsswitch.conf

# Remove existing configuration
RUN rm -rf /etc/cron.*/*

CMD ["cron","-f", "-l", "2"]
