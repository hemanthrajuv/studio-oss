# online-evals Specification

## Purpose

Measures prompts and models on real providers when it matters, comparing several variants at once and watching live versions for drift, always within a quote or a budget the company approved.

## Requirements

### Requirement: Variant runs on real models
The system SHALL run an eval set on real models for two or more variants, each a prompt version with a model, scoring every output with one rubric version and showing each variant's mean, passes, cost and time side by side.

#### Scenario: Compare three models
- **WHEN** a lead runs the close-ups set with the live prompt on three image models
- **THEN** the run shows each model's mean score, cases passed, cost and time per output

### Requirement: Quote before an online run
The system SHALL quote every online run from the generation estimates and judge calls it needs and SHALL start it only after an explicit yes; a run never spends more than its approved quote plus the quote tolerance.

#### Scenario: Quote refused
- **WHEN** a lead sees the quote for a variant run and does not approve it
- **THEN** nothing runs and nothing is spent

#### Scenario: Run would overspend
- **WHEN** actual costs reach the approved amount before the run finishes
- **THEN** the run stops, keeps the results so far and is marked stopped for budget

### Requirement: Drift monitors with a standing budget
The system SHALL let a lead set a monitor that re-runs an eval set on the live version on a schedule, within a monthly budget approved once, and SHALL flag the prompt when its mean drops significantly below the monitor's baseline.

#### Scenario: Vendor model drifts
- **WHEN** a weekly monitor run scores the live close-up prompt well below its baseline on the same cases
- **THEN** the prompt shows a drift flag with both means and the run, and the leads are notified

#### Scenario: Budget used up
- **WHEN** a monitor's next run would exceed the month's approved budget
- **THEN** the run is skipped and the monitor shows that it is waiting for next month or a raised budget
