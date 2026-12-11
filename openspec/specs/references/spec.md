# references Specification

## Purpose

Gathers real-world reference pictures and facts for characters, places and props before anything is
generated, lets people review and add their own, keeps a moodboard, and reports Gate D readiness.

## Requirements

### Requirement: Research on card approval
The system SHALL start web research when a character, location or prop card version is approved, proposing 6 to 8 pictures (each with its source page and one line on what to take from it) and up to 5 facts with sources.

#### Scenario: Approve a location card
- **WHEN** the location card "Pit head" is approved
- **THEN** a research job runs and its pictures appear as proposed findings for that asset, each with source page and take

#### Scenario: Research already running
- **WHEN** a card is approved again while its research is running
- **THEN** no second research job starts

### Requirement: Fetched pictures are stored safely
The system SHALL download each proposed picture into project media, refuse non-image content, oversize files and addresses on private or local networks, and drop a failed picture with its reason recorded on the research run.

#### Scenario: Private address
- **WHEN** a proposed image URL resolves to a private network address
- **THEN** it is not fetched and the run lists it as refused

### Requirement: Research facts go to story facts
The system SHALL add researched facts as proposed story facts of kind true, each with its source and the asset it came from.

#### Scenario: Keep a fact
- **WHEN** a person keeps a researched fact
- **THEN** it becomes canon for later writing with its source shown

### Requirement: Review findings
The system SHALL let a person keep or skip each proposed picture, edit its note and take, and change a decision later.

#### Scenario: Skip a picture
- **WHEN** a director skips a proposed picture
- **THEN** it is marked skipped, stays in the record, and no longer counts as waiting for review

### Requirement: Add references by hand
The system SHALL let a person add a reference picture by upload, by pasting an image, or by giving a link that is fetched under the same safety rules, attached to any asset or to the project moodboard, kept by default.

#### Scenario: Add by link
- **WHEN** a person adds an image link to the asset "Safety lamp"
- **THEN** the image is fetched, stored and listed as kept for that asset with the link as its source

### Requirement: Research again with a steer
The system SHALL let a person run research again for an asset with a written steer, keeping earlier findings and their decisions.

#### Scenario: Steer
- **WHEN** a director runs research again for "Nell" with the steer "1970s Welsh mining wives, workwear"
- **THEN** new findings are proposed and the earlier kept and skipped findings are unchanged

### Requirement: Kept pictures feed the card writer
The system SHALL give the kept pictures of an asset, with their notes, to the next drafting of that asset's card, and the card's prompts SHALL describe what to take from them in their own words.

#### Scenario: Redraft after keeping
- **WHEN** a card is redrafted after pictures were kept for it
- **THEN** the drafting call includes those pictures and the version records which pictures it was given

### Requirement: Moodboard
The system SHALL keep a project moodboard of references not tied to an asset, with tags and notes, and SHALL let a person pin a moodboard item or any kept reference to one or more shots.

#### Scenario: Pin to a shot
- **WHEN** a director pins a moodboard picture to shot 12B
- **THEN** shot 12B lists the picture among its pinned references and the moodboard shows it is pinned to 12B

### Requirement: Gate D readiness
The system SHALL report Gate D as ready only when no picture or researched fact is waiting for review and every character, location and prop used by the project has at least one kept picture, listing what is missing otherwise.

#### Scenario: Missing picture
- **WHEN** every finding is reviewed but the prop "Tag board" has no kept picture
- **THEN** Gate D is not ready and names "Tag board" as missing

#### Scenario: Ready
- **WHEN** nothing waits for review and every character, location and prop has a kept picture
- **THEN** Gate D is ready

### Requirement: Gate D passes only when ready
The system SHALL refuse to pass Gate D, including with approve anyway, while Gate D is not ready, naming what is missing.

#### Scenario: Pass too early
- **WHEN** an approver tries to pass Gate D while three findings wait for review
- **THEN** the pass is refused with "3 findings to review"
