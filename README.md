# litellm-gateway

The self-hosted LiteLLM Proxy through which **agent-backend** (AG-02 Sales & CRM, AG-04 Procurement & Supplier) reaches Claude. It is a separate project from the app, with its own `.env`, and the only place that holds the upstream key (Microsoft Foundry or Anthropic).

- **No Docker:** a Python process from `.venv`, listening on `127.0.0.1:4000` (`run-local.sh`).
- **One database:** the gateway keeps its tables in the schema `litellm` of the backend's own database `manufacturing_agents`, as the login role `litellm_gateway`. That role owns `litellm` and has no rights on the nine business schemas. The backend's Alembic and `verify_database.py` ignore schemas they do not own.
- **No Redis:** a single gateway process (one worker) keeps the rate-limit counters in memory. The limits are exact, but they reset when the gateway restarts. Never run a second gateway process against the same keys.

The application holds only the agent virtual keys and calls `http://127.0.0.1:4000`. Design and operation docs live with the application: `../agent-backend/docs/architecture/llm-gateway.md`, `model-routing.md` and `../agent-backend/docs/infrastructure/` (setup, rate limits, security, monitoring, load testing).

## Files
| Path | Purpose |
|---|---|
| `setup-db.sh` | one-time DB setup (prompts for the superuser password; runs `scripts/init-litellm-db.sh`) |
| `run-local.sh` | start the gateway (foreground); applies LiteLLM's schema migrations on the first start or with `--migrate` |
| `provision-keys.sh` | apply `keys.yaml` to the running gateway (idempotent; `--check` reports drift) |
| `config.yaml` | aliases `fast-model` / `standard-model` / `reasoning-model` → `CLAUDE_*_MODEL`; no retries or fallbacks in the router; no prompt logging |
| `guardrails/` | gateway guardrails (ADR-024): `injection.py` (prompt-injection screen), `injection-patterns.yaml` (copy of SKL-PL-01), `keep_tools.py` (content filter that keeps `strict` tool schemas). Wired in `config.yaml` → `guardrails:` |
| `keys.yaml` | team plus identities (AG-02, AG-04, dev, eval, admin-ops), each with limits, budget and expiry; values come from `.env` |
| `scripts/init-litellm-db.sh` / `.sql` | role `litellm_gateway` and schema `litellm` in `manufacturing_agents` (idempotent, never drops) |
| `scripts/resolve-env.sh`, `scripts/load-env.sh` | resolve `LLM_UPSTREAM=anthropic\|foundry`, refuse missing secrets; read `.env` without executing it |
| `scripts/generate_secrets.py` | generate missing secrets; `--backend-env` copies only the agent keys to the app |
| `scripts/verify_models.py` | check that each alias's model or deployment answers (`--probe`: one `max_tokens=1` call per alias) |
| `docker-compose.test.yml`, `scripts/start-litellm.sh` | **test harness only** (pinned LiteLLM image, throw-away PostgreSQL, mock upstream) for `agent-backend/tests/gateway`; not used to run the gateway |
| `mock-anthropic/server.py` | deterministic Anthropic Messages API stand-in (also serves Foundry's `/anthropic/...` path) |
| `monitoring/prometheus.yml` | scrape example for the app and the gateway |

## First run (Git Bash, Windows)
```bash
# 1. Python environment (Python 3.12+)
python -m venv .venv
.venv/Scripts/pip install "litellm[proxy]==1.112.1" "prisma==0.11.0" "psycopg[binary]" prometheus_client
PATH="$PWD/.venv/Scripts:$PATH" .venv/Scripts/prisma generate --schema .venv/Lib/site-packages/litellm/proxy/schema.prisma

# 2. Secrets and settings
cp .env.example .env
.venv/Scripts/python scripts/generate_secrets.py --write .env --backend-env ../agent-backend/.env
# edit .env: LLM_UPSTREAM, the Foundry (or Anthropic) key and resource, CLAUDE_*_MODEL = deployment names, limits

# 3. Once, as the PostgreSQL superuser: role litellm_gateway + schema litellm in manufacturing_agents
./setup-db.sh            # prompts for the postgres password

# 4. Optional: check the deployments answer (3 calls of max_tokens=1)
bash -c '. scripts/load-env.sh && PYTHONUTF8=1 .venv/Scripts/python scripts/verify_models.py --probe'

# 5. Start (first start creates the ~120 LiteLLM tables in schema litellm: ~8 min; later starts ~4 min)
./run-local.sh
# 6. In a second terminal, once GET http://127.0.0.1:4000/health/readiness is healthy:
./provision-keys.sh
```
Then, in `../agent-backend`, set `LLM_MODE=gateway` and `LITELLM_BASE_URL=http://127.0.0.1:4000` in `.env` and start the API.

After upgrading LiteLLM, start once with `./run-local.sh --migrate`.

## Test harness (Docker, no spend)
```bash
docker compose -f docker-compose.test.yml -p llmgw-test up -d --wait    # HARNESS_UPSTREAM=foundry to emulate Foundry
cd ../agent-backend && LITELLM_TEST_BASE_URL=http://127.0.0.1:4400 .venv/Scripts/python -m pytest tests/gateway -q
docker compose -f docker-compose.test.yml -p llmgw-test down
```
The harness uses the same layout:
- a `manufacturing_agents` database with the gateway in schema `litellm`;
- no Redis;
- one worker.

Its init step also proves that `litellm_gateway` cannot read a business schema. On Git Bash, prefix any command that passes a container path (`/etc/...`) with `MSYS_NO_PATHCONV=1`.
