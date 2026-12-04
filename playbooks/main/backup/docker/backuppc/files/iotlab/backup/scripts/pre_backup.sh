#!/bin/sh

# Postgresql dump into /iotlab/data/oar-postgres/pgdata/oar-backup.db file
echo "Export Postgresql OAR db..."
docker exec -it oar-postgres pg_dump -Fc -U oar -f /var/lib/postgresql/data/oar-backup.db
echo "Export Postgresql OAR db...[DONE]"

# LDAP dump into /iotlab/backup/ldap/ldap.ldif file
echo "Export slapd config..."
docker exec -it ldap slapcat > /iotlab/backup/data/ldap.ldif
echo "Export slapd config...[DONE]"

