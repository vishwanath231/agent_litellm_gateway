#!/bin/sh
# Creates role litellm_gateway and schema litellm inside the backend database (idempotent, never drops anything).
#
#   PGHOST=127.0.0.1 PGPORT=5432 PGUSER=postgres PGPASSWORD=<superuser password> \
#   LITELLM_DB_PASSWORD=<from .env> [LITELLM_APP_DB=manufacturing_agents] sh scripts/init-litellm-db.sh
set -eu
: "${LITELLM_DB_PASSWORD:?set LITELLM_DB_PASSWORD (the litellm_gateway role password, from .env)}"
APP_DB=${LITELLM_APP_DB:-manufacturing_agents}
HERE=$(cd "$(dirname "$0")" && pwd)
exec psql -v ON_ERROR_STOP=1 -d "$APP_DB" -v gw_pw="$LITELLM_DB_PASSWORD" -v app_db="$APP_DB" "$@" -f "$HERE/init-litellm-db.sql"
