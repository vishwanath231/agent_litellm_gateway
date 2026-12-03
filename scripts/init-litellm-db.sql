-- LiteLLM gateway database on the EXISTING PostgreSQL server (no second server).
--
-- Creates, only if missing:
--   role     litellm_gateway   LOGIN, not superuser, cannot create databases/roles; owns ONLY its own database
--   database litellm_gateway   owned by litellm_gateway; LiteLLM creates and migrates its own tables in it (Prisma)
-- and makes sure the business database and the gateway database cannot reach each other's data:
--   * PUBLIC loses CONNECT on litellm_gateway (the app roles agents_* cannot connect to it)
--   * litellm_gateway has no CONNECT on manufacturing_agents (that database already REVOKEs ALL FROM PUBLIC)
--
-- Idempotent and non-destructive: no DROP, no TRUNCATE, no DELETE. Safe to run again (it re-applies the password and
-- the grants). Run as the server administrator (the role that created the agents_* roles):
--
--   psql -v ON_ERROR_STOP=1 -U <admin> -h <host> -d postgres -v gw_pw="$LITELLM_DB_PASSWORD" -f init-litellm-db.sql
--
-- or `scripts/init-litellm-db.sh`, which reads the password from the environment.
\set ON_ERROR_STOP on

SELECT format('CREATE ROLE litellm_gateway LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION CONNECTION LIMIT 40')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'litellm_gateway')
\gexec

-- (Re)apply the password and attributes every run, so a rotated LITELLM_DB_PASSWORD takes effect.
ALTER ROLE litellm_gateway WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION CONNECTION LIMIT 40 PASSWORD :'gw_pw';

SELECT 'CREATE DATABASE litellm_gateway OWNER litellm_gateway ENCODING ''UTF8'''
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'litellm_gateway')
\gexec

REVOKE ALL ON DATABASE litellm_gateway FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE litellm_gateway TO litellm_gateway;

-- The gateway identity must never read business data. manufacturing_agents REVOKEs ALL FROM PUBLIC at creation;
-- this makes the intent explicit even if that database exists under another name in this environment.
SELECT format('REVOKE ALL ON DATABASE %I FROM litellm_gateway', datname)
FROM pg_database WHERE datname IN ('manufacturing_agents', 'manufacturing_agents_test')
\gexec

\connect litellm_gateway
-- LiteLLM (Prisma) creates its tables in schema public of ITS OWN database; only the owner may create there.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO litellm_gateway;
