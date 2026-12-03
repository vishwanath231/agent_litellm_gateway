-- LiteLLM gateway storage INSIDE the backend database (one database for both; user decision, 03-Dec-2026).
--
-- Creates, only if missing:
--   role   litellm_gateway   LOGIN, not superuser, cannot create databases/roles
--   schema litellm           in the backend database (default manufacturing_agents), owned by litellm_gateway.
--                            LiteLLM (Prisma) creates and migrates all its tables there (?schema=litellm in its URL).
-- Isolation inside the shared database:
--   * litellm_gateway may CONNECT to the database and use ONLY schema litellm. It is granted nothing on the nine
--     business schemas (sales, procurement, audit, ...), and their grants name the agents_* roles only.
--   * PUBLIC (and so agents_app / agents_migrator / agents_readonly) gets nothing on schema litellm.
--   * The backend's Alembic and verify_database.py ignore schemas they do not own, so `litellm` never shows up as drift.
--
-- Idempotent and non-destructive: no DROP, no TRUNCATE, no DELETE. Safe to run again (re-applies password + grants).
-- Run as the server superuser (only a superuser or CREATEROLE role can create the login):
--
--   psql -v ON_ERROR_STOP=1 -U postgres -h 127.0.0.1 -d manufacturing_agents \
--        -v gw_pw="$LITELLM_DB_PASSWORD" -v app_db=manufacturing_agents -f init-litellm-db.sql
--
-- or `scripts/init-litellm-db.sh`, which reads the password from the environment.
\set ON_ERROR_STOP on

SELECT 'CREATE ROLE litellm_gateway LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION CONNECTION LIMIT 20'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'litellm_gateway')
\gexec

-- (Re)apply the password and attributes every run, so a rotated LITELLM_DB_PASSWORD takes effect.
ALTER ROLE litellm_gateway WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION CONNECTION LIMIT 20 PASSWORD :'gw_pw';

-- Must be connected to the shared backend database (the -d / app_db argument).
SELECT current_database() = :'app_db' AS connected_to_app_db \gset
\if :connected_to_app_db
\else
  \echo 'connect with -d to the backend database named by -v app_db (default manufacturing_agents)'
  \quit 3
\endif

SELECT format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO litellm_gateway', current_database()) \gexec

CREATE SCHEMA IF NOT EXISTS litellm AUTHORIZATION litellm_gateway;
ALTER SCHEMA litellm OWNER TO litellm_gateway;
REVOKE ALL ON SCHEMA litellm FROM PUBLIC;

-- LiteLLM's connections resolve unqualified names in its own schema only.
SELECT format('ALTER ROLE litellm_gateway IN DATABASE %I SET search_path = litellm', current_database()) \gexec

-- Belt and braces: the gateway identity holds nothing on the business schemas, even if a grant was added by hand.
SELECT format('REVOKE ALL ON ALL TABLES IN SCHEMA %I FROM litellm_gateway', nspname)
FROM pg_namespace WHERE nspname IN ('identity','master_data','sales','procurement','platform','agent_runtime','integration','governance','audit')
\gexec
SELECT format('REVOKE ALL ON SCHEMA %I FROM litellm_gateway', nspname)
FROM pg_namespace WHERE nspname IN ('identity','master_data','sales','procurement','platform','agent_runtime','integration','governance','audit')
\gexec
