# workflow-templates Specification

## Purpose

Lets an admin define how a film is made as data: an ordered, versioned list of steps, each with its own prompt, model and gate, starting from a built-in film pipeline template or a copilot draft.

## Requirements

### Requirement: Workflow template definition
The system SHALL store a workflow template as an ordered list of steps; each step SHALL name a registered step kind, the prompt it uses (a prompt-library prompt following its live version, or a pinned version), the model it uses, the steps it depends on, and its gate: human, judge (with a rubric and pass score) or none.

#### Scenario: Valid definition saved
- **WHEN** an admin saves a template whose steps use registered step kinds and existing prompts and models
- **THEN** the template is stored and lists its steps in order with their prompt, model and gate

#### Scenario: Unknown step kind or missing input
- **WHEN** a definition names an unregistered step kind, depends on a step that does not exist or comes later, or leaves a required input unconnected
- **THEN** the save is refused with an error naming the step and the problem

#### Scenario: Judge gate without a rubric
- **WHEN** a step has a judge gate but no rubric or pass score
- **THEN** the save is refused

### Requirement: Step kind catalogue
The system SHALL list the step kinds available to workflows, each with its inputs, its output type, whether it can spend money, and the prompt and model kinds it accepts, so templates can only use actions the app already offers.

#### Scenario: Listing step kinds
- **WHEN** an admin opens the step picker
- **THEN** each step kind shows its name, inputs, output and a paid marker when it can spend money

### Requirement: Append-only template versions
The system SHALL save every change to a template as a new version with its author, time and note, keep all earlier versions readable, and never change a version that a run has used.

#### Scenario: Editing a template
- **WHEN** an admin changes the model of one step and saves
- **THEN** a new version is created and the previous version is unchanged and still listed

#### Scenario: Concurrent edit
- **WHEN** an admin saves from a version that is no longer the latest
- **THEN** the save is refused with a conflict and the latest version is shown

### Requirement: Built-in film pipeline template
The system SHALL provide a read-only Film pipeline template in every company that mirrors the standard stages (premise, script, critique rounds, breakdown, cards, references, keyframes) with human gates where the stages have gates.

#### Scenario: New company
- **WHEN** a company is created
- **THEN** the Film pipeline template is available to it without setup

#### Scenario: Built-in cannot be edited
- **WHEN** anyone tries to save a change to the built-in template
- **THEN** the save is refused and the person is offered to clone it

### Requirement: Clone a template
The system SHALL let an admin clone any template version into a new editable template that records which template and version it came from.

#### Scenario: Clone and change a prompt
- **WHEN** an admin clones the Film pipeline and changes the script step's prompt
- **THEN** the clone has its own version 1, records its source, and the built-in template is unchanged

### Requirement: Draft a template with the copilot
The system SHALL let an admin describe a workflow in plain words and receive a drafted definition that passes the same validation as a hand-made one, shown as a proposal that is saved only when the admin saves it.

#### Scenario: Draft from a description
- **WHEN** an admin asks for "a music video workflow with no critique and judge gates on keyframes"
- **THEN** a valid draft definition is shown with its differences from the chosen starting template, and no version is created

#### Scenario: Draft fails validation
- **WHEN** the drafted definition uses an unknown step kind
- **THEN** the draft is retried once with the validation error and, if still invalid, shown with the error and cannot be saved

### Requirement: Managing templates needs permission
The system SHALL let only people holding the workflow-management permission create, edit, clone or archive templates; anyone in the company who may run workflows SHALL be able to read them.

#### Scenario: Artist tries to edit
- **WHEN** a person without the workflow-management permission saves a template through the API
- **THEN** the system answers 403 and nothing is saved

#### Scenario: Another company's template
- **WHEN** a person asks for a template that belongs to another company
- **THEN** the system answers 404
