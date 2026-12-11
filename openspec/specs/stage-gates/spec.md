# stage-gates Specification

## Purpose

Makes each stage end at a gate that a named person approves against a checklist, records that approval,
keeps later stages closed until it is given, and flags a passed gate when what it approved changes.

## Requirements

### Requirement: Each stage names its approver
The system SHALL give every stage that has a gate an approver, either a role or one named member. Only the approver, or an owner, SHALL pass that gate. In a solo workspace the owner SHALL be every gate's approver.

#### Scenario: Named director
- **WHEN** Gate B names Daniel as approver and a producer tries to pass it
- **THEN** the request is refused with 403 naming Daniel as the approver

#### Scenario: Role approver
- **WHEN** Gate A's approver is the director role
- **THEN** any member whose effective role on the project is director can pass it

### Requirement: Gate checklist
The system SHALL show each gate's checklist and let anyone with the permission to edit content tick or untick its boxes, recording who ticked each box and when.

#### Scenario: Tick a box
- **WHEN** a writer ticks "Plant/payoff ledger written and balanced" on Gate B
- **THEN** the box shows ticked with the writer's name and time

### Requirement: Gate requirements
The system SHALL refuse to pass a gate while a requirement of its stage is unmet (for example, the stage's main item has no approved version), naming each unmet requirement.

#### Scenario: No approved premise
- **WHEN** the approver tries to pass Gate A before any premise version is approved
- **THEN** the request is refused and the message says the premise needs an approved version

### Requirement: Pass a gate
The system SHALL record a gate pass with the approver, the time, the state of every checklist box and the versions of the stage's items it approved. Passing with unticked boxes SHALL require an explicit "approve anyway" and a reason, both recorded.

#### Scenario: Complete checklist
- **WHEN** the approver passes Gate A with every box ticked
- **THEN** the gate shows passed with their name, the time and the approved premise version

#### Scenario: Approve anyway
- **WHEN** the approver passes Gate B with two boxes unticked, choosing "approve anyway" with the reason "client deadline"
- **THEN** the pass is recorded with the two open boxes and the reason, and the gate shows passed with an "anyway" mark

#### Scenario: Open boxes without approve anyway
- **WHEN** the approver passes a gate with an unticked box and no "approve anyway"
- **THEN** the request is refused with 409 listing the open boxes

### Requirement: Later stages wait for the gate
The system SHALL refuse work that belongs to a stage while the gate of the nearest earlier gated stage in the project has not passed, naming that gate. Stages removed from the project SHALL be skipped.

#### Scenario: Script before Gate A
- **WHEN** someone asks for a script draft before Gate A has passed
- **THEN** the request is refused with 409 naming Gate A

#### Scenario: Removed stage skipped
- **WHEN** a music video project without a Script stage passes its Treatment gate
- **THEN** work in the stage after Treatment is allowed

### Requirement: Needs a look after upstream change
The system SHALL mark a passed gate "needs a look" when an item version it approved is no longer the item's approved version, and SHALL keep the earlier pass on record. Passing the gate again SHALL clear the mark.

#### Scenario: Premise re-approved
- **WHEN** a new premise version is approved after Gate A passed on version 2
- **THEN** Gate A shows "needs a look", stages after it stay open, and the desk lists the gate as the next step

### Requirement: Reopen a gate
The system SHALL let the approver or an owner reopen a passed gate with a reason, which closes the stages that waited for it to new work without deleting anything made in them.

#### Scenario: Reopen Gate B
- **WHEN** the director reopens Gate B with the reason "ending changes"
- **THEN** new breakdown work is refused until Gate B passes again, and the existing breakdown is kept
