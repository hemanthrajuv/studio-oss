# budgets Specification

## Purpose

Lets a producer plan credits and GPU hours for a project and its stages, see them against what was really
spent, and be warned before the plan runs out.

## Requirements

### Requirement: Set a budget
The system SHALL let a person with the permission to edit budgets set a project budget and optional per-stage budgets, each as credits in US dollars and GPU hours, either of which may be left empty. Every change SHALL be kept with who made it and when.

#### Scenario: Project and stage budgets
- **WHEN** a producer sets $400 and 20 GPU hours for project P and $250 for its Generation stage
- **THEN** both budgets are shown, with the producer's name and time

#### Scenario: Budget changed
- **WHEN** the producer raises P's budget to $500
- **THEN** $500 is the current budget and the earlier $400 stays in the budget's history

### Requirement: Planned against spent
The system SHALL show, for the project and each budgeted stage, planned credits and GPU hours, actual spend from the usage ledger, the remaining amount and the percent used.

#### Scenario: Spend by stage
- **WHEN** $180 of model and generation spend was recorded against P's Generation stage
- **THEN** the Generation row shows $180 of $250 spent, $70 left and 72%

#### Scenario: Unattributed spend
- **WHEN** a usage entry for P has no stage
- **THEN** it counts toward P's total and shows in an "Other" row

### Requirement: Warning at 80 percent and at the limit
The system SHALL warn when a budget's credits or GPU hours reach 80% and again at 100%: a notification to the project's producers and owners (once per threshold per budget) and a warning on the project desk while the threshold is crossed.

#### Scenario: Crossing 80 percent
- **WHEN** a recorded run takes P from 78% to 82% of its credits
- **THEN** producers and owners of P get one notification and the desk shows an 80% warning

#### Scenario: No repeat
- **WHEN** another run takes P from 82% to 85%
- **THEN** no new notification is sent

### Requirement: Remaining budget available to other features
The system SHALL answer, for a project and optional stage, the remaining credits and GPU hours and whether a given amount would exceed them, so features that quote a run can show it before asking for a yes.

#### Scenario: Quote would exceed
- **WHEN** a feature asks whether a $90 run fits P's Generation stage with $70 left
- **THEN** the answer says it would exceed the stage budget by $20

### Requirement: Who sees budgets
The system SHALL show budgets to owners, producers and directors, and to a solo maker, and SHALL refuse them to other roles.

#### Scenario: Artist asks for the budget
- **WHEN** an artist requests P's budget
- **THEN** the system refuses with 403
