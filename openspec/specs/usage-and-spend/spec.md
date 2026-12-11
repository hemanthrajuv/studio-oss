# usage-and-spend Specification

## Purpose

Records what every model call and paid run cost, and who, which project and which model caused it, so an
owner can see and export spend by person, project and model.

## Requirements

### Requirement: Every spend is recorded with who caused it
The system SHALL record a usage entry for every language-model call and every generation or render run that reports a cost or GPU time, naming the workspace, project, person who started it, source kind, provider, model, cost in US dollars, GPU seconds and time.

#### Scenario: Model call by a job
- **WHEN** a job started by Ana makes a model call on project P costing $0.04
- **THEN** a usage entry records Ana, P, the model, $0.04 and the time

#### Scenario: Failed call still counted
- **WHEN** a model call fails after the provider charged for it
- **THEN** its usage entry is recorded with the charged cost and marked as failed

### Requirement: Usage entries are never edited
The system SHALL keep usage entries append-only; a correction SHALL be a new entry with a negative amount that names the entry it corrects.

#### Scenario: Refund from a provider
- **WHEN** a provider refunds a run
- **THEN** a new negative entry is added and the original entry is unchanged

### Requirement: Spend report
The system SHALL let a person with the permission to view all spend see total cost and GPU hours for a date range, grouped by person, project or model, with the entries behind each total.

#### Scenario: Group by person
- **WHEN** an owner opens the spend report for last month grouped by person
- **THEN** each member's total cost and GPU hours is listed, and the totals add up to the workspace total

#### Scenario: Solo report
- **WHEN** a solo maker opens their spend report
- **THEN** it is grouped by project or model and has no by-person grouping

### Requirement: Own spend
The system SHALL let every member who is not a client see their own usage, and no one else's unless they hold the permission to view all spend.

#### Scenario: Artist checks own spend
- **WHEN** an artist opens their usage
- **THEN** they see only entries they caused

#### Scenario: Artist asks for the team report
- **WHEN** an artist requests the workspace spend report
- **THEN** the system refuses with 403

### Requirement: Export as CSV
The system SHALL export the entries of a spend report, with the same filters, as a CSV file with one row per entry and a header row.

#### Scenario: Export
- **WHEN** an owner exports last month's spend for project P
- **THEN** a CSV downloads with columns time, person, project, source, provider, model, cost_usd, gpu_seconds, ok, ref, and only P's entries
