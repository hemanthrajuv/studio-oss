#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Restore a backup from backup.sh into a fresh Compose install (empty volumes), then start Studio.
#   deploy/scripts/restore.sh BACKUP_DIR
# Use the same STUDIO_SECRET_KEY as the install the backup came from: provider keys stored in the database
# are encrypted with it. Other secrets (database passwords) may be new. A backup from an older release is
# migrated to this release after it is restored.
# STUDIO_COMPOSE overrides the Compose command (default: the production stack with deploy/.env.prod).
set -euo pipefail
SRC=${1:?usage: restore.sh BACKUP_DIR}
DEPLOY=$(cd "$(dirname "$0")/.." && pwd)
read -r -a C <<< "${STUDIO_COMPOSE:-docker compose -f $DEPLOY/compose.prod.yaml --env-file $DEPLOY/.env.prod}"
( cd "$SRC" && sha256sum -c --quiet SHA256SUMS ) || { echo "the backup's checksums don't match"; exit 1; }

"${C[@]}" up -d --wait postgres
tables=$("${C[@]}" exec -T postgres psql -U studio -d studio -Atc \
  "select count(*) from information_schema.tables where table_schema = 'public'")
if [ "$tables" != 0 ] && [ "${FORCE:-0}" != 1 ]; then
  echo "the database already has $tables tables: restore into a fresh install (or set FORCE=1 to replace it)"
  exit 1
fi
echo "roles and schema"
# creates the studio_app role with this install's password (the restore then replaces the schema)
out=$("${C[@]}" run --rm migrate 2>&1) || { echo "$out"; exit 1; }
echo "database <- $SRC/db.dump"
"${C[@]}" exec -T postgres pg_restore -U studio -d studio --clean --if-exists --single-transaction < "$SRC/db.dump"
"${C[@]}" run --rm migrate 2>&1 | grep "Running upgrade" || echo "schema already at this release"
if [ -f "$SRC/objects.tar.gz" ]; then
  echo "media <- $SRC/objects.tar.gz"
  "${C[@]}" run --rm --no-deps -T --entrypoint tar api -C /srv/data/objects -xzf - < "$SRC/objects.tar.gz"
fi
"${C[@]}" up -d --wait
echo "restore ok"
