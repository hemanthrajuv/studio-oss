# job-monitor Specification

## Purpose

Shows a maker everything that is running, queued or failed in a project, live, with the real error, so
they can retry or cancel without guessing.

## Requirements

### Requirement: Project job list
The system SHALL list a project's jobs with kind, what they are for (shot, card, asset), who started them, state, progress, quote and cost, filterable by state.

#### Scenario: Filter failed
- **WHEN** a maker filters the monitor by failed
- **THEN** only failed jobs are listed, newest first

### Requirement: Live updates
The system SHALL update the list as jobs start, progress, finish or fail, without a page reload.

#### Scenario: Job finishes
- **WHEN** a running keyframe job succeeds while the monitor is open
- **THEN** its row changes to succeeded and links to its outputs

### Requirement: Real error shown
The system SHALL show a failed job's last error exactly as the worker or provider reported it, with the number of attempts.

#### Scenario: Provider error
- **WHEN** a ComfyUI run fails with "CUDA out of memory"
- **THEN** the row shows "CUDA out of memory" and the attempts made

### Requirement: Retry and cancel
The system SHALL let the person who started a job, or a producer or owner, cancel a queued or running job and retry a failed or cancelled one as a new job with the same inputs, which for a paid run needs a new accepted quote.

#### Scenario: Retry a paid run
- **WHEN** a failed paid keyframe job is retried
- **THEN** a new quote is shown and the new job starts only after it is accepted, linked to the failed one

#### Scenario: Other tenant
- **WHEN** a person asks to retry a job of another company
- **THEN** the system answers 404
