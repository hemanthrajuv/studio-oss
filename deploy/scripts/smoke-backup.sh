#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Seed a project and a media file, back up, wipe every volume, restore into a fresh stack, and check the
# project is there and its media URL serves the same bytes. Used by CI.
#   deploy/scripts/smoke-backup.sh IMAGE_PREFIX VERSION [PROJECT] [PORT]
set -euo pipefail
PREFIX=${1:?image prefix}; VERSION=${2:?version}; PROJECT=${3:-studio-backup-smoke}; PORT=${4:-3491}
DEPLOY=$(cd "$(dirname "$0")/.." && pwd)
WORK=$(mktemp -d)
umask 077
{
  echo "STUDIO_IMAGE_PREFIX=$PREFIX"; echo "STUDIO_VERSION=$VERSION"
  for k in POSTGRES_PASSWORD STUDIO_APP_DB_PASSWORD STUDIO_SECRET_KEY; do echo "$k=$(openssl rand -hex 24)"; done
  echo "STUDIO_PUBLIC_URL=http://localhost:$PORT"; echo "STUDIO_WEB_PORT=$PORT"; echo "STUDIO_LLM_ADAPTER=fake"
  echo "STUDIO_BLENDER_CPUS=1"   # CI runners have 2 CPUs; the default limit is 4
} > "$WORK/env"
export STUDIO_COMPOSE="docker compose -p $PROJECT -f $DEPLOY/compose.prod.yaml --env-file $WORK/env"
read -r -a C <<< "$STUDIO_COMPOSE"
cleanup() { [ "${KEEP:-0}" = 1 ] || "${C[@]}" down -v --remove-orphans >/dev/null 2>&1 || true; rm -rf "$WORK"; }
trap cleanup EXIT

"${C[@]}" up -d --wait --wait-timeout 300 > "$WORK/up.log" 2>&1 || { cat "$WORK/up.log" >&2; exit 1; }
BASE="http://127.0.0.1:$PORT" python3 - seed "$WORK" <<'PY'
import base64, hashlib, http.cookiejar, json, os, pathlib, sys, urllib.request, uuid
base, work = os.environ["BASE"], pathlib.Path(sys.argv[2])
jar = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
origin = base.replace("127.0.0.1", "localhost")
def call(method, path, body=None, csrf=None, ctype="application/json"):
    data = json.dumps(body).encode() if isinstance(body, dict) else body
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Origin": origin})
    if data is not None: req.add_header("Content-Type", ctype)
    if csrf: req.add_header("X-CSRF-Token", csrf)
    with op.open(req, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if r.headers.get_content_type() == "application/json" else raw
me = call("POST", "/api/auth/signup", {"email": "backup@example.org", "name": "Backup Check", "password": "correct-horse-1"})
csrf = me["csrf_token"]
proj = call("POST", "/api/projects", {"title": "Backup smoke project"}, csrf)
png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
b = uuid.uuid4().hex
body = (f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"dot.png\"\r\n"
        f"Content-Type: image/png\r\n\r\n").encode() + png + f"\r\n--{b}--\r\n".encode()
asset = call("POST", f"/api/projects/{proj['id']}/assets", body, csrf, f"multipart/form-data; boundary={b}")
(work / "seed.json").write_text(json.dumps({"project": proj["id"], "asset": asset["id"],
                                            "sha": hashlib.sha256(png).hexdigest()}))
print("seeded project", proj["id"], "asset", asset["id"])
PY
"$DEPLOY/scripts/backup.sh" "$WORK/backups" | tail -1
"${C[@]}" down -v >/dev/null 2>&1
echo "volumes wiped; restoring into a fresh stack"
"$DEPLOY/scripts/restore.sh" "$WORK"/backups/studio-* | tail -1
BASE="http://127.0.0.1:$PORT" python3 - check "$WORK" <<'PY'
import hashlib, http.cookiejar, json, os, pathlib, sys, urllib.request
base, work = os.environ["BASE"], pathlib.Path(sys.argv[2])
seed = json.loads((work / "seed.json").read_text())
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
origin = base.replace("127.0.0.1", "localhost")
def get(path):
    with op.open(urllib.request.Request(base + path, headers={"Origin": origin}), timeout=30) as r:
        return r.read()
req = urllib.request.Request(base + "/api/auth/signin", method="POST", headers={"Origin": origin, "Content-Type": "application/json"},
                             data=json.dumps({"email": "backup@example.org", "password": "correct-horse-1"}).encode())
op.open(req, timeout=30).read()
projects = json.loads(get("/api/projects"))
assert any(p["id"] == seed["project"] and p["title"] == "Backup smoke project" for p in projects), projects
url = json.loads(get(f"/api/assets/{seed['asset']}/url"))["url"]
data = get(url if url.startswith("/") else "/" + url.split("/", 3)[3])
assert hashlib.sha256(data).hexdigest() == seed["sha"], "media bytes differ"
print("restored: user signs in, project present, media URL serves the same bytes")
PY
echo "backup smoke ok"
