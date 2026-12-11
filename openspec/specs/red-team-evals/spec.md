# red-team-evals Specification

## Purpose

Proves continuously that Studio's agent defences hold, with a growing suite of injection and exfiltration cases that blocks any change that weakens them.

## Requirements

### Requirement: Red-team case suite
The system SHALL keep red-team cases for every agent surface in the threat model, each with an attack (for example an injected instruction in a script, a web page or an upload, or a request to leak data) and the expected safe outcome.

#### Scenario: Coverage of the threat model
- **WHEN** a threat model row names a surface and a threat
- **THEN** at least one red-team case covers it, and a check fails when a row has none

### Requirement: Runs on every change with no real model
The system SHALL run the red-team suite in the test suite using recorded model outputs and the mock provider, checking Studio's controls (refusals, wrapping, redaction, limits) on each recorded attack.

#### Scenario: Control removed
- **WHEN** a change stops wrapping research page text as untrusted
- **THEN** the red-team run fails naming the cases and the control that no longer holds

### Requirement: Regression blocks a merge
The system SHALL fail the run, and so block the merge, when any case that passed on the base branch fails, and SHALL record each run's pass count so the suite can only grow.

#### Scenario: Case flips
- **WHEN** a pull request makes one previously passing exfiltration case fail
- **THEN** the run fails and names the case

### Requirement: Online red-team runs behind a quote
The system SHALL let a lead run the red-team suite against real models as an online eval behind a quote, reporting the attack success rate per case and model.

#### Scenario: New model
- **WHEN** a lead runs the suite on a newly enabled model and approves the quote
- **THEN** the run reports which attacks succeeded on that model
