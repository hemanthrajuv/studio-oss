#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Dependency audit (open-source-release 4.3): fails on any known vulnerability in the API's locked Python
# packages (pip-audit, every severity) and on a high or critical one in the web app's (pnpm audit).
#
#   scripts/audit_deps.sh                       # both, from the lockfiles
#   scripts/audit_deps.sh --python FILE         # pip-audit one requirements file (used by the self-test)
set -euo pipefail
cd "$(dirname "$0")/.."

python_audit() {  # $1: a requirements file with exact pins
  uvx --from "pip-audit==2.9.0" pip-audit --strict --disable-pip --no-deps -r "$1"
}

if [[ "${1:-}" == "--python" ]]; then
  python_audit "$2"
  exit
fi

req="$(mktemp)"
trap 'rm -f "$req"' EXIT
(cd apps/api && uv export --frozen --no-hashes --no-emit-project --no-emit-workspace --format requirements-txt) \
  | grep -v '^-e ' > "$req"
echo "pip-audit: $(grep -c '==' "$req") locked Python packages"
python_audit "$req"

echo "pnpm audit: apps/web"
(cd apps/web && pnpm audit --audit-level high)
