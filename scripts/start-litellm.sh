#!/bin/sh
# Entrypoint of the litellm service in the Docker TEST HARNESS (docker-compose.test.yml) only. The gateway itself
# runs without Docker: run-local.sh. Upstream resolution and secret checks: scripts/resolve-env.sh.
# No Redis: ONE process (--num_workers 1) keeps the rate-limit counters in memory.
set -eu
. "$(dirname "$0")/resolve-env.sh"
echo "litellm: upstream=${LLM_UPSTREAM:-anthropic} base=${LLM_UPSTREAM_API_BASE}" >&2
exec /app/docker-entrypoint.sh proxy --config /etc/litellm/config.yaml --port 4000 --num_workers 1
