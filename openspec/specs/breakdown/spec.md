# breakdown Specification

## Purpose

Turns the approved script into a production breakdown (acts, scenes, beats, cast, places, props and
budgets) that a person can correct, approve at Gate C, and grow into pre-production cards.

## Requirements

### Requirement: Break down the approved script
The system SHALL draft a breakdown only from the approved script version, as acts, scenes and beats, where every beat records Shown, Said, Music with prominence, Conveys, Moves forward, Iconic frame and seconds, plus cast, locations, props, counted budgets and an audit list.

#### Scenario: Run a breakdown
- **WHEN** a member with edit rights asks for a breakdown of a project whose script is approved
- **THEN** a job drafts it and a new breakdown version appears with every beat field filled and budgets for runtime, tracked faces, VO share, thesis lines and longest despair chain

#### Scenario: No approved script
- **WHEN** a breakdown is requested before the script is approved
- **THEN** the request is refused with "approve the script first"

### Requirement: Links back to script lines
The system SHALL link every scene, beat, character, location and prop in a breakdown to the line range of the script version it was drawn from.

#### Scenario: Open a beat's source
- **WHEN** a person opens a beat
- **THEN** the script lines it came from are shown from the exact script version the breakdown was based on

#### Scenario: Out-of-range link
- **WHEN** the model returns a line range outside the script
- **THEN** the element is kept with no link and listed in the audit as "no script link"

### Requirement: Manual corrections survive a re-run
The system SHALL keep a person's edits, additions and removals of breakdown elements as overrides, apply them on top of every later run, and record each hand change as a new breakdown version by that person.

#### Scenario: Re-run after a correction
- **WHEN** a producer renames a character from "MOM" to "Nell" and the breakdown is run again
- **THEN** the new version still names her "Nell" and the element keeps its identity and links

#### Scenario: Removed element stays removed
- **WHEN** a person removes a prop and the breakdown is re-run and the model proposes that prop again
- **THEN** the prop stays removed and the run's audit notes it was suppressed

### Requirement: Breakdown versions are append-only
The system SHALL keep every breakdown version, never overwrite one, and record which script version each was based on.

#### Scenario: Script re-approved
- **WHEN** a new script version is approved after the breakdown was approved
- **THEN** the breakdown shows needs a look and its approved version is unchanged

### Requirement: Gate C approval
The system SHALL approve a specific breakdown version at Gate C with the Gate C checklist (every beat has its fields, iconic frame for every beat, budgets audited with counts, image-first audit, music licensing decided), requiring an explicit approve-anyway when boxes are open.

#### Scenario: Approve with open boxes
- **WHEN** an approver approves a breakdown version with two checklist boxes unticked
- **THEN** approval needs "approve anyway", which is recorded with the approver and the open boxes

### Requirement: Pre-production cards from the breakdown
The system SHALL create one card for each character, location and prop in the approved breakdown, one per scene, and one music brief, without duplicating cards that exist, and SHALL suggest an order: tracked characters, other characters, locations, props, scenes in story order, music last.

#### Scenario: Set up cards twice
- **WHEN** cards are set up, the breakdown gains one prop and cards are set up again
- **THEN** exactly one new card is added and existing cards and their versions are untouched

#### Scenario: Next suggested card
- **WHEN** a maker opens the cards list
- **THEN** the first card in suggested order without an approved version is marked as next

### Requirement: Card drafting uses approved material
The system SHALL draft a card from the approved breakdown, the cards already approved, the approved script where the kind needs it, the kept reference pictures for that card, and the house lessons, and SHALL put each generation prompt in the card as a separately stored prompt.

#### Scenario: Card with kept pictures
- **WHEN** a character card is drafted after two pictures were kept for it
- **THEN** the drafting call receives both pictures and the new version lists the prompts it contains

### Requirement: Structured scene and music cards
The system SHALL store, with each scene card version, a shot plan per beat (size, angle, lens in mm, camera move, light, keyframe prompt, motion prompt, seconds, transition, keyframe origin), and with each music card version a cue sheet (cue, scenes or beats, feel, tempo, prominence, diegetic, licensing plan).

#### Scenario: Scene card data
- **WHEN** a scene card version is drafted for a scene with three beats
- **THEN** the version holds three shot plans, one per beat, alongside its readable text

### Requirement: Cards are versioned and go stale
The system SHALL version cards append-only, approve a specific version, accept notes and hand edits as new versions, and mark a card needs a look when the breakdown version it was based on is no longer the approved one.

#### Scenario: Breakdown re-approved
- **WHEN** a new breakdown version is approved
- **THEN** every card based on the earlier version shows needs a look and keeps its approved version
