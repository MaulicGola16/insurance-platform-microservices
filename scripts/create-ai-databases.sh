#!/bin/bash
# One-off for an EXISTING Postgres volume (ADR-0005): creates rag_db (+ pgvector) and agent_db.
# Fresh volumes don't need this — infra/db-init/postgres/02-ai-databases.sh runs on first start.
# Usage (repo root, after `docker compose ... up -d --build postgres` so the pgvector image is running):
#   ./scripts/create-ai-databases.sh
set -euo pipefail
cd "$(dirname "$0")/.."

docker compose -f infra/docker-compose.yml --env-file .env exec -T postgres \
  bash /docker-entrypoint-initdb.d/02-ai-databases.sh
