# script Specification

## Purpose

Takes an approved premise to an approved screenplay (Gate B) through model drafts, critiques and revisions
in numbered append-only rounds, alongside hand writing in Fountain with named versions and diffs.

## Requirements

### Requirement: First draft from the approved premise
The system SHALL draft a full screenplay in Fountain from the approved premise, the original idea, the chosen logline and the kept facts, only after Gate A has passed. Each draft SHALL include a short list of what the version does and what was chosen, kept apart from the screenplay.

#### Scenario: Draft after Gate A
- **WHEN** Gate A has passed and a writer asks for the first draft
- **THEN** a new script version in Fountain appears with its "what this version does" list, and its lineage names the premise version it was based on

#### Scenario: Draft before Gate A
- **WHEN** a writer asks for a model draft before Gate A has passed
- **THEN** the request is refused with 409 naming Gate A

### Requirement: Screenplay format
The system SHALL keep script text in Fountain: scene headings on their own line, present-tense action, character cues in capitals with dialogue below, voiceover as NAME (V.O.), music cues as action lines starting "MUSIC:", and no title page or Markdown.

#### Scenario: Model output with Markdown
- **WHEN** a model draft comes back wrapped in Markdown headings or bold
- **THEN** the stored version is plain Fountain and the formatting was removed

### Requirement: Revise for turns
The system SHALL write the next full draft from a script version, its latest critique and its open notes: strengthen turning points, turn conveniences into shown choices, close every gap the critique marks as unintended with the smallest fix, leave every open-on-purpose question open, and keep what works.

#### Scenario: Revision
- **WHEN** a writer asks to revise draft 3 that has a critique and two open notes
- **THEN** a new draft is created whose lineage names draft 3, its critique and both notes, and the notes show as done by it

### Requirement: Numbered rounds
The system SHALL number drafts and critiques of a project's script with one shared, increasing round counter (01 draft, 02 critique, 03 draft...), and SHALL give each script version the industry revision colour for its number (white, blue, pink, yellow, green, goldenrod, buff, salmon, cherry, then repeating).

#### Scenario: Rounds
- **WHEN** a project has a draft, a critique of it and a revision
- **THEN** they show as rounds 01, 02 and 03, and the two drafts are versions 1 (white) and 2 (blue)

### Requirement: Write by hand in Fountain
The system SHALL let a person with the permission to edit content write or edit the script in Fountain in the browser, and SHALL save each save as a new version marked as theirs. Hand versions SHALL be allowed before Gate A.

#### Scenario: Save a hand edit
- **WHEN** a writer edits draft 2 and saves
- **THEN** a new version by the writer is created and draft 2 is unchanged

### Requirement: Import and export Fountain
The system SHALL import a `.fountain` or plain-text file as a new script version and SHALL export any script version as a `.fountain` file whose text equals the stored version.

#### Scenario: Round trip
- **WHEN** a writer exports version 4 and imports the same file
- **THEN** the imported version's text is identical to version 4

### Requirement: Named versions
The system SHALL let a person give any script version a name (for example "Table read") and change that name, without changing the version's text.

#### Scenario: Name a version
- **WHEN** a writer names version 5 "Producer cut"
- **THEN** the version list shows version 5 as "Producer cut"

### Requirement: Diff two versions
The system SHALL show the line differences between any two versions of a script, with added, removed and unchanged lines.

#### Scenario: Compare
- **WHEN** a writer compares version 2 with version 5
- **THEN** each changed line is shown as removed from 2 or added in 5, in screenplay order

### Requirement: Approve the script
The system SHALL let a person with the permission to approve approve one script version after Gate A has passed, recording who and when. Gate B's requirement SHALL be an approved script version that does not need a look.

#### Scenario: Approve draft 5
- **WHEN** the director approves version 5
- **THEN** version 5 is the approved script and Gate B can be passed once its checklist allows

### Requirement: Needs a look when the premise changes
The system SHALL mark the script "needs a look" when its latest version was based on a premise version that is no longer the approved premise, and SHALL not change the script.

#### Scenario: Premise re-approved
- **WHEN** premise version 4 is approved after the latest script draft was based on version 3
- **THEN** the script shows "needs a look" naming the premise change, and the desk lists it

#### Scenario: Cleared by a new draft
- **WHEN** a new script version is made after premise version 4 was approved
- **THEN** the script no longer shows "needs a look"
