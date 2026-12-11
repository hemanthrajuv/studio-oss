# self-hosting Specification

## Purpose

Lets a self-hoster install, configure, upgrade and back up Studio on one machine or on a Kubernetes cluster from the documentation alone.

## Requirements

### Requirement: One-machine install
The system SHALL provide a production Compose setup that runs the database, API, one worker per pool and the web app from published images, configured only through an environment file, with HTTPS available through an optional bundled reverse proxy.

#### Scenario: Fresh install from the docs
- **WHEN** a self-hoster follows the install guide on a clean Linux machine with Docker
- **THEN** Studio serves the sign-up page and its readiness check reports ready

#### Scenario: Missing required setting
- **WHEN** the secret key or database password is not set
- **THEN** the API refuses to start with a message naming the missing setting

### Requirement: Cluster install
The system SHALL provide a Helm chart that deploys the API, web app and a worker deployment per pool, uses an external Postgres or an optional bundled one, takes secrets from existing Kubernetes secrets, and exposes the app through an ingress.

#### Scenario: Install on a cluster
- **WHEN** the chart is installed with an external database URL and an ingress host
- **THEN** all deployments become ready and the app answers on the ingress host

### Requirement: Migrations run before the new version serves
The system SHALL apply database migrations once, before the new version's API and workers take traffic, on both Compose and Helm, and SHALL refuse to start an API whose code expects a newer schema than the database has.

#### Scenario: Upgrade
- **WHEN** a self-hoster upgrades to a release with a new migration
- **THEN** the migration runs once and the new API starts only after it succeeds

#### Scenario: Failed migration
- **WHEN** a migration fails
- **THEN** the old version keeps serving and the failure is reported with the migration's name

### Requirement: Health and readiness
The system SHALL expose a liveness check and a readiness check that reports not ready while the database, object store or schema version is not usable.

#### Scenario: Database down
- **WHEN** the database is unreachable
- **THEN** readiness reports not ready naming the database and liveness stays healthy

### Requirement: Upgrade notes
The system SHALL ship upgrade notes for every release listing breaking changes, new required settings, migrations and manual steps, and a check command that reports what an install must change before upgrading.

#### Scenario: New required setting
- **WHEN** a release adds a required setting and the self-hoster runs the check command against their environment file
- **THEN** the command names the missing setting and links the upgrade note

### Requirement: Backup and restore
The system SHALL provide documented commands to back up and restore the database and object storage together, and the restore SHALL produce a working install.

#### Scenario: Restore on a new machine
- **WHEN** a backup is restored onto a fresh install
- **THEN** projects, users and media from the backup are present and media URLs work
