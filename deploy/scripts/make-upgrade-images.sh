#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Make two test releases on top of PREFIX/*:TAG, for the upgrade smoke tests (never published):
#   TAG-next    one extra migration that adds a table: a release with a new migration
#   TAG-broken  TAG-next plus a migration that fails: the old version must keep serving
#   deploy/scripts/make-upgrade-images.sh PREFIX TAG
set -euo pipefail
PREFIX=${1:?image prefix}; TAG=${2:?tag}
API="$PREFIX/studio-api"
head=$(docker run --rm "$API:$TAG" alembic heads | awk '{print $1}')
[ -n "$head" ] || { echo "no Alembic head in $API:$TAG"; exit 1; }
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
migration() {  # revision down_revision message sql
  cat > "$work/$1.py" <<PY
"""$3 (upgrade smoke test only)"""
from alembic import op
revision = "$1"
down_revision = "$2"
branch_labels = None
depends_on = None
def upgrade():
    op.execute("$4")
def downgrade():
    pass
PY
}
migration 9999_1 "$head" "smoke: a new table" "create table smoke_upgrade (id int)"
migration 9999_2 9999_1 "smoke: a migration that fails" "select broken_on_purpose from nowhere"
V=/srv/apps/api/studio/db/migrations/versions
printf 'FROM %s\nCOPY 9999_1.py %s/9999_1_smoke.py\n' "$API:$TAG" "$V" > "$work/next"
printf 'FROM %s\nCOPY 9999_2.py %s/9999_2_smoke_fail.py\n' "$API:$TAG-next" "$V" > "$work/broken"
docker build -q -f "$work/next" -t "$API:$TAG-next" "$work" >/dev/null
docker build -q -f "$work/broken" -t "$API:$TAG-broken" "$work" >/dev/null
for img in studio-web studio-blender-sandbox; do
  for suffix in next broken; do docker tag "$PREFIX/$img:$TAG" "$PREFIX/$img:$TAG-$suffix"; done
done
echo "made $API:$TAG-next (head 9999_1 on $head) and $API:$TAG-broken (fails at 9999_2)"
