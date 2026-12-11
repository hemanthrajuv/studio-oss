# premise Specification

## Purpose

Turns a loose idea or a finished script into a clear, approved premise (Gate A), with loglines brainstormed
along the way, every version kept, and the maker's notes driving each revision.

## Requirements

### Requirement: Start from an idea or a script
The system SHALL let a person with the permission to edit content start a project's writing once, from either a loose idea or a pasted script, with an optional standing brief. Empty text SHALL be refused. A pasted script SHALL become script version 1, made by that person.

#### Scenario: Start from an idea
- **WHEN** a maker starts with the idea "A night guard counts the cars that never come back"
- **THEN** the idea is kept, the premise and script stages are ready, and the next step is "Write the premise"

#### Scenario: Start from a script
- **WHEN** a maker pastes a finished screenplay
- **THEN** script version 1 holds it, marked as theirs and as pasted, and the next step is "Draw the premise out of the script"

#### Scenario: Started twice
- **WHEN** someone tries to start a project's writing a second time
- **THEN** the request is refused and nothing is overwritten

### Requirement: Standing brief
The system SHALL keep a per-project standing brief that a person with the permission to edit content can change at any time, and SHALL include the current brief in every writing prompt of that project.

#### Scenario: Brief used
- **WHEN** the brief says "Set in Bengaluru, English dialogue, no voiceover"
- **THEN** the next premise, script and critique prompts contain that brief

### Requirement: Premise drafted in the house shape
The system SHALL draft a premise page with these sections in order: the one-sentence ache, send test, logline, the irony engine, the bookend, the clip, the people (want vs need, ghost → wound → lie), shape, format and feel, and choices I made. From a script it SHALL describe the film that is there and list what the script does not yet support under choices.

#### Scenario: Premise from an idea
- **WHEN** a maker asks for a premise from their idea
- **THEN** a new premise version appears with all ten sections, marked as written by the model, with the model and brief that made it

#### Scenario: Premise drawn from a script
- **WHEN** the project started from a pasted script and the maker asks for a premise
- **THEN** the premise describes that script's film and its "Choices I made" names gaps the script leaves

### Requirement: Notes drive the next version
The system SHALL let a person pin notes to a premise version and ask for a revision, which SHALL address every open note on that version, rewrite the whole page keeping what works, and mark those notes done by the new version. With no notes it SHALL improve the version where it is weakest.

#### Scenario: Revise with notes
- **WHEN** the maker pins "the ache is about grief, not guilt" to version 2 and asks for a revision
- **THEN** version 3 is created, its lineage names version 2 and the note, and the note shows as done by version 3

### Requirement: Hand edits are versions
The system SHALL save a person's edit of a premise as a new version marked as theirs; no version SHALL ever be overwritten.

#### Scenario: Hand edit
- **WHEN** a writer edits the logline line of version 3 and saves
- **THEN** version 4 is created by the writer and version 3 is unchanged

### Requirement: Approve a premise version
The system SHALL let a person with the permission to approve approve one specific premise version, recording who and when; approving another version later SHALL replace the approval and keep the earlier record. In a solo workspace, approving with a complete Gate A checklist SHALL also pass Gate A.

#### Scenario: Approve
- **WHEN** the director approves premise version 3
- **THEN** version 3 is the approved premise and Gate A's requirement "the premise has an approved version" is met

#### Scenario: Solo approve and pass
- **WHEN** a solo maker with every Gate A box ticked approves premise version 2
- **THEN** version 2 is approved and Gate A is passed in one action

### Requirement: Writing runs are quoted first
The system SHALL show an estimated cost for every model run of the premise and script stages (premise, loglines, draft, revision, critique) before it starts, and SHALL start the run only with a cost ceiling the person accepted; if the estimate has risen above that ceiling the run SHALL be refused. Runs on an included plan SHALL show as included.

#### Scenario: Accepted estimate
- **WHEN** a writer sees "Critique · about $0.09" and presses it
- **THEN** the run starts with $0.09 as its ceiling and its actual cost is recorded against the writer

#### Scenario: No ceiling sent
- **WHEN** an API caller asks for a paid critique without a cost ceiling
- **THEN** the request is refused with 422 and the response carries the estimate

### Requirement: Logline brainstorm
The system SHALL let a person generate several loglines from the current premise or idea, add their own, edit, vote on, keep or cut any of them, and choose one as the film's logline. Every logline SHALL keep its history and SHALL show whether the model or a person wrote it.

#### Scenario: Generate loglines
- **WHEN** a writer asks for five loglines
- **THEN** five new cards appear marked as model suggestions, each with the model that wrote it

#### Scenario: Choose one
- **WHEN** the writer chooses a logline
- **THEN** it is the chosen logline, the next premise draft or revision uses it, and its history shows who chose it and when

#### Scenario: Edited suggestion
- **WHEN** a writer edits the text of a model suggestion
- **THEN** the card shows the writer as the latest author and its history keeps the model's original text
