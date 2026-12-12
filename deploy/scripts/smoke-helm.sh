#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Install the Helm chart into a throwaway kind cluster, check it becomes ready, then (optionally) upgrade to a
# release with a new migration and to one whose migration fails. Used by CI and to check the chart by hand.
#   deploy/scripts/smoke-helm.sh IMAGE_PREFIX TAG [UPGRADE_TAG] [FAILING_TAG]
# Needs kind, kubectl, helm and docker. The images must exist locally:
#   $IMAGE_PREFIX/studio-api:$TAG and $IMAGE_PREFIX/studio-web:$TAG (and the same for the other tags).
# KEEP=1 leaves the cluster; CLUSTER names it (default studio-smoke).
set -euo pipefail
PREFIX=${1:?image prefix}; TAG=${2:?tag}; UPGRADE=${3:-}; FAILING=${4:-}
CLUSTER=${CLUSTER:-studio-smoke}
CHART=$(cd "$(dirname "$0")/../helm/studio" && pwd)
NS=studio
K=(kubectl --context "kind-$CLUSTER" -n "$NS")

diagnose() {  # on failure: what did not become ready, and why
  echo "== pods"; "${K[@]}" get pods -o wide 2>&1 || true
  echo "== node capacity and requests"; kubectl --context "kind-$CLUSTER" describe nodes 2>&1 | sed -n '/^Allocatable/,/^Events/p' || true
  echo "== pods not ready"
  for p in $("${K[@]}" get pods --no-headers 2>/dev/null | awk '{split($2, r, "/")} r[1] != r[2] && $3 != "Completed" {print $1}'); do
    "${K[@]}" describe pod "$p" 2>&1 | sed -n '/^Events/,$p'; "${K[@]}" logs "$p" --all-containers --tail 30 2>&1 || true
  done
}
cleanup() { rc=$?; [ $rc = 0 ] || diagnose; [ "${KEEP:-0}" = 1 ] || kind delete cluster --name "$CLUSTER" >/dev/null 2>&1 || true; exit $rc; }
trap cleanup EXIT
kind get clusters 2>/dev/null | grep -qx "$CLUSTER" || kind create cluster --name "$CLUSTER" --wait 120s
for t in $TAG $UPGRADE $FAILING; do
  kind load docker-image --name "$CLUSTER" "$PREFIX/studio-api:$t" "$PREFIX/studio-web:$t" >/dev/null
done
kubectl --context "kind-$CLUSTER" create namespace "$NS" --dry-run=client -o yaml | kubectl --context "kind-$CLUSTER" apply -f - >/dev/null

PGPW=$(openssl rand -hex 16)
"${K[@]}" create secret generic studio \
  --from-literal=secret-key="$(openssl rand -hex 32)" \
  --from-literal=app-db-password="$(openssl rand -hex 16)" \
  --from-literal=database-url="postgresql+psycopg://studio:$PGPW@postgres:5432/studio" \
  --dry-run=client -o yaml | "${K[@]}" apply -f - >/dev/null
# a plain Postgres for the smoke test (production: the bundled CloudNativePG option or a managed database)
cat <<YAML | "${K[@]}" apply -f - >/dev/null
apiVersion: apps/v1
kind: Deployment
metadata: {name: postgres}
spec:
  selector: {matchLabels: {app: postgres}}
  template:
    metadata: {labels: {app: postgres}}
    spec:
      containers:
        - name: postgres
          image: postgres:17
          env:
            - {name: POSTGRES_USER, value: studio}
            - {name: POSTGRES_DB, value: studio}
            - {name: POSTGRES_PASSWORD, value: "$PGPW"}
          ports: [{containerPort: 5432}]
---
apiVersion: v1
kind: Service
metadata: {name: postgres}
spec:
  selector: {app: postgres}
  ports: [{port: 5432}]
YAML

VALUES=(--set image.prefix="$PREFIX" --set image.pullPolicy=Never --set existingSecret=studio
        --set publicUrl=http://localhost:3480 --set ingress.enabled=false --set llmAdapter=fake
        --set objects.backend=local --set objects.persistence.accessMode=ReadWriteOnce
        --set objects.persistence.size=1Gi --set api.replicas=1 --set web.replicas=1
        # CI runners have 2 CPUs and kind's own pods request about 1; the render worker's default request
        # (1 CPU) would leave it Pending and the install would time out
        --set workers.render.resources.requests.cpu=250m)
H=(helm --kube-context "kind-$CLUSTER" -n "$NS")

ready() {  # the API's own readiness answer, from inside its pod
  "${K[@]}" exec deploy/studio-api -c api -- python -c \
    "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8000/api/ready', timeout=5).read().decode())"
}
revision() {
  "${K[@]}" exec deploy/studio-api -c api -- python -c \
    "from studio.ops import schema; print(','.join(schema.current()))"
}

echo "== install $TAG"
"${H[@]}" install studio "$CHART" "${VALUES[@]}" --set image.tag="$TAG" --wait --timeout 10m
ready | grep '"status":"ready"'
echo "schema: $(revision)"
"${K[@]}" exec deploy/studio-web -- node -e \
  "fetch('http://127.0.0.1:3000/signup').then(r=>{console.log('sign-up page', r.status); process.exit(r.ok?0:1)})"

if [ -n "$UPGRADE" ]; then
  echo "== upgrade to $UPGRADE (a new migration)"
  "${H[@]}" upgrade studio "$CHART" "${VALUES[@]}" --set image.tag="$UPGRADE" --wait --timeout 10m
  "${K[@]}" logs "job/studio-migrate-2" | grep "Running upgrade"
  ready | grep '"status":"ready"'
  echo "schema: $(revision)"
fi

if [ -n "$FAILING" ]; then
  echo "== upgrade to $FAILING (its migration fails)"
  served=$("${K[@]}" get deploy studio-api -o jsonpath='{.spec.template.spec.containers[0].image}')
  if "${H[@]}" upgrade studio "$CHART" "${VALUES[@]}" --set image.tag="$FAILING" --wait --timeout 5m; then
    echo "the failing upgrade succeeded"; exit 1
  fi
  job=$("${K[@]}" get jobs -o name | grep migrate | sort -V | tail -1)
  "${K[@]}" logs "$job" | grep -E "Running upgrade|Error|error" | tail -4
  now=$("${K[@]}" get deploy studio-api -o jsonpath='{.spec.template.spec.containers[0].image}')
  [ "$now" = "$served" ] || { echo "API image changed to $now after a failed migration"; exit 1; }
  ready | grep '"status":"ready"'
  echo "old version ($served) still serving after the failed migration"
fi
echo "helm smoke ok"
