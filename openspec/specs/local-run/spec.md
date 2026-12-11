# local-run Specification

## Purpose

Lets a contributor or self-hoster run all of Studio with one command and explore it with sample data that contains no private media.

## Requirements

### Requirement: One-command start
The system SHALL start the database, API, worker and web app with one documented command.

#### Scenario: Fresh machine with Docker
- **WHEN** a person with Docker runs the documented command in a fresh clone
- **THEN** the web app is reachable and they can sign up

### Requirement: Schema kept current
The system SHALL bring the database schema up to date automatically when it starts.

#### Scenario: New migration
- **WHEN** the app starts against a database one migration behind
- **THEN** the migration is applied before the API accepts requests

### Requirement: Sample data
The system SHALL offer a seed command that creates a demo account and one sample project with no private or unlicensed media.

#### Scenario: Seed
- **WHEN** the seed command runs on an empty database
- **THEN** a demo account and sample project exist, and running it again changes nothing

### Requirement: Health check
The system SHALL expose a health endpoint that reports whether the database and object store are reachable.

#### Scenario: Database down
- **WHEN** the database is unreachable
- **THEN** the health endpoint reports unhealthy with the failing part named
