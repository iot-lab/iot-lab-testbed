FROM debian/eol:buster

RUN apt-get update && apt-get install -y --no-install-recommends \
  tftpd-hpa \
  && apt-get clean \
  && rm -rf /var/lib/apt/lists/*

RUN mkdir -p /var/tftpd

CMD /usr/sbin/in.tftpd --foreground --listen --user tftp --address 0.0.0.0:69 --secure /var/tftpd
