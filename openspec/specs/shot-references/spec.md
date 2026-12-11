# shot-references Specification

## Purpose

Lets a director attach characters, places, props and pinned pictures to a shot and say what each
reference carries, and flags references that would teach the model the same thing twice.

## Requirements

### Requirement: References seeded from the shot
The system SHALL propose a shot's references from the held lock plates and kept pictures of the characters, locations and props in its beat, plus the moodboard pictures pinned to it, each with a default role.

#### Scenario: Seed references
- **WHEN** a director opens references for 12B, whose beat has Nell and the safety lamp
- **THEN** Nell's lock plate (role identity) and a kept lamp picture (role prop) are proposed

### Requirement: Every reference has a stated role
The system SHALL require each reference on a shot to carry one role (identity, wardrobe, location, prop, style, light, pose, composition or start frame) and an optional note on what to take from it.

#### Scenario: Missing role
- **WHEN** a reference is added to a shot without a role
- **THEN** it is refused with "say what this reference carries"

### Requirement: Duplicates are flagged
The system SHALL flag two references on a shot that have the same role and subject, or near-identical images, as teaching the same thing.

#### Scenario: Two identity pictures of one person
- **WHEN** two pictures of Nell are both attached with role identity
- **THEN** both are flagged "teaches the same thing" with a suggestion to keep one

### Requirement: Model reference limits
The system SHALL warn when a shot has more references than the chosen model accepts and show which would be sent.

#### Scenario: Too many references
- **WHEN** a shot has five references and the keyframe model accepts three
- **THEN** a warning shows the three that would be sent in order and lets the director reorder them

### Requirement: References recorded by version
The system SHALL snapshot a shot's references (with image checksum and role) into each keyframe made from them, so later changes to the shot's references do not change earlier lineage.

#### Scenario: Change after generation
- **WHEN** a reference is removed from 12B after a keyframe was generated
- **THEN** the earlier keyframe's lineage still lists it
