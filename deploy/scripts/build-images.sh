#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Build Studio's three images from this checkout, for installs that don't pull published images.
#   deploy/scripts/build-images.sh [PREFIX] [TAG]     (defaults: studio-local and the version in apps/api)
# Then set STUDIO_IMAGE_PREFIX and STUDIO_VERSION in deploy/.env.prod to the same values.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
PREFIX=${1:-studio-local}
TAG=${2:-$(sed -n 's/^version *= *"\(.*\)"/\1/p' "$ROOT/apps/api/pyproject.toml" | head -1)}
cd "$ROOT"
echo "building $PREFIX/studio-{api,web,blender-sandbox}:$TAG"
docker build -q -f apps/api/Dockerfile -t "$PREFIX/studio-api:$TAG" . >/dev/null
docker build -q -t "$PREFIX/studio-web:$TAG" apps/web >/dev/null
docker build -q -f apps/blender-sandbox/Dockerfile -t "$PREFIX/studio-blender-sandbox:$TAG" . >/dev/null
echo "built. In deploy/.env.prod set:  STUDIO_IMAGE_PREFIX=$PREFIX  STUDIO_VERSION=$TAG"
