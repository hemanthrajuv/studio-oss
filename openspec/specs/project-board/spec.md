# project-board Specification

## Purpose

Shows where a film stands and what to do next on its desk, lists every project on the workspace home, and
lays a project's tasks out on a board by stage so work can be moved along.

## Requirements

### Requirement: Project desk
The system SHALL show for each project its current stage (the first stage whose gate has not passed), the next step, the items that are blocked and why, and the ten most recent activity entries.

#### Scenario: Script stage
- **WHEN** a project has passed Gate A and the script has a draft awaiting review
- **THEN** the desk shows Script as the current stage and "Review script draft" as the next step

#### Scenario: Blocked item
- **WHEN** a task in a later stage cannot start because an earlier gate has not passed
- **THEN** the desk lists it as blocked, naming the gate it waits for

### Requirement: Next step is derived, not typed
The system SHALL derive the next step from project state: an open gate whose checklist is ready to approve, an item awaiting review, a "needs a look" flag, the earliest due task, or else the first action of the current stage.

#### Scenario: Needs a look first
- **WHEN** a project has an item marked "needs a look" and an overdue task
- **THEN** the next step names the "needs a look" item

### Requirement: Workspace home
The system SHALL list on the home page every project the person can see, each with its title, current stage, progress through its stages, due date and next step, and a "Needs you" list of the person's tasks and approvals waiting on them.

#### Scenario: Home for a client
- **WHEN** a client opens the home page
- **THEN** only projects they hold a role on are listed, without progress or next step for unshared work

### Requirement: Board by stage
The system SHALL show a project's tasks on a board with one column per stage in the project's stage order, each card showing title, assignee, due date, status and its linked item.

#### Scenario: Open the board
- **WHEN** a producer opens the board of a project with tasks in Script and Generation
- **THEN** each task appears in its stage's column, and empty stages show as empty columns

### Requirement: Move work along
The system SHALL let a person with the permission to edit tasks drag a card to another column or position, saving its new stage and order. A task in a stage whose preceding gate has not passed SHALL show as blocked and SHALL not be set in progress or done.

#### Scenario: Drag to the next stage
- **WHEN** a producer drags a task from Script to Breakdown after Gate B has passed
- **THEN** the task's stage is Breakdown and the move appears in the activity log

#### Scenario: Planned ahead of its gate
- **WHEN** someone drags a task into Generation before the gate of the stage before Generation has passed, then tries to set it in progress
- **THEN** the task sits in Generation marked blocked, and setting it in progress is refused with a message naming that gate

### Requirement: Cards link to their item
The system SHALL let a task card link to one scene, shot, asset or other registered item of the same project, and SHALL open that item when the link is followed.

#### Scenario: Linked shot
- **WHEN** a director opens a card linked to shot 3B
- **THEN** the shot's page opens
