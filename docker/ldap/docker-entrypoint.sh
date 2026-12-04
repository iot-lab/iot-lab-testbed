#!/bin/bash

set -e

init_db () {
  if [ ! "$(ls -A /var/lib/ldap)" ]; then
    echo "Creating DB Files"
    slapd -V
    killall slapd
  fi
  echo "Config File Created. Converting to OLC Format"
  slaptest -f /etc/ldap/slapd.conf -F /etc/ldap/slapd.d
  if [ ! -f "/var/lib/ldap/.initdb" ]; then
    for f in /docker-entrypoint-initdb.d/*; do
      case "$f" in
        *.ldif)
          echo "$0: running $f"; slapadd -d 1 -l "$f" -f /etc/ldap/slapd.conf 
        ;;
        *)
          echo "$0: ignoring $f"
        ;;
      esac
      echo
    done
    touch /var/lib/ldap/.initdb
  fi
}

run_slapd () {
  init_db
  ulimit -n 4096
  exec /usr/sbin/slapd -d $LDAP_LOG_LEVEL -f /etc/ldap/slapd.conf
}

case "$@" in
  run_slapd)
    run_slapd
  ;;
  init_db)
    init_db
  ;;
  *)
    echo "Usage: $0 {run_slapd, init_db}"
    exit 1
  ;;
esac
