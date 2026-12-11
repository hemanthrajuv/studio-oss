# tasks Specification

## Purpose

Lets a producer give a piece of work to a person with a date and a link to what it is about, tells that
person, and gives everyone one list of what is waiting on them, which for a solo maker is a plain to-do list.

## Requirements

### Requirement: Task fields
The system SHALL let a person with the permission to edit tasks create a task in a project with a title, a stage, and optionally notes, an assignee, a due date and a linked item. Every task SHALL have a status of to do, in progress, in review or done.

#### Scenario: Create a task
- **WHEN** a producer creates "Lock Mira's face" in Pre-production, due 14 Dec, linked to the character Mira
- **THEN** the task appears on the board in Pre-production with status to do

#### Scenario: Link to another project's item
- **WHEN** someone links a task to an item that belongs to a different project
- **THEN** the request is refused with 422

### Requirement: Assign a task
The system SHALL let a person with the permission to assign tasks set or change a task's assignee to a member who can view the project, and SHALL refuse an assignee who cannot.

#### Scenario: Assign to an artist
- **WHEN** a producer assigns a task to Ana, an artist in the workspace
- **THEN** Ana is the assignee and the change is in the activity log

#### Scenario: Assign to an outsider
- **WHEN** a producer assigns a task to a client who has no role on the project
- **THEN** the request is refused with 422

### Requirement: Assignee is notified
The system SHALL notify a new assignee in the app, and by email unless they turned task emails off, when a task is assigned to them by someone else, naming the task, project, due date and who assigned it.

#### Scenario: Notification
- **WHEN** a producer assigns a task to Ana
- **THEN** Ana sees an unread notification linking to the task and an email is queued to her

#### Scenario: Self-assignment
- **WHEN** Ana assigns a task to herself
- **THEN** no notification or email is sent

### Requirement: Status changes
The system SHALL let the assignee or anyone with the permission to edit tasks change a task's status, recording when it was done.

#### Scenario: Artist finishes own task
- **WHEN** Ana, an artist, marks her assigned task done
- **THEN** its status is done with the time, and the producer who assigned it is notified

### Requirement: My tasks
The system SHALL list for a person every task assigned to them that is not done, across all projects of the active workspace, sorted by due date with undated tasks last, together with gates waiting for their approval.

#### Scenario: Across films
- **WHEN** Ana has tasks in three projects
- **THEN** My tasks shows all of them in one list, earliest due first, each naming its project

#### Scenario: Solo to-do list
- **WHEN** a solo maker adds tasks without assignees
- **THEN** the tasks are theirs, appear in My tasks sorted by date, and no assignee field is shown

### Requirement: Notifications list
The system SHALL keep a per-person list of notifications with unread state, which the person can open and mark read.

#### Scenario: Mark read
- **WHEN** Ana opens a notification
- **THEN** it is marked read and the unread count goes down by one
