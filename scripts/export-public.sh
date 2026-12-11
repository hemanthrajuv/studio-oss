#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Build the public repository from the private one as a fresh history (design: "Public history: fresh
# export, not rewrite"). Nothing is pushed or published: the owner reviews the report and publishes.
#
#   scripts/export-public.sh --dry-run [OUT]   copy + scan + report only
#   scripts/export-public.sh OUT               copy + scan; on zero findings, `git init` OUT and make one
#                                              signed-off commit (author from git config or EXPORT_AUTHOR)
#
# What is copied: the files of the committed HEAD (`git archive`, so nobody's uncommitted edits leak),
# minus every path in scripts/public-exclude.txt. Scans run on the copy:
#   1. scripts/check_private.py --dir     private paths, VPN addresses and names, hashed private words,
#                                         emails, home folders, craft-database fingerprints, media licences
#   2. gitleaks dir (with .gitleaks.toml) secrets, when gitleaks is installed (required unless
#                                         EXPORT_ALLOW_NO_GITLEAKS=1)
#   3. scripts/check_headers.py           licence headers
# Any finding fails the export and no repository is created. The report is kept next to OUT
# (OUT.scan-report.txt).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DRY=0
if [[ "${1:-}" == "--dry-run" ]]; then DRY=1; shift; fi
OUT="${1:-$ROOT/../studio-public-export}"
OUT="$(mkdir -p "$(dirname "$OUT")" && cd "$(dirname "$OUT")" && pwd)/$(basename "$OUT")"
REPORT="$OUT.scan-report.txt"

if [[ -e "$OUT" ]]; then
  echo "export: $OUT already exists; remove it or pick another folder" >&2
  exit 2
fi
case "$OUT/" in "$ROOT"/*) echo "export: OUT must be outside the private repository" >&2; exit 2;; esac

cd "$ROOT"
HEAD_SHA="$(git rev-parse HEAD)"
mkdir -p "$OUT"
git archive --format=tar HEAD | tar -x -C "$OUT"

# drop private paths
while IFS= read -r line; do
  line="${line%%#*}"; line="$(echo "$line" | sed 's/[[:space:]]*$//')"
  [[ -z "$line" ]] && continue
  rm -rf "${OUT:?}/${line%/}"
done < "$ROOT/scripts/public-exclude.txt"

{
  echo "# Public export scan report"
  echo "private HEAD: $HEAD_SHA"
  echo "export: $OUT"
  echo "date: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "files: $(find "$OUT" -type f | wc -l | tr -d ' ')"
  echo
} > "$REPORT"

FAIL=0
echo "## private-material scan" >> "$REPORT"
python3 "$ROOT/scripts/check_private.py" --root "$ROOT" --dir "$OUT" >> "$REPORT" 2>&1 || FAIL=1

echo >> "$REPORT"; echo "## secrets (gitleaks)" >> "$REPORT"
if command -v gitleaks >/dev/null 2>&1; then
  gitleaks dir "$OUT" --config "$ROOT/.gitleaks.toml" --no-banner --redact >> "$REPORT" 2>&1 || FAIL=1
elif [[ "${EXPORT_ALLOW_NO_GITLEAKS:-0}" == "1" ]]; then
  echo "gitleaks not installed: skipped (EXPORT_ALLOW_NO_GITLEAKS=1)" >> "$REPORT"
else
  echo "gitleaks not installed: install it or set EXPORT_ALLOW_NO_GITLEAKS=1" >> "$REPORT"; FAIL=1
fi

echo >> "$REPORT"; echo "## licence headers" >> "$REPORT"
FILES=$(cd "$OUT" && find . -type f | sed 's#^\./##' | sort)
# shellcheck disable=SC2086
(cd "$OUT" && python3 "$ROOT/scripts/check_headers.py" --root "$OUT" $FILES) >> "$REPORT" 2>&1 || FAIL=1

echo >> "$REPORT"
if [[ $FAIL -ne 0 ]]; then
  echo "RESULT: FINDINGS — the export is not usable; fix them in the private repo and export again" >> "$REPORT"
  cat "$REPORT"
  exit 1
fi
echo "RESULT: zero findings" >> "$REPORT"

if [[ $DRY -eq 1 ]]; then
  echo "dry run: no repository created" >> "$REPORT"
  cat "$REPORT"
  exit 0
fi

AUTHOR="${EXPORT_AUTHOR:-$(git config user.name) <$(git config user.email)>}"
NAME="${AUTHOR% <*}"; EMAIL="${AUTHOR##*<}"; EMAIL="${EMAIL%>}"
(
  cd "$OUT"
  git init -q -b main
  git add -A
  GIT_AUTHOR_NAME="$NAME" GIT_AUTHOR_EMAIL="$EMAIL" GIT_COMMITTER_NAME="$NAME" GIT_COMMITTER_EMAIL="$EMAIL" \
    git commit -q -s -m "Studio: first public release" -m "Exported from a scanned tree; see the scan report kept with the release."
)
echo "repository: $OUT (one commit $(git -C "$OUT" rev-parse --short HEAD); nothing pushed)" >> "$REPORT"
cat "$REPORT"
