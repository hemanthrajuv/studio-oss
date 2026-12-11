# critique Specification

## Purpose

Gives a writer a critique of a script version that finds what is emotionally false and every question a
cold viewer is left with, ties each note to the exact line it is about, and scores the draft against the
story rubric.

## Requirements

### Requirement: Critique of a script version
The system SHALL critique one script version on request, producing in order: what's working, what's emotionally false (quoted, why, a better alternative), Gate B ledgers (invariants, plant/payoff, timeline, conveniences, fresh-mind audit), hook / coherence / payoff verdicts with the smallest fix for each, gaps a viewer is left with, flat-script diagnostics, and a numbered summary of what needs fixing.

#### Scenario: Critique draft 3
- **WHEN** a writer asks for a critique of draft 3
- **THEN** a critique with every section is attached to draft 3, takes the next round number, and records the model and brief that made it

#### Scenario: Second critique of the same draft
- **WHEN** a writer asks for another critique of draft 3
- **THEN** a new critique is attached and the first one stays on record

### Requirement: Notes cite their line
The system SHALL give every critique note the exact quoted text it is about, and SHALL locate that quote in the script version to link the note to its lines. A note whose quote cannot be found SHALL be kept and marked as not located.

#### Scenario: Located note
- **WHEN** a note quotes "She doesn't look up." and that line is in the script
- **THEN** the note is shown beside that line and clicking it scrolls to the line

#### Scenario: Quote not found
- **WHEN** a note's quote does not appear in the script
- **THEN** the note is listed under "not located" with its quote and is not attached to any line

### Requirement: Gaps a viewer is left with
The system SHALL list every question a cold viewer would be left asking, each with where it arises, whether it is open on purpose (and what the openness does) or a gap, and for a gap the smallest on-screen fill written out. Questions kept as open-on-purpose facts SHALL stay open.

#### Scenario: Gap with a fill
- **WHEN** the critique finds "how does he know her name?" is unintended
- **THEN** the gaps table marks it as a gap with a written fill such as one insert or one line, and where it goes

#### Scenario: Open fact respected
- **WHEN** "What was in the letter?" is kept as an open-on-purpose fact
- **THEN** the critique marks that question open on purpose and offers no fill

### Requirement: Keep a gap open on purpose
The system SHALL let a writer turn a question from the gaps table into an open-on-purpose story fact in one action.

#### Scenario: Keep open
- **WHEN** a writer chooses "keep open on purpose" on a gap question
- **THEN** a kept open fact with that question exists, and later drafts and critiques leave it open

### Requirement: Scored against the story rubric
The system SHALL score each critiqued version against every criterion of the installed story rubric from 0 to 1 with a one-line reason, SHALL compute the weighted total, and SHALL show whether it meets the rubric's pass mark. Each note SHALL name the criterion it relates to when one applies.

#### Scenario: Rubric result
- **WHEN** draft 3 is critiqued with rubric "story-rubric" version 1 and pass mark 0.70
- **THEN** the critique shows each criterion's score and reason, a total, and pass or not, naming the rubric and its version

### Requirement: Critique feeds the next draft
The system SHALL give the latest critique of a version to the revision of that version, so the revision answers its summary.

#### Scenario: Revise after critique
- **WHEN** a writer revises draft 3 after its critique
- **THEN** the revision's lineage names that critique
