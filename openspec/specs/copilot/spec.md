# copilot Specification

## Purpose

Gives every signed-in member an assistant beside any page that knows the project and the page, answers questions, and carries out steps only after the person confirms, with no powers beyond the person's own.

## Requirements

### Requirement: Knows the page and project
The system SHALL open the copilot on any page of the app with the current page and project as context, shown at the top of the panel, and SHALL answer from the same data that page and the project desk show.

#### Scenario: What is next on the board
- **WHEN** a producer on the board of THE COUNT asks "what's next?"
- **THEN** the answer names the waiting items of THE COUNT (for example, takes to review and a pending sign-off) and links to them

#### Scenario: Context shown
- **WHEN** the copilot panel is open on a trace page
- **THEN** the panel shows which page and project it is looking at and which model answers

### Requirement: Answers never change anything
The system SHALL let the copilot read data to answer a question without changing any data; any change it wants to make is only proposed.

#### Scenario: Question only
- **WHEN** a person asks "why was this take rejected?"
- **THEN** the copilot answers from the take's flag and trace and no record is created or changed except the conversation itself

### Requirement: Act only after confirmation
The system SHALL show every change the copilot wants to make as an action card stating in plain words what will happen, on which item, with which inputs, and SHALL perform it only when the person confirms that card; a dismissed card does nothing.

#### Scenario: Confirm an action
- **WHEN** a person asks the copilot to move shot 12B's task to "In review" and confirms the card
- **THEN** the task moves exactly as the board button would move it, and the conversation shows the result

#### Scenario: Dismiss
- **WHEN** the person dismisses the card
- **THEN** nothing changes

### Requirement: Spending needs a quote
The system SHALL attach the quote to any action that would start paid generation or GPU work, and SHALL treat confirming that card as the explicit yes for that quote only.

#### Scenario: Generate a keyframe
- **WHEN** a person asks the copilot to render the final keyframe for shot 12B
- **THEN** the card shows the model, the price and the GPU time from the quote, and nothing runs until the person confirms

#### Scenario: Price changed
- **WHEN** the quote expires or changes before confirmation
- **THEN** the card asks for confirmation of the new quote instead of running

### Requirement: No more than the signed-in person
The system SHALL perform copilot actions as the signed-in person through the same public API operations the app's buttons use, so permissions, gates and caps apply unchanged, and SHALL show a refused action with its reason.

#### Scenario: Artist asks for approval
- **WHEN** an artist asks the copilot to approve a take and confirms
- **THEN** the action is refused with the missing permission named, exactly as the API refuses the artist

#### Scenario: Gate closed
- **WHEN** a person confirms animating a keyframe that waits for the director's sign-off
- **THEN** the card shows that the keyframe is waiting for the director and nothing is created

### Requirement: Every action is traced
The system SHALL record every confirmed copilot action with the person, the conversation, the operation, its inputs and its result, and SHALL show it in the activity log as done by the person via the copilot.

#### Scenario: Activity log entry
- **WHEN** a copilot action moves a task
- **THEN** the activity log shows the person's name, "via copilot", and the move

### Requirement: Cites craft-pack entries
The system SHALL name the craft-pack entries an answer relies on for craft advice and link each to its entry page; an answer never cites an entry that does not exist.

#### Scenario: Why a suggestion
- **WHEN** a person asks why the copilot suggested naming the gaze target
- **THEN** the answer names the pack entry it used and the link opens that entry with its source

### Requirement: Not for guests
The system SHALL not offer the copilot to clients or review-link guests.

#### Scenario: Client signs in
- **WHEN** a client member opens a shared take
- **THEN** no copilot button is shown and the copilot API refuses them with 403
