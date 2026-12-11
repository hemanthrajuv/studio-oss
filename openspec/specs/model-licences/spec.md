# model-licences Specification

## Purpose

Records what each model's licence allows and warns before a model is used on work its licence does not
fit, such as a research-only model on client work.

## Requirements

### Requirement: Licence facts per model
The system SHALL keep for each model: commercial use allowed, research-only, territories where use or display of outputs is barred, required credit line, a source link and the date it was checked, editable by people with model rights.

#### Scenario: Edit licence facts
- **WHEN** an owner marks a model research-only with a source link
- **THEN** the catalogue shows the model as research-only with the link and the check date

### Requirement: Project intended use
The system SHALL record each project's intended use (private, commercial or client) and release territories, defaulting to private for a solo workspace.

#### Scenario: Default
- **WHEN** a solo maker creates a project
- **THEN** its intended use is private and no licence warning appears for research-only models

### Requirement: Licence warnings
The system SHALL warn when a model is chosen for, or quoted in, a project whose intended use or territories its licence does not allow, and SHALL require the person to acknowledge the warning before the run, recording the acknowledgement in the run's lineage.

#### Scenario: Research-only on client work
- **WHEN** a producer quotes a keyframe run with a research-only model in a client project
- **THEN** the quote shows the licence warning and the run starts only after the warning is acknowledged

#### Scenario: Barred territory
- **WHEN** a project's release territories include a territory the model's licence bars
- **THEN** the warning names the territory

### Requirement: Credit lines collected
The system SHALL list the credit lines required by every model used in a project's outputs.

#### Scenario: Credits
- **WHEN** a project used two models that require credit lines
- **THEN** the project's credits list shows both lines
