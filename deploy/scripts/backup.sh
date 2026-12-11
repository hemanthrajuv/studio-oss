#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Back up a Compose install: the database (pg_dump, custom format) and the media in the objects volume, taken
# together into one dated folder. Safe while Studio runs (the dump is a consistent snapshot; the database is
# dumped first, so every file it refers to is already in the store when the files are copied).
#   deploy/scripts/backup.sh OUT_DIR
# STUDIO_COMPOSE overrides the Compose command (default: the production stack with deploy/.env.prod).
# With STUDIO_OBJECTS_BACKEND=s3 the media stay in your bucket: back it up with your provider's versioning or
# replication (docs/self-hosting/backups.md); this script then saves the database only.
set -euo pipefail
OUT=${1:?usage: backup.sh OUT_DIR}
DEPLOY=$(cd "$(dirname "$0")/.." && pwd)
read -r -a C <<< "${STUDIO_COMPOSE:-docker compose -f $DEPLOY/compose.prod.yaml --env-file $DEPLOY/.env.prod}"
DIR="$OUT/studio-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$DIR"
umask 077

echo "database -> $DIR/db.dump"
"${C[@]}" exec -T postgres pg_dump -U studio -d studio -Fc > "$DIR/db.dump"
revision=$("${C[@]}" exec -T postgres psql -U studio -d studio -Atc "select string_agg(version_num, ',') from alembic_version")

backend=$("${C[@]}" config --format json | python3 -c \
  "import json,sys; print(json.load(sys.stdin)['services']['api']['environment'].get('STUDIO_OBJECTS_BACKEND') or 'local')")
if [ "$backend" = local ]; then
  echo "media -> $DIR/objects.tar.gz"
  "${C[@]}" run --rm --no-deps -T --entrypoint tar api -C /srv/data/objects -czf - . > "$DIR/objects.tar.gz"
else
  echo "media: in the $backend object store, not copied (see docs/self-hosting/backups.md)"
fi
{
  echo "created: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "schema: $revision"
  echo "objects: $backend"
} > "$DIR/backup.txt"
( cd "$DIR" && sha256sum db.dump $( [ -f objects.tar.gz ] && echo objects.tar.gz ) > SHA256SUMS )
echo "backup ok: $DIR"
