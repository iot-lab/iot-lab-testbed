FROM debian/eol:buster

RUN apt-get update && apt-get install -y --no-install-recommends \
  isc-dhcp-server \
  && apt-get clean \
  && rm -rf /var/lib/apt/lists/*

RUN touch /var/lib/dhcp/dhcpd.leases

CMD /usr/sbin/dhcpd -4 -f -d --no-pid -cf /etc/dhcp/dhcpd.conf
