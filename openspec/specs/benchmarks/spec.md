# benchmarks Specification

## Purpose

Shows visitors, with published raw numbers and method, whether the same model scores higher when driven through Studio's pipeline than with a plain prompt.

## Requirements

### Requirement: Benchmarks verified before use
The system SHALL keep a benchmark register naming each benchmark's exact version, source, licence, scorer and the date it was checked, and SHALL refuse to run a benchmark whose entry is unchecked.

#### Scenario: Unchecked benchmark
- **WHEN** someone runs a benchmark whose register entry has no checked date
- **THEN** the run is refused with a message to verify the name, version and licence first

### Requirement: Paired lift runs
The system SHALL run each benchmark item twice with the same model, seed and settings: once with the benchmark's plain prompt and once through the Studio pipeline (library prompt, presets and rubric retry), and score both with the benchmark's own scorer.

#### Scenario: Paired item
- **WHEN** a benchmark run finishes for one model
- **THEN** every item has a plain score and a Studio score made with the same model, seed and settings

### Requirement: Quote before a benchmark run
The system SHALL estimate a benchmark run's cost and GPU time before it starts and run only with an explicit yes.

#### Scenario: No yes
- **WHEN** a run is started without confirming the estimate
- **THEN** nothing is generated

### Requirement: Published results
The system SHALL publish for each run the raw per-item scores, the totals with confidence intervals, the method, model and benchmark versions, Studio version, prompts used, number of retries, and the cost, so anyone can check or repeat it.

#### Scenario: Results page
- **WHEN** a run's results are published
- **THEN** the results folder holds the raw scores and the method, and the docs page shows lift with intervals and links to the raw files

#### Scenario: No lift
- **WHEN** Studio scores lower than the plain prompt
- **THEN** the result is published the same way and not hidden

### Requirement: Harness tested without real models
The system SHALL test the benchmark harness with the mock provider and a small fixture benchmark, so continuous integration never calls a real model.

#### Scenario: CI run
- **WHEN** the test suite runs the harness
- **THEN** it completes on the fixture benchmark with the mock provider and makes no network call
