# shot-list Specification

## Purpose

Plans every shot of the film as a record (framing, lens, move, length, one action, pair type) that
generation, review and edit all point at, with its history kept and a complexity score.

## Requirements

### Requirement: Shots from approved scene cards
The system SHALL create one shot per beat shot plan of each approved scene card version, coded by scene and beat (for example 12B), and SHALL not duplicate shots that already exist for that beat.

#### Scenario: Create shots
- **WHEN** a director creates shots after approving scene 12's card with beats 12A, 12B and 12C
- **THEN** shots 12A, 12B and 12C exist with size, angle, lens, move, seconds, action, keyframe prompt, motion prompt and transition filled from the card

### Requirement: Shot plan fields
The system SHALL hold for each shot: size, angle, lens in mm, camera move, seconds, one action, keyframe prompt, motion prompt, keyframe origin (new image or last frame of the previous shot), transition, screen direction, and pair type (cut inside or take whole).

#### Scenario: Set pair type
- **WHEN** a director marks shot 12B "cut inside"
- **THEN** the shot records pair type cut inside and later takes of it are planned as a pair to cut between

### Requirement: One action per shot
The system SHALL warn when a shot's action describes more than one action and SHALL offer to split the shot into two shots that divide its seconds.

#### Scenario: Two actions
- **WHEN** a shot's action reads "Nell lifts the lamp and then turns to the tunnel"
- **THEN** the shot shows a one-action warning and splitting it yields two shots with one action each

### Requirement: Shot edits are append-only
The system SHALL record every change to a shot as a revision with who, when and the previous values, and SHALL never delete a shot's history; removing a shot archives it.

#### Scenario: See history
- **WHEN** a person opens a shot edited three times
- **THEN** three revisions are listed with their changed fields and authors

### Requirement: Shots go stale with their scene card
The system SHALL mark a shot needs a look when a newer version of its scene card is approved, and SHALL show the new plan beside the shot without changing it.

#### Scenario: Scene card re-approved
- **WHEN** scene 12's card version 3 is approved while its shots came from version 2
- **THEN** shots 12A–12C show needs a look with the version 3 plan to accept per field or dismiss

### Requirement: Complexity score
The system SHALL score each shot's complexity from 0 to 1 from named factors (people in frame and tracked faces, camera move, subject motion, seconds, dialogue on screen, hand or prop handling, small faces in a wide, weather or effects) and SHALL show the band (simple, medium, hard) with the factors that raised it.

#### Scenario: Hard shot
- **WHEN** a shot has two tracked faces, a dolly move, dialogue and 8 seconds
- **THEN** the shot is banded hard and lists those factors

#### Scenario: Score follows edits
- **WHEN** a shot's move is changed from dolly to static
- **THEN** its score is recomputed and the change appears in its revision
