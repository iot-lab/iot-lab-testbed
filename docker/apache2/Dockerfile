FROM debian/eol:buster

LABEL maintainer="admin@iot-lab.info"

RUN apt-get update -y \
  && DEBIAN_FRONTEND=noninteractive apt-get install -y \
  apache2 \
  && rm -rf /var/lib/apt/lists/*

RUN echo "ServerName localhost" > /etc/apache2/conf-available/fqdn.conf

RUN a2enmod headers \
  ssl \
  ldap \
  authnz_ldap \
  proxy \
  proxy_http \
  proxy_wstunnel \
  rewrite \
  && a2ensite default-ssl \
  && a2enconf fqdn

RUN ln -sf /dev/stdout /var/log/apache2/access.log \
  && ln -sf /dev/stderr /var/log/apache2/error.log

WORKDIR /var/www/html

COPY apache2-foreground /usr/local/bin/

EXPOSE 80
EXPOSE 443

ENTRYPOINT ["bash", "/usr/local/bin/apache2-foreground"]
