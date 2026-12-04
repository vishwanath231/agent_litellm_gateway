#!/usr/bin/env bash
# Run the LiteLLM gateway WITHOUT Docker: a Python process from .venv, listening on 127.0.0.1:4000 only.
# Storage: the backend's own database (manufacturing_agents on the local PostgreSQL), schema `litellm` only, as role
# litellm_gateway (no rights on the business schemas). No Redis.
#
#   ./run-local.sh            # foreground; Ctrl+C stops it (ready after ~4 minutes on Windows: GET /health/readiness)
#   ./run-local.sh --migrate  # also apply LiteLLM's schema migrations (automatic on the first start)
#
# One-time setup (README.md, "Run without Docker"): .venv with litellm[proxy]==1.112.1 + prisma 0.11.0, prisma generate,
# .env with secrets, and scripts/init-litellm-db.sh run once as the PostgreSQL superuser.
#
# No Redis: a single process (1 worker) keeps rate-limit counters in memory, so the per-key and team limits are
# exact; they reset when the gateway restarts. Run only ONE gateway process.
set -euo pipefail
cd "$(dirname "$0")"
[ -x .venv/Scripts/litellm.exe ] || [ -x .venv/bin/litellm ] || { echo "litellm: .venv missing - see README.md" >&2; exit 1; }
. scripts/load-env.sh
. scripts/resolve-env.sh

# The backend's database on the local PostgreSQL, schema litellm (scripts/init-litellm-db.sh created both role and schema).
db_host=${LITELLM_LOCAL_DB_HOST:-127.0.0.1}
app_db=${LITELLM_APP_DB:-manufacturing_agents}
export DATABASE_URL="postgresql://litellm_gateway:${LITELLM_DB_PASSWORD}@${db_host}:${DB_PORT:-5432}/${app_db}?schema=litellm"
export LITELLM_DATABASE_URL=$DATABASE_URL
unset LITELLM_REDIS_HOST LITELLM_REDIS_PORT LITELLM_REDIS_PASSWORD LITELLM_DB_PASSWORD

export LITELLM_TELEMETRY=False LITELLM_LOCAL_MODEL_COST_MAP=True JSON_LOGS=True
# LiteLLM admin UI (http://127.0.0.1:4000/ui) only when LITELLM_ADMIN_UI=true, only on the loopback interface, and only
# with its own login (UI_USERNAME / UI_PASSWORD): without UI_PASSWORD, LiteLLM would accept the master key as the UI login.
case "${LITELLM_ADMIN_UI:-false}" in
  true|True|TRUE|1)
    case "${LITELLM_HOST:-127.0.0.1}" in 127.0.0.1|localhost|::1) ;;
      *) echo "litellm: LITELLM_ADMIN_UI=true needs LITELLM_HOST=127.0.0.1 (the admin UI must not be reachable from the network)" >&2; exit 1 ;;
    esac
    [ -n "${UI_PASSWORD:-}" ] || { echo "litellm: LITELLM_ADMIN_UI=true needs UI_PASSWORD (run scripts/generate_secrets.py --write .env)" >&2; exit 1; }
    export DISABLE_ADMIN_UI=False UI_USERNAME="${UI_USERNAME:-admin}" UI_PASSWORD ;;
  *) export DISABLE_ADMIN_UI=True; unset UI_PASSWORD ;;
esac
export LITELLM_LOG=${LITELLM_LOG_LEVEL:-INFO} PRISMA_HIDE_UPDATE_MESSAGE=1
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8   # Windows console: LiteLLM prints non-ASCII at start-up
export PATH="$PWD/.venv/Scripts:$PWD/.venv/bin:$PATH"     # prisma CLI for LiteLLM's start-up migrations

# Prisma migrations: LiteLLM's `migrate deploy` takes ~3 minutes on Windows even when nothing is pending, so it runs only
# on the first start (schema litellm still empty) or when asked (`./run-local.sh --migrate`, e.g. after a LiteLLM upgrade).
# Otherwise DISABLE_SCHEMA_UPDATE=True: LiteLLM only compares (read-only) and warns if the schema is out of date.
migrate=no
[ "${1:-}" = "--migrate" ] && migrate=yes
if [ "$migrate" = no ]; then
  has_tables=$(python - <<'PY' 2>/dev/null || echo error
import os, psycopg
with psycopg.connect(os.environ["DATABASE_URL"].split("?")[0], connect_timeout=5) as c:
    print("yes" if c.execute("select to_regclass('litellm.\"LiteLLM_VerificationToken\"')").fetchone()[0] else "no")
PY
)
  case "$has_tables" in
    yes) ;;
    no) migrate=yes ;;
    *) echo "litellm: cannot reach ${db_host}:${DB_PORT:-5432}/${app_db} as litellm_gateway - is PostgreSQL running and scripts/init-litellm-db.sh applied?" >&2; exit 1 ;;
  esac
fi
if [ "$migrate" = yes ]; then unset DISABLE_SCHEMA_UPDATE; echo "litellm: applying LiteLLM schema migrations (first start/--migrate; several minutes)" >&2
else export DISABLE_SCHEMA_UPDATE=True; fi

echo "litellm: upstream=${LLM_UPSTREAM:-anthropic} base=${LLM_UPSTREAM_API_BASE} db=${db_host}:${DB_PORT:-5432}/${app_db} schema=litellm listen=${LITELLM_HOST:-127.0.0.1}:${LITELLM_PORT:-4000}" >&2
exec litellm --config config.yaml --host "${LITELLM_HOST:-127.0.0.1}" --port "${LITELLM_PORT:-4000}" --num_workers 1
