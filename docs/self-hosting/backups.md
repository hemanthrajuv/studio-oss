<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# Backups

Back up the database and the media together; a database without its media (or the reverse) is not a
working install.

## Back up (Compose)

```sh
deploy/scripts/backup.sh /backups
# backup ok: /backups/studio-20270101T020000Z
```

The folder holds `db.dump` (`pg_dump`, custom format), `objects.tar.gz` (the media volume), `backup.txt`
(date, schema revision) and `SHA256SUMS`. It is safe while Studio runs: the database is dumped first, so
every file it mentions is already stored when the media are copied. Run it from cron and copy the folder
off the machine:

```cron
15 3 * * * cd /opt/studio && deploy/scripts/backup.sh /backups && rsync -a /backups/ backup-host:studio/
```

Keep `deploy/.env.prod` (above all `STUDIO_SECRET_KEY`) with your backups, somewhere private: provider keys
in the database are encrypted with it.

With `STUDIO_OBJECTS_BACKEND=s3` the media stay in your bucket and the script saves the database only. Turn
on the bucket's versioning or replication, or copy it on the same schedule (for example
`rclone sync s3:my-studio-media /backups/media`).

## Restore

On a new machine (or after `down -v`), with the same `STUDIO_SECRET_KEY` in `deploy/.env.prod`:

```sh
deploy/scripts/restore.sh /backups/studio-20270101T020000Z
```

It checks the checksums, starts Postgres, refuses to overwrite a database that already has tables (`FORCE=1`
to replace one), restores the database, migrates it to the release you run (a backup from an older
release is upgraded), restores the media, and starts Studio. Database passwords may differ from the old
install's.

## Helm

Back up the database with your database's own tooling (CloudNativePG's `Backup` resource, or `pg_dump`) and
the bucket with your provider's versioning or replication. To restore, `pg_restore` into an empty database,
then install or upgrade the chart: the migration Job brings the schema to the chart's release.

## Checked in CI

`deploy/scripts/smoke-backup.sh` seeds a user, a project and an image, backs up, deletes every volume,
restores into a fresh stack, signs in, and checks that the project is there and its media link serves the
same bytes.
