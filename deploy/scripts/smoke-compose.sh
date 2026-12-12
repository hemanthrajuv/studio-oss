#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Bring the production Compose stack up from images, check the sign-up page loads and /api/ready is ready,
# then (unless KEEP=1) take it down again with its volumes. Used by CI and to check a release by hand.
#   deploy/scripts/smoke-compose.sh IMAGE_PREFIX VERSION [PROJECT] [PORT]
# The images must exist locally or be pullable: $IMAGE_PREFIX/studio-api:$VERSION, studio-web, studio-blender-sandbox.
# UPGRADE_TO=<tag> then upgrades to a release with a new migration; FAILING_TO=<tag> to one whose migration
# fails, and checks the old API keeps serving.
set -euo pipefail
PREFIX=${1:?image prefix, e.g. ghcr.io/hemanthrajuv}
VERSION=${2:?version tag}
PROJECT=${3:-studio-smoke}
PORT=${4:-3490}
DEPLOY=$(cd "$(dirname "$0")/.." && pwd)
ENVFILE=$(mktemp)
trap 'rm -f "$ENVFILE"' EXIT
umask 077
{
  echo "STUDIO_IMAGE_PREFIX=$PREFIX"
  echo "STUDIO_VERSION=$VERSION"
  for k in POSTGRES_PASSWORD STUDIO_APP_DB_PASSWORD STUDIO_SECRET_KEY; do echo "$k=$(openssl rand -hex 24)"; done
  echo "STUDIO_PUBLIC_URL=http://localhost:$PORT"
  echo "STUDIO_WEB_PORT=$PORT"
  echo "STUDIO_LLM_ADAPTER=fake"
  echo "STUDIO_BLENDER_CPUS=1"   # CI runners have 2 CPUs; the default limit is 4
} > "$ENVFILE"
C=(docker compose -p "$PROJECT" -f "$DEPLOY/compose.prod.yaml" --env-file "$ENVFILE")

cleanup() {
  if [ "${KEEP:-0}" != 1 ]; then "${C[@]}" down -v --remove-orphans >/dev/null 2>&1 || true; fi
  rm -f "$ENVFILE"
}
trap cleanup EXIT

"${C[@]}" up -d --wait --wait-timeout 300
echo "== migrate"
"${C[@]}" logs migrate | tail -3
echo "== /api/ready"
ready=$(curl -fsS "http://127.0.0.1:$PORT/api/ready")
echo "$ready"
echo "$ready" | grep -q '"status":"ready"'
echo "== sign-up page"
code=$(curl -s -o /tmp/smoke-signup.$$ -w '%{http_code}' "http://127.0.0.1:$PORT/signup")
grep -qi "sign up\|create your account\|signup" /tmp/smoke-signup.$$ || { echo "sign-up page has no sign-up form"; exit 1; }
rm -f /tmp/smoke-signup.$$
[ "$code" = 200 ] || { echo "sign-up page answered $code"; exit 1; }
set_version() { sed -i.bak "s/^STUDIO_VERSION=.*/STUDIO_VERSION=$1/" "$ENVFILE" && rm -f "$ENVFILE.bak"; }
api_image() { docker inspect -f '{{.Config.Image}}' "$("${C[@]}" ps -q api)"; }

if [ -n "${UPGRADE_TO:-}" ]; then
  echo "== upgrade to $UPGRADE_TO"
  set_version "$UPGRADE_TO"
  "${C[@]}" pull -q --ignore-pull-failures >/dev/null 2>&1 || true
  "${C[@]}" run --rm migrate 2>&1 | grep "Running upgrade" | tail -2
  "${C[@]}" up -d --wait --wait-timeout 300
  curl -fsS "http://127.0.0.1:$PORT/api/ready" | grep -q '"status":"ready"'
  echo "upgraded: $(api_image)"
fi
if [ -n "${FAILING_TO:-}" ]; then
  echo "== upgrade to $FAILING_TO (its migration fails)"
  served=$(api_image)
  set_version "$FAILING_TO"
  if out=$("${C[@]}" run --rm migrate 2>&1); then echo "the failing migration succeeded"; exit 1; fi
  echo "$out" | grep -E "Running upgrade|Error" | tail -3
  # the documented upgrade stops here: `up` runs only after the migration succeeds
  [ "$(api_image)" = "$served" ] || { echo "API changed to $(api_image) after a failed migration"; exit 1; }
  curl -fsS "http://127.0.0.1:$PORT/api/ready" | grep -q '"status":"ready"'
  echo "old version ($served) still serving after the failed migration"
fi
echo "compose smoke ok: $PREFIX/*:$VERSION"
