#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Proves the provider plugin template works as a plugin author would use it (open-source-release 7.4):
#   1. copy plugins/template-provider and rename it (package, entry point, provider id) to "example";
#   2. run its tests (the SDK conformance kit, offline) in a fresh virtualenv;
#   3. install the renamed plugin into the API image and check Studio loads it, with its licence, in the
#      data behind GET /api/admin/plugins.
# Usage: scripts/check-plugin-template.sh [API_IMAGE]   (step 3 is skipped when no image is given)
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
IMAGE=${1:-}
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

P="$WORK/studio-provider-example"
cp -R "$ROOT/plugins/template-provider" "$P"
find "$P" \( -name __pycache__ -o -name "*.egg-info" -o -name .venv -o -name .pytest_cache \) -prune -exec rm -rf {} +
mv "$P/src/studio_provider_template" "$P/src/studio_provider_example"
find "$P" -type f \( -name '*.py' -o -name '*.toml' -o -name '*.md' \) -print0 | xargs -0 sed -i.bak \
  -e 's/studio_provider_template/studio_provider_example/g' \
  -e 's/studio-provider-template/studio-provider-example/g' \
  -e 's/^template = /example = /' \
  -e 's/"template/"example/g'
find "$P" -name '*.bak' -delete
if grep -rq 'studio_provider_template\|"template' "$P"; then
  echo "rename left template names behind:"; grep -rn 'studio_provider_template\|"template' "$P"; exit 1
fi

echo "== the renamed plugin's own tests"
uv venv -q "$WORK/venv"
VIRTUAL_ENV="$WORK/venv" uv pip install -q -e "$ROOT/packages/studio-plugin-sdk" -e "$P[test]"
(cd "$P" && "$WORK/venv/bin/python" -m pytest -q)

if [ -z "$IMAGE" ]; then
  echo "no API image given; skipped the install check"; exit 0
fi

echo "== installed into $IMAGE"
cat > "$WORK/Dockerfile" <<DOCKER
FROM $IMAGE
USER root
COPY studio-provider-example /tmp/studio-provider-example
RUN uv pip install --python /srv/apps/api/.venv/bin/python --no-deps /tmp/studio-provider-example
USER studio
DOCKER
TAG="studio-api-plugin-check:$$"
docker build -q -t "$TAG" "$WORK" >/dev/null
# the route's data, read in the image (the route itself, owner-only, is covered by tests/test_plugin_sdk.py)
docker run --rm -e STUDIO_ENV=test "$TAG" python -c '
from studio.generation.plugin_routes import list_installed_plugins
out = list_installed_plugins(None)
p = {x.id: x for x in out.plugins}["example"]
assert p.loaded and p.licence == "MIT-0" and p.reason is None, p
print("plugin example loaded: version", p.version, "licence", p.licence, "SDK", out.sdk_version)
'
docker rmi -f "$TAG" >/dev/null
echo "plugin template ok"
