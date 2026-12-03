#!/usr/bin/env bash
# One-time: create role litellm_gateway and schema litellm in manufacturing_agents (idempotent, never drops anything).
# Prompts for the PostgreSQL superuser password (not stored, not echoed); the gateway password comes from .env.
#
#   ./setup-db.sh                 # PGUSER=postgres, 127.0.0.1:5432 by default
set -euo pipefail
cd "$(dirname "$0")"
. scripts/load-env.sh
: "${LITELLM_DB_PASSWORD:?LITELLM_DB_PASSWORD missing in .env - run scripts/generate_secrets.py --write .env}"
for d in "/c/Program Files/PostgreSQL/18/bin" "/c/Program Files/PostgreSQL/17/bin" "/c/Program Files/PostgreSQL/16/bin"; do
  [ -x "$d/psql.exe" ] && PATH="$d:$PATH" && break
done
command -v psql >/dev/null || { echo "psql not found - add PostgreSQL's bin folder to PATH" >&2; exit 1; }
export PGHOST=${PGHOST:-127.0.0.1} PGPORT=${PGPORT:-${DB_PORT:-5432}} PGUSER=${PGUSER:-postgres}
if [ -z "${PGPASSWORD:-}" ]; then read -rsp "Password of PostgreSQL superuser '$PGUSER': " PGPASSWORD; echo; export PGPASSWORD; fi
export LITELLM_DB_PASSWORD LITELLM_APP_DB=${LITELLM_APP_DB:-manufacturing_agents}
sh scripts/init-litellm-db.sh -q
echo "done: role litellm_gateway + schema litellm in $LITELLM_APP_DB. Next: ./run-local.sh"
