#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <path-to-backup.dump>" >&2
  exit 1
fi

DUMP_FILE="$1"
if [[ ! -f "$DUMP_FILE" ]]; then
  echo "Backup file not found: $DUMP_FILE" >&2
  exit 1
fi

cd "$(dirname "$0")/.."

PG_USER="${POSTGRES_USER:-datazo}"
PG_DB="${POSTGRES_DB:-datazo_ops}"

echo "Restoring $DUMP_FILE into database '$PG_DB'..."
docker compose exec -T db pg_restore -U "$PG_USER" -d "$PG_DB" --clean --if-exists --no-owner --no-privileges < "$DUMP_FILE"
echo "Restore complete."
