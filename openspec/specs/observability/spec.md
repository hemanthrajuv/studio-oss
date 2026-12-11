# observability Specification

## Purpose

Lets a maintainer or self-hoster see why a request or job failed through traces, metrics, logs and error reports, without any data leaving the install unless the operator sends it somewhere.

## Requirements

### Requirement: Off unless configured
The system SHALL send no telemetry, traces, metrics or error reports anywhere unless the operator sets an exporter endpoint or error-report address, and SHALL never contact the project's maintainers by default.

#### Scenario: Default install
- **WHEN** Studio runs with no telemetry settings
- **THEN** it makes no outbound telemetry or error-report connections

### Requirement: Traces across API and jobs
The system SHALL, when an exporter is configured, record a trace for each API request and each job run, carrying the request's trace into the jobs it enqueues, and tag spans with company, project, job kind and outcome but not with personal data or prompt text.

#### Scenario: Request to job
- **WHEN** a person starts a render and it fails in the worker
- **THEN** one trace links the API request span and the worker's job span with the error

#### Scenario: No personal data
- **WHEN** a span is exported for a sign-in request
- **THEN** it contains no email address, password, cookie or session token

### Requirement: Metrics
The system SHALL expose request rate, error rate and latency per route, and queue depth, job duration and failures per job kind and pool, when a metrics exporter is configured.

#### Scenario: Queue backing up
- **WHEN** jobs wait in the render pool
- **THEN** the queue depth metric for the render pool rises

### Requirement: Structured logs
The system SHALL write logs as structured lines with time, level, message, request or job id and trace id, and SHALL redact secrets, tokens and passwords.

#### Scenario: Correlate a log line
- **WHEN** a job logs an error
- **THEN** the line carries the job id and trace id of that run

### Requirement: Error reports
The system SHALL, when an error-report address is configured, send unhandled API and worker errors to a Sentry-compatible collector such as GlitchTip with release version and trace id, scrubbing request bodies, cookies and headers that may hold secrets.

#### Scenario: Unhandled error
- **WHEN** an API route raises an unhandled error
- **THEN** one error report is sent with the release and trace id and without the request body or cookies
