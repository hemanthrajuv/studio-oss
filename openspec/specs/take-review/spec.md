# take-review Specification

## Purpose

Lets a person approve or reject a specific keyframe or video take version with a reason, and turns every rejection into a flag that carries everything that made the output, so mistakes can be learned from.

## Requirements

### Requirement: Approve an output version
The system SHALL let a person with review permission approve a specific version of a keyframe or video take, recording who approved it and when. Approval applies to that version only.

#### Scenario: Approve a take
- **WHEN** a director approves take 2 of shot 12B
- **THEN** take 2 shows as approved with the director's name and time, and other takes of the shot are unchanged

#### Scenario: New version is not approved
- **WHEN** a new version is made from an approved keyframe
- **THEN** the new version starts unreviewed

### Requirement: Reject with a reason in two clicks
The system SHALL let a reviewer reject an output version by choosing one fixed reason (looks at the lens, wrong outfit, duplicate props, face morph, wrong scale, continuity break, other) and adding an optional note. A note is required when the reason is "other".

#### Scenario: Reject with a reason
- **WHEN** a reviewer picks "looks at the lens" and presses reject
- **THEN** the take is rejected with that reason and no further input is needed

#### Scenario: Other needs a note
- **WHEN** a reviewer picks "other" and leaves the note empty
- **THEN** the rejection is refused with a message asking what was wrong

### Requirement: A rejection creates a lineage-linked flag
The system SHALL create a flag for every rejection that links to the rejected output and stores a snapshot of what made it: original and enhanced prompt, prompt template version when known, presets, references, model, seed, settings and the run trace.

#### Scenario: Flag carries lineage
- **WHEN** a take is rejected
- **THEN** a flag exists with the reason, the note, the reviewer, a link to the take and the take's lineage as it was at rejection time

#### Scenario: Lineage changes later
- **WHEN** a preset used by a rejected take is edited afterwards
- **THEN** the flag still shows the preset text that the take was made with

### Requirement: Verdicts are append-only
The system SHALL keep every verdict on an output version; a new verdict supersedes the previous one without deleting it, and the history is visible on the output.

#### Scenario: Change of mind
- **WHEN** a director approves a take that was rejected earlier
- **THEN** the take shows as approved and its history lists the earlier rejection with its reason and flag

### Requirement: Revoked approval marks downstream outputs
The system SHALL mark every output made from a keyframe version as "needs a look" when that keyframe version's approval is replaced by a rejection.

#### Scenario: Keyframe rejected after animation
- **WHEN** a keyframe version that was approved and animated into two takes is rejected
- **THEN** both takes show "needs a look" naming the rejected keyframe, and neither take is changed or deleted

### Requirement: Review queue
The system SHALL list, per project, every keyframe and take version that has no current verdict or needs a look, grouped by shot, with likely failures from automatic checks first.

#### Scenario: Open the queue
- **WHEN** a director opens the project's review queue
- **THEN** they see the unreviewed outputs by shot and can approve or reject each without leaving the queue

### Requirement: Review permission enforced by the server
The system SHALL accept verdicts only from roles that hold the review permission, checked on the server for every caller including the copilot and API tokens.

#### Scenario: Artist calls the API directly
- **WHEN** a person whose role lacks the review permission posts a verdict to the API
- **THEN** the request is refused with 403 and no verdict or flag is stored
