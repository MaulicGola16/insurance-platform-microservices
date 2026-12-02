#!/bin/bash
# Runs once, on first start of an empty Postgres volume.
# One database + one owner role per service (ADR-0002), no cross-database access,
# plus a read-only role for the Postgres MCP (harness/mcp-policy.md).
set -euo pipefail

psql_admin() { psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" "$@"; }

create_service_db() {
  local db="$1" role="$2" password="$3"
  psql_admin --dbname postgres -v role="$role" -v db="$db" -v pw="$password" <<'SQL'
CREATE ROLE :"role" LOGIN PASSWORD :'pw';
CREATE DATABASE :"db" OWNER :"role";
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO :"role";
SQL
  # Read-only agent: connect + select on tables the owner creates later (migrations).
  psql_admin --dbname "$db" -v role="$role" -v db="$db" <<'SQL'
GRANT CONNECT ON DATABASE :"db" TO readonly_agent;
ALTER SCHEMA public OWNER TO :"role";
GRANT USAGE ON SCHEMA public TO readonly_agent;
ALTER DEFAULT PRIVILEGES FOR ROLE :"role" IN SCHEMA public GRANT SELECT ON TABLES TO readonly_agent;
SQL
}

psql_admin --dbname postgres -v pw="$READONLY_AGENT_PASSWORD" <<'SQL'
CREATE ROLE readonly_agent LOGIN PASSWORD :'pw' NOSUPERUSER NOCREATEDB NOCREATEROLE;
ALTER ROLE readonly_agent SET default_transaction_read_only = on;
SQL

create_service_db auth_db    auth_svc    "$AUTH_DB_PASSWORD"
create_service_db quote_db   quote_svc   "$QUOTE_DB_PASSWORD"
create_service_db policy_db  policy_svc  "$POLICY_DB_PASSWORD"
create_service_db payment_db payment_svc "$PAYMENT_DB_PASSWORD"
create_service_db claims_db  claims_svc  "$CLAIMS_DB_PASSWORD"
create_service_db catalog_db catalog_svc "$CATALOG_DB_PASSWORD"
create_service_db notification_db notification_svc "$NOTIFICATION_DB_PASSWORD"

echo "insurance-platform: service databases created"
