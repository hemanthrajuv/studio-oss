# assembly Specification

## Purpose

Puts a project's approved takes onto its timeline in shot order, on the beat when there is music, without overwriting the editor's hand edits.

## Requirements

### Requirement: Assemble approved takes in shot order
The system SHALL build a timeline version from the approved take of each shot, ordered by the shot list, each clip lasting the shot's planned length (or the take's length if shorter), with no gaps on the video track.

#### Scenario: First assembly
- **WHEN** an editor assembles a project whose shots 10A, 11B and 12C have approved takes
- **THEN** a timeline version holds three clips in shot-list order, back to back, each tied to its approved take

#### Scenario: Shot without an approved take
- **WHEN** shot 11B has no approved take
- **THEN** the assembly leaves it out and lists it as missing in the result

### Requirement: Two-take cut point
The system SHALL, when a shot's approval keeps parts of both takes of a pair with a marked cut point, place take A up to that point and take B after it as two adjacent clips.

#### Scenario: A/B pair
- **WHEN** shot 12C keeps take A to 1.2 s and take B after it
- **THEN** the timeline holds a 12C clip from take A ending at 1.2 s and a 12C clip from take B starting there

### Requirement: Snap to the beat
The system SHALL, when the project has a beat grid and music, place the music on its track and move each cut to the nearest downbeat within a tolerance, shortening or extending clips only within their source length.

#### Scenario: Cuts on downbeats
- **WHEN** a project with a 120 bpm beat grid is assembled with a 0.25 s tolerance
- **THEN** every cut within 0.25 s of a downbeat lands exactly on it, using whole frames

#### Scenario: Not enough source
- **WHEN** reaching the downbeat would need frames beyond a take's end
- **THEN** that cut stays where it was and is listed as off-beat

### Requirement: Re-assembly keeps hand edits
The system SHALL, when a timeline already has edits, add newly approved shots in their shot-list position and mark clips whose approved take changed as needs-a-look, and SHALL not change the trims or order of existing clips.

#### Scenario: New approvals after trimming
- **WHEN** an editor has trimmed 10A and then shot 11B gets an approved take and assembly is run again
- **THEN** a new version adds 11B between 10A and 12C and the 10A trim is unchanged
