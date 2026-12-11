<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# Install on Kubernetes (Helm)

The chart is in `deploy/helm/studio`. It runs the API, the web app, one Deployment per worker pool, a
migration Job before every install and upgrade, an Ingress, and optionally a CloudNativePG database and the
Blender sandbox. Kubernetes 1.28 or newer, Helm 3.

## 1. A database

Either bring your own Postgres 16 or 17 (managed or not), or set `postgres.bundled=true` to create a
[CloudNativePG](https://cloudnative-pg.io) cluster. The bundled option needs the CloudNativePG operator in
the cluster first: follow the
[CloudNativePG installation guide](https://cloudnative-pg.io/documentation/current/installation_upgrade/).

The database role Studio connects as must be able to create a role (the migrations create the
row-level-security role `studio_app`). The bundled cluster grants that.

## 2. A secret

Secrets never go in values. Create one Secret:

```sh
kubectl create namespace studio
kubectl -n studio create secret generic studio \
  --from-literal=secret-key="$(openssl rand -hex 32)" \
  --from-literal=app-db-password="$(openssl rand -hex 32)" \
  --from-literal=database-url='postgresql+psycopg://studio:<password>@<host>:5432/studio'
```

Leave out `database-url` with `postgres.bundled=true`. Optional keys: `anthropic-api-key`, `sentry-dsn`,
`aws-access-key-id`, `aws-secret-access-key`, `smtp-url`.

## 3. Values

A minimal `values.yaml`:

```yaml
existingSecret: studio
publicUrl: https://studio.example.org
ingress:
  className: nginx
  host: studio.example.org
  tls: [{secretName: studio-tls, hosts: [studio.example.org]}]
objects:
  backend: s3
  bucket: my-studio-media
  region: eu-west-1
```

Media: on a cluster use an S3-compatible bucket. `objects.backend=local` uses one volume shared by the API
and every worker, which needs a `ReadWriteMany` storage class once pods run on more than one node.
Every value is described in `deploy/helm/studio/values.yaml`.

## 4. Install

```sh
helm install studio deploy/helm/studio -n studio -f values.yaml --wait --timeout 10m
```

The migration Job runs first; the API and workers wait for the schema before starting. Readiness probes use
`/api/ready` and liveness probes `/api/health`, so a database outage marks pods not ready without restarting
them.

## Upgrades

```sh
helm upgrade studio deploy/helm/studio -n studio -f values.yaml --set image.tag=<new version> --wait
```

The migration Job (`studio-migrate-<revision>`) runs before any pod changes: the new release's doctor first
(a missing required value or Secret key stops it there), then the migrations. If it fails, `helm upgrade`
stops, the old pods keep serving, and `kubectl -n studio logs job/studio-migrate-<revision>` names the
failing migration.

## The Blender sandbox

`blenderSandbox.enabled=true` adds the sandbox Deployment, a jobs volume it shares with the render worker,
and a NetworkPolicy that denies it all traffic. It needs a `ReadWriteMany` volume (or both pods on one node)
and a network plugin that enforces NetworkPolicy. Without it, Blender renders are refused and everything
else works.

## Checked in CI

`.github/workflows/self-hosting.yml` installs the chart on kind, waits for readiness, upgrades to a release
with a new migration, and upgrades to one whose migration fails (the old version must keep serving):
`deploy/scripts/smoke-helm.sh`. The bundled CloudNativePG option is linted there but not installed.
