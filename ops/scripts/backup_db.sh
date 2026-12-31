#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
mkdir -p backups

PG_USER="${POSTGRES_USER:-datazo}"
PG_DB="${POSTGRES_DB:-datazo_ops}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_FILE="backups/manual_${STAMP}.dump"

docker compose exec -T db pg_dump -U "$PG_USER" -Fc "$PG_DB" > "$OUT_FILE"
echo "Backup saved to $OUT_FILE ($(du -h "$OUT_FILE" | cut -f1))"
