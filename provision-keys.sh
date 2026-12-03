#!/usr/bin/env bash
# Create/update the agent team and virtual keys from keys.yaml on the RUNNING local gateway (run-local.sh).
# Idempotent; run after the first start and whenever keys.yaml, a limit or a key value in .env changes.
#
#   ./provision-keys.sh            # apply
#   ./provision-keys.sh --check    # verify only (exit 1 on drift)
#   ./provision-keys.sh --dry-run
#
# Uses the master key from .env (administration only); the provider key and DB password are not passed on.
set -euo pipefail
cd "$(dirname "$0")"
. scripts/load-env.sh
unset ANTHROPIC_API_KEY ANTHROPIC_FOUNDRY_API_KEY LITELLM_DB_PASSWORD
py=.venv/Scripts/python.exe; [ -x "$py" ] || py=.venv/bin/python
exec "$py" scripts/provision_keys.py --config keys.yaml --base-url "http://127.0.0.1:${LITELLM_PORT:-4000}" "$@"
