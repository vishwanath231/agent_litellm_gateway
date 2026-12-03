#!/bin/sh
# Creates the litellm_gateway role + database on the existing PostgreSQL server (idempotent, never drops anything).
#
#   PGHOST=127.0.0.1 PGPORT=5432 PGUSER=<server admin> PGPASSWORD=<admin password> \
#   LITELLM_DB_PASSWORD=<from .env> sh scripts/init-litellm-db.sh
#
# Or, without a local psql, through a throw-away client container (nothing is stored in it):
#   docker run --rm -e PGPASSWORD -e LITELLM_DB_PASSWORD -v "$PWD/scripts:/s:ro" \
#     --add-host host.docker.internal:host-gateway postgres:18-alpine \
#     sh /s/init-litellm-db.sh -h host.docker.internal -U <admin>
set -eu
: "${LITELLM_DB_PASSWORD:?set LITELLM_DB_PASSWORD (the litellm_gateway role password, also used in LITELLM_DATABASE_URL)}"
HERE=$(cd "$(dirname "$0")" && pwd)
exec psql -v ON_ERROR_STOP=1 -d postgres -v gw_pw="$LITELLM_DB_PASSWORD" "$@" -f "$HERE/init-litellm-db.sql"
