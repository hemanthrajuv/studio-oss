# prompt-library Specification

## Purpose

Keeps the prompts Studio uses as named, versioned, company-owned records with exactly one live version each, so prompts improve in the open and every output says which version made it.

## Requirements

### Requirement: Prompts by model and scenario
The system SHALL keep each prompt under a stable key with a title, the model families it was tested on and the scenario it serves, and SHALL let members filter the library by scenario and model.

#### Scenario: Filter by scenario
- **WHEN** a member picks the scenario "character close-up"
- **THEN** only prompts for that scenario are listed, each with its live version, any candidate, uses and approval rate

### Requirement: Append-only versions with labels
The system SHALL store prompt versions as numbered, immutable texts, each labelled live, candidate or retired for the company, with a note saying why it was made and where it came from (the shipped library, a person or a rejection cluster). Each prompt SHALL have exactly one live version per company.

#### Scenario: New version
- **WHEN** a director saves an edited prompt text
- **THEN** a new numbered version is created as a candidate and the live version is unchanged

#### Scenario: Text cannot change
- **WHEN** anyone tries to change the text of an existing version
- **THEN** the request is refused and a new version must be made instead

### Requirement: Every output records its prompt version
The system SHALL record the prompt version used on every keyframe, take and language-model call that used a library prompt, and SHALL show it in the output's lineage with a link to the version.

#### Scenario: Lineage shows version
- **WHEN** a take is made with prompt cards.shot whose live version is 5
- **THEN** the take's lineage shows cards.shot v5 and links to it

#### Scenario: Promotion later
- **WHEN** version 6 becomes live after the take was made
- **THEN** the take still shows v5

### Requirement: Promotion needs a winning eval and a person
The system SHALL make a candidate live only when a person with promote permission asks and the candidate has won an eval run against the current live version on the current rubric version, or has a significant arena win over the current live version; the previous live version becomes retired and is kept.

#### Scenario: Promote without a win
- **WHEN** a lead tries to promote a candidate that has no winning eval run and no significant arena win
- **THEN** the promotion is refused, naming the missing evidence

#### Scenario: Promote after a win
- **WHEN** a lead promotes a candidate that won its eval run
- **THEN** it becomes live, the old live version is retired, and the change is recorded with who and when

#### Scenario: Promote on an arena win
- **WHEN** a lead promotes a candidate whose arena pool shows a significant win over the live version
- **THEN** it becomes live and the promotion records the pool and its rating snapshot as the evidence

### Requirement: Roll back
The system SHALL let a person with promote permission make the most recently retired version live again without an eval, recording the rollback.

#### Scenario: Roll back a bad promotion
- **WHEN** a lead rolls back the prompt promoted yesterday
- **THEN** the previous version is live again, the promoted one is retired, and the activity log shows the rollback

### Requirement: Compare versions
The system SHALL show the differences between a version and the one before it, with each version's eval score, human approval rate and uses.

#### Scenario: Open a candidate
- **WHEN** a lead opens candidate v7
- **THEN** they see the text changed from v6, v7's eval score if run, and v6's approval rate

### Requirement: Shipped library is a reviewed file
The system SHALL read the prompts, prompt versions, rubrics, rubric versions and eval cases that ship with Studio from a library file kept in the repository, and SHALL never write that file while running. Each company's live choice, its own versions, uses, verdicts and eval runs SHALL live in the company's database.

#### Scenario: Promotion leaves the file alone
- **WHEN** a lead makes a candidate live
- **THEN** the company's live version changes and the library file is byte-for-byte unchanged

#### Scenario: New company
- **WHEN** a new workspace resolves a prompt for the first time
- **THEN** its live version is the library's live version for that key

#### Scenario: Upgrade ships a newer version
- **WHEN** an upgrade brings library v7 of a prompt the company runs at v6
- **THEN** v7 is offered to the company as a candidate and v6 stays live

### Requirement: Library changes are reviewable text
The repository SHALL keep a canonical SQL text dump next to the library file so reviews show readable diffs, and its checks SHALL fail when the file and the dump disagree, when the file holds anything the library tool would not write, or when an existing version's text or criteria changed.

#### Scenario: Hand-edited file
- **WHEN** a contributor edits the library file with a database tool and commits it without the tool's dump
- **THEN** the check fails naming the rows that differ from the dump

#### Scenario: Rewritten version
- **WHEN** a change alters the text of an existing library version
- **THEN** the check fails naming the prompt and version, and a new version must be published instead

### Requirement: Publishing a company version to the library
Maintainers SHALL publish a company's version into the library with a command that refuses a version without promotion evidence, records the evidence and the next library number, and rewrites the file and its dump; the result ships only through an ordinary reviewed commit.

#### Scenario: Publish a winner
- **WHEN** a maintainer publishes a candidate that won its eval run on their instance
- **THEN** the library gains the next numbered version with its why and eval summary, and git shows the new rows as SQL text

#### Scenario: Publish without evidence
- **WHEN** a maintainer publishes a version that never won an eval run
- **THEN** the command refuses, naming the missing evidence, and the file is unchanged
