# offline-evals Specification

## Purpose

Catches quality regressions before they merge by replaying the library's shipped eval sets through Studio's real prompt, parsing and scoring code with recorded model outputs, at no cost and with no real model call.

## Requirements

### Requirement: Replay shipped eval sets with recordings
The system SHALL run every shipped eval set against the live library version of its prompt with one command, using recorded model outputs and judge scores in place of real model calls, and SHALL produce per case and per criterion scores, means and passes.

#### Scenario: Run in CI
- **WHEN** the test suite runs the offline evals with no model credentials
- **THEN** every shipped eval set is scored from its recordings and no real model or paid provider is called

### Requirement: Regression against a baseline
The system SHALL compare each live library version's offline result with the baseline recorded for it and SHALL fail when the mean score drops by more than the set's tolerance or any previously passing critical case fails.

#### Scenario: Parser change breaks scoring
- **WHEN** a code change makes the critique parser drop a field and the scores fall below the baseline
- **THEN** the offline eval fails naming the eval set, the prompt version, the old and new means and the cases that changed

#### Scenario: No change
- **WHEN** nothing that affects the outputs changed
- **THEN** every set matches its baseline and the run passes

### Requirement: Missing recording fails loudly
The system SHALL fail the offline run when a case has no recording for the prompt version, model and inputs being run, naming the case and the command that records it.

#### Scenario: New library version without recordings
- **WHEN** a pull request publishes prompt v8 but adds no recordings for it
- **THEN** the offline eval fails naming v8, the eval set and the record command

### Requirement: Recording is quoted and explicit
The system SHALL refresh recordings only through an explicit record command that prints a quote for the real model and generation calls it will make and runs only after a yes, writing recordings and new baselines as reviewable files.

#### Scenario: Record a new version
- **WHEN** a maintainer runs the record command for v8 and answers yes to the quote
- **THEN** recordings and a new baseline for v8 are written as text files for the pull request, and the offline run then passes or fails on them
