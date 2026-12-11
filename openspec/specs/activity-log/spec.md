# activity-log Specification

## Purpose

Keeps an append-only record of who changed what in a project and when, including changes made by the
copilot or through the API on someone's behalf, so a producer can follow the history of any item.

## Requirements

### Requirement: Changes are recorded
The system SHALL add an activity entry for every change a person or agent makes to a project's content, stages, gates, tasks, members, shares or budget, naming the actor, how they acted (app, copilot or API token), the verb, the item, a one-line summary and the time.

#### Scenario: Task assigned
- **WHEN** a producer assigns a task to Ana
- **THEN** an entry reads that the producer assigned the task to Ana, with a link to the task

#### Scenario: Agent action
- **WHEN** the copilot drafts a script on Ana's behalf
- **THEN** the entry names Ana as the actor and the copilot as the way she acted

### Requirement: Entries are permanent
The system SHALL never edit or delete activity entries, including when the item they refer to is deleted; such entries SHALL stay readable with the item marked as removed.

#### Scenario: Deleted task
- **WHEN** a task is deleted
- **THEN** earlier entries about it remain and show the task as removed

### Requirement: Read and filter the log
The system SHALL let a person with the permission to view activity read a project's entries newest first, paged, filtered by person, by item and by date range, each entry linking to its item.

#### Scenario: Filter by person
- **WHEN** a producer filters project P's activity to Ana
- **THEN** only entries where Ana is the actor are shown

#### Scenario: Item history
- **WHEN** a producer opens the history of shot 3B
- **THEN** only entries about shot 3B are shown

### Requirement: Guests do not see activity
The system SHALL refuse the activity log to clients.

#### Scenario: Client asks for activity
- **WHEN** a client requests project P's activity
- **THEN** the system refuses with 403
