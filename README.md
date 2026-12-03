# litellm-gateway

The self-hosted LiteLLM Proxy through which **agent-backend** (AG-02 Sales & CRM, AG-04 Procurement & Supplier) reaches Claude. It is a separate project from the app:
- it has its own `docker-compose.yml` and its own `.env`;
- it is the only place holding the upstream key (Microsoft Foundry or Anthropic).

The application holds two virtual keys and calls `http://litellm:4000`.

Design and operation docs live with the application: `../agent-backend/docs/architecture/llm-gateway.md`, `model-routing.md` and `../agent-backend/docs/infrastructure/` (setup, rate limits, security, monitoring, load testing).

## Files
| Path | Purpose |
|---|---|
| `docker-compose.yml` | `litellm`, `litellm-redis`, one-shot `litellm-provision`; `mock-anthropic` under the profile `mock-provider` |
| `docker-compose.override.example.yml` | publish `127.0.0.1:4000`, only when the API runs on the host instead of in Docker |
| `docker-compose.test.yml` | self-contained test harness (own PostgreSQL, Redis, mock upstream) for `agent-backend/tests/gateway` |
| `config.yaml` | aliases `fast-model` / `standard-model` / `reasoning-model` → `CLAUDE_*_MODEL`; no retries or fallbacks in the router; no prompt logging |
| `keys.yaml` | team plus identities (AG-02, AG-04, dev, eval, admin-ops), each with limits, budget and expiry; values come from `.env` |
| `scripts/start-litellm.sh` | entrypoint: resolves `LLM_UPSTREAM=anthropic\|foundry`; refuses to start with a missing secret |
| `scripts/init-litellm-db.sh` / `.sql` | role and database `litellm_gateway` on the existing PostgreSQL (idempotent, never drops) |
| `scripts/generate_secrets.py` | generate missing secrets; `--backend-env` copies only the agent keys to the app |
| `scripts/provision_keys.py` | apply `keys.yaml` (idempotent; `--check` reports drift) |
| `scripts/verify_models.py` | check that each alias's model or deployment answers (`--probe`: one `max_tokens=1` call per alias) |
| `mock-anthropic/server.py` | deterministic Anthropic Messages API stand-in (also serves Foundry's `/anthropic/...` path) |
| `monitoring/prometheus.yml` | scrape example for the app and the gateway |

## First run
```bash
cp .env.example .env
python scripts/generate_secrets.py --write .env --backend-env ../agent-backend/.env
# edit .env: LLM_UPSTREAM, the Foundry (or Anthropic) key and resource, CLAUDE_*_MODEL = deployment names, limits

# once, as a PostgreSQL superuser (Git Bash; psql from the Windows install):
export LITELLM_DB_PASSWORD="$(grep '^LITELLM_DB_PASSWORD=' .env | cut -d= -f2)"
read -rsp "PostgreSQL superuser password: " PGPASSWORD; echo; export PGPASSWORD
PATH="/c/Program Files/PostgreSQL/18/bin:$PATH" PGHOST=127.0.0.1 PGUSER=postgres sh scripts/init-litellm-db.sh
unset PGPASSWORD LITELLM_DB_PASSWORD

MSYS_NO_PATHCONV=1 docker compose run --rm --no-deps --entrypoint python litellm /etc/litellm/scripts/verify_models.py --probe
docker compose up -d                       # gateway; litellm-provision applies keys.yaml
docker compose logs litellm-provision      # created / updated / unchanged per identity (never prints keys)
```
Then, in `../agent-backend`, set `LLM_MODE=gateway` in `.env` and start the app (`docker compose up -d`). Its `api` container joins the same internal network, `llm-gateway`.

If the API runs **on the host** (uvicorn or pytest), also run `cp docker-compose.override.example.yml docker-compose.override.yml` and restart the gateway. Its `LITELLM_BASE_URL` is then `http://127.0.0.1:4000`.

On Git Bash, prefix any command that passes a container path (`/etc/...`) with `MSYS_NO_PATHCONV=1`.

## Test harness (no spend)
```bash
docker compose -f docker-compose.test.yml up -d --wait          # HARNESS_UPSTREAM=foundry to emulate Foundry
docker compose -f docker-compose.test.yml run --rm litellm-provision
cd ../agent-backend && LITELLM_TEST_BASE_URL=http://127.0.0.1:4400 .venv/Scripts/python -m pytest tests/gateway -q
```
