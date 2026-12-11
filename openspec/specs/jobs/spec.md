# jobs Specification

## Purpose

Runs long work (model calls, generation, renders) in the background so that it survives restarts, can be retried or cancelled, and reports live progress.

## Requirements

### Requirement: Durable jobs
The system SHALL store each background job with its kind, owner, project, inputs, state and result, so that queued and running work survives a restart of the app or a worker.

#### Scenario: Restart while queued
- **WHEN** the app restarts while a job is queued
- **THEN** the job runs after the restart without being submitted again

#### Scenario: Worker dies mid-run
- **WHEN** a worker stops while running a job and its lease expires
- **THEN** the job is picked up again by another worker

### Requirement: Job states
The system SHALL move each job through queued, running, succeeded, failed or cancelled, and record when each state began.

#### Scenario: Successful job
- **WHEN** a job's work completes
- **THEN** the job is succeeded and its result is stored

### Requirement: Retries with backoff
The system SHALL retry a failed job up to its retry limit, waiting longer between each attempt, and then mark it failed with the real error message.

#### Scenario: Transient failure
- **WHEN** a job fails once and succeeds on the second attempt
- **THEN** the job ends succeeded and records two attempts

#### Scenario: Permanent failure
- **WHEN** a job fails on every attempt
- **THEN** the job ends failed and shows the last error

### Requirement: Separate worker pools
The system SHALL run jobs in pools by kind (language model, generation, render) so that a slow pool never blocks another.

#### Scenario: Busy generation pool
- **WHEN** every generation worker is busy
- **THEN** language-model jobs still start

### Requirement: Cancel a job
The system SHALL let the job's owner cancel a queued or running job.

#### Scenario: Cancel queued job
- **WHEN** the owner cancels a queued job
- **THEN** it never runs and is marked cancelled

### Requirement: Live progress
The system SHALL stream a job's progress messages and state changes to a signed-in viewer of that job as they happen.

#### Scenario: Watching a job
- **WHEN** a person opens a running job's progress stream
- **THEN** they receive each progress message and the final state without polling

#### Scenario: Watching another tenant's job
- **WHEN** a person opens the stream for a job of another company
- **THEN** the system answers 404
