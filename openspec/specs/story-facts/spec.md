# story-facts Specification

## Purpose

Keeps a film's facts as canon (decided, true, or open on purpose) so that every later piece of writing stays
inside them and never contradicts or answers them.

## Requirements

### Requirement: Three kinds of fact
The system SHALL keep facts of three kinds: decided (our choice), true (how the real world works, with a source when known) and open on purpose (a question the film keeps unanswered). Each fact SHALL have its text, kind, where it applies, an optional source and an origin.

#### Scenario: Add a fact by hand
- **WHEN** a writer adds "Mira is 34 in act one" as decided, where "scene 2"
- **THEN** the fact is kept, marked as added by the writer

#### Scenario: Invalid kind
- **WHEN** someone adds a fact with a kind other than the three
- **THEN** the request is refused with 422

### Requirement: Writing proposes facts
The system SHALL have every premise, draft and critique propose up to ten facts the work establishes or depends on, skipping facts already kept, and SHALL add them as proposed facts naming the version or critique that proposed them.

#### Scenario: Facts from a draft
- **WHEN** draft 2 is written
- **THEN** its proposed facts appear for review, each linked to draft 2

### Requirement: Keep or skip proposed facts
The system SHALL let a person with the permission to edit content keep, skip, edit or change the kind of any fact; only kept facts are canon.

#### Scenario: Keep
- **WHEN** a writer keeps a proposed fact
- **THEN** it is included in every later writing prompt of the project

#### Scenario: Skip
- **WHEN** a writer skips a proposed fact
- **THEN** it is not included in prompts and stays visible under skipped

### Requirement: One fact, kept once
The system SHALL not add a fact whose text matches an existing fact of the project, ignoring letter case and surrounding spaces; the existing fact SHALL be returned instead.

#### Scenario: Proposed twice
- **WHEN** two critiques propose "The bus stops at 11:40"
- **THEN** the project has one such fact

### Requirement: Canon in every prompt
The system SHALL include all kept facts, grouped as decided, true and open on purpose, in every writing prompt of the project, instructing that decided facts are never contradicted and open-on-purpose questions are never answered.

#### Scenario: Open question stays open
- **WHEN** "Why did he leave?" is a kept open fact and a revision is written
- **THEN** the revision prompt lists it under open on purpose with the instruction never to answer it

### Requirement: Fact history
The system SHALL keep the history of every fact's changes (text, kind, status) with who changed it and when.

#### Scenario: Edited fact
- **WHEN** a writer changes a fact's text
- **THEN** its history shows the earlier text, the new text, the writer and the time
