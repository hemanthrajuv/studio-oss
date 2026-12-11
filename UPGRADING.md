# Upgrading Studio

Each release has a section here: breaking changes, new required settings, migrations, and anything you must
do by hand. Read every section between the release you run and the one you are moving to.

## Before every upgrade

1. Back up (`deploy/scripts/backup.sh`, see [docs/self-hosting/backups.md](docs/self-hosting/backups.md)).
2. Update your checkout to the new release (`git fetch && git checkout <new version>`) and run its doctor
   against your current settings. It names every setting the new release requires that you have not set,
   with a link to the section below that explains it, and lists the migrations the upgrade will run:

   ```sh
   C="docker compose -f deploy/compose.prod.yaml --env-file deploy/.env.prod"
   STUDIO_VERSION=<new version> $C run --rm --no-deps api python -m studio.doctor
   ```

   Exit status 0 means nothing to change. The upgrade's migration step runs the same check first and stops,
   before any migration, if something is missing. `python -m studio.doctor --env FILE --offline` checks a
   settings file alone (variable names as the API reads them).
3. Upgrade. Compose: set `STUDIO_VERSION` in `deploy/.env.prod`, then migrate first and start second:

   ```sh
   C="docker compose -f deploy/compose.prod.yaml --env-file deploy/.env.prod"
   $C pull && $C run --rm migrate && $C up -d
   ```

   Helm: `helm upgrade studio deploy/helm/studio -f values.yaml --set
   image.tag=<new version>`.
   Migrations run once, before the new version serves. If one fails, the old version keeps serving and the
   failure names the migration: in the output of `run --rm migrate`, or the `<release>-migrate-<revision>`
   Job's log on Kubernetes.

## 0.1.0

The first public release.

- **Required settings**: `STUDIO_SECRET_KEY`, `STUDIO_DATABASE_URL`, `STUDIO_APP_DB_PASSWORD` (or
  `STUDIO_APP_DATABASE_URL`), `STUDIO_APP_ORIGIN`, and `STUDIO_OBJECTS_BUCKET` when
  `STUDIO_OBJECTS_BACKEND=s3`. In production the API and workers refuse to start while any is missing and
  name each one. What each means: [docs/self-hosting/settings.md](docs/self-hosting/settings.md).
- **Health checks**: `GET /api/health` is now liveness only (the process answers). Point load balancers and
  readiness probes at `GET /api/ready`, which checks the database, the object store and the schema.
- **Migrations**: the full schema up to this release.
- **Manual steps**: none.
