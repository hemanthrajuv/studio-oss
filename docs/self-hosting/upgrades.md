<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# Upgrades

Every release has a section in [UPGRADING.md](../../UPGRADING.md): breaking changes, new required settings,
migrations and manual steps. Read every section between your version and the new one.

## Check before you upgrade

Update your checkout to the new release (`git fetch && git checkout <new version>`), then run the **new**
release's doctor against your **current** settings. The new image knows the settings the new release
requires; the doctor names each one you have not set and links the upgrade note that explains it:

```sh
C="docker compose -f deploy/compose.prod.yaml --env-file deploy/.env.prod"
STUDIO_VERSION=<new version> $C run --rm --no-deps api python -m studio.doctor
```

```text
Studio 0.2.0 doctor
  FIX  missing setting STUDIO_EXAMPLE: ... (required since 0.2.0; see UPGRADING.md#020)
  ok   database reachable
  note the upgrade will run 1 migration(s), once, before the new version serves:
  note   0015_1 ...
  ok   object store: ok
1 thing(s) to fix before upgrading
```

Exit status 0 means nothing to change. `--env FILE --offline` checks a settings file alone, with the
variable names the API reads. On both Compose and Helm the migration step runs the doctor first: a missing
setting stops the upgrade before any migration, and the old version keeps serving.

## Upgrade

Compose: set `STUDIO_VERSION`, then migrate first and start second:

```sh
C="docker compose -f deploy/compose.prod.yaml --env-file deploy/.env.prod"
$C pull && $C run --rm migrate && $C up -d --wait
```

Helm: `helm upgrade studio deploy/helm/studio -n studio -f values.yaml --set image.tag=<new version> --wait`.

Migrations run once, before the new version serves traffic. A new API refuses to start against a database
that is behind it, and says which migrations to run.

## If a migration fails

The old version keeps serving. The failing migration is named in the output of `$C run --rm migrate`
(Compose) or in `kubectl logs job/studio-migrate-<revision>` (Helm). Fix the cause (often disk space or a
conflicting manual change), then run the same upgrade again. To go back instead, set the previous version
and run `$C up -d` (or `helm rollback studio`): Postgres rolls back a failed migration's
changes (UPGRADING.md says so when a release has a step that can't be rolled back).
