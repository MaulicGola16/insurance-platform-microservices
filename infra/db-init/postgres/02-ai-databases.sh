#!/bin/bash
# AI databases (ADR-0005): rag_db (+ pgvector) for rag-service, agent_db for agent-service;
# kyc_db for kyc-service (ADR-0008).
# Runs automatically on first start of an empty Postgres volume (after 01-create-databases.sh).
# Idempotent: for an EXISTING volume run scripts/create-ai-databases.sh, which executes this file in the container.
set -euo pipefail

: "${RAG_DB_PASSWORD:?RAG_DB_PASSWORD must be set}"
: "${AGENT_DB_PASSWORD:?AGENT_DB_PASSWORD must be set}"
: "${KYC_DB_PASSWORD:?KYC_DB_PASSWORD must be set}"

psql_admin() { psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" "$@"; }

ensure_service_db() {
  local db="$1" role="$2" password="$3"
  if [ "$(psql_admin --dbname postgres -tAc "SELECT 1 FROM pg_roles WHERE rolname = '$role'")" != "1" ]; then
    psql_admin --dbname postgres -v role="$role" -v pw="$password" <<'SQL'
CREATE ROLE :"role" LOGIN PASSWORD :'pw';
SQL
  fi
  if [ "$(psql_admin --dbname postgres -tAc "SELECT 1 FROM pg_database WHERE datname = '$db'")" != "1" ]; then
    psql_admin --dbname postgres -v role="$role" -v db="$db" <<'SQL'
CREATE DATABASE :"db" OWNER :"role";
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO :"role";
SQL
  fi
  # Read-only role for the Postgres MCP (harness/mcp-policy.md), if 01-create-databases.sh created it.
  psql_admin --dbname "$db" -v role="$role" -v db="$db" <<'SQL'
ALTER SCHEMA public OWNER TO :"role";
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'readonly_agent') THEN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO readonly_agent', current_database());
    GRANT USAGE ON SCHEMA public TO readonly_agent;
  END IF;
END $$;
SQL
  if [ "$(psql_admin --dbname postgres -tAc "SELECT 1 FROM pg_roles WHERE rolname = 'readonly_agent'")" = "1" ]; then
    psql_admin --dbname "$db" -v role="$role" <<'SQL'
ALTER DEFAULT PRIVILEGES FOR ROLE :"role" IN SCHEMA public GRANT SELECT ON TABLES TO readonly_agent;
SQL
  fi
}

ensure_service_db rag_db   rag_svc   "$RAG_DB_PASSWORD"
ensure_service_db agent_db agent_svc "$AGENT_DB_PASSWORD"
ensure_service_db kyc_db   kyc_svc   "$KYC_DB_PASSWORD"    # ADR-0008

# pgvector needs a superuser to install; the service's migration then finds it already present.
psql_admin --dbname rag_db -c "CREATE EXTENSION IF NOT EXISTS vector;"

echo "insurance-platform: AI databases ready (rag_db with pgvector, agent_db, kyc_db)"
