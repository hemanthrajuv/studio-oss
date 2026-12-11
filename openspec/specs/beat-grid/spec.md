# beat-grid Specification

## Purpose

Measures a song's tempo, bars, downbeats and vocal regions so a music-video maker can cut on the music
and snap shot lengths to it.

## Requirements

### Requirement: Analyse a music track
The system SHALL analyse an uploaded audio track in the background and store its measured tempo, time signature, beat times, downbeat times, bar count and duration.

#### Scenario: Click track
- **WHEN** a 120 BPM 4/4 click track with accented first beats is analysed
- **THEN** the tempo is 120 within 1 BPM and every fourth beat is a downbeat

#### Scenario: Not audio
- **WHEN** a file that is not a supported audio type is given for analysis
- **THEN** analysis is refused before a job starts

### Requirement: Vocal regions
The system SHALL report the time ranges where vocals are present and label how they were found (separated stem or estimate).

#### Scenario: Estimate without separation
- **WHEN** vocal separation is not installed
- **THEN** vocal regions are still reported, labelled "estimate"

### Requirement: One grid per project
The system SHALL let a project choose one analysed track as its beat grid, with an offset in seconds for where the film starts in the song.

#### Scenario: Choose the grid
- **WHEN** a maker sets the analysed track as the grid with offset 2.0 s
- **THEN** the shot list and storyboard show bar and beat marks from 2.0 s into the song

### Requirement: Snap shot lengths
The system SHALL, on request, adjust shot lengths so that each cut lands on the nearest beat or downbeat, leaving no shot shorter than one beat, and record the change as shot revisions that can be undone.

#### Scenario: Snap to bars
- **WHEN** a maker snaps shots to bars
- **THEN** every cut point lands on a downbeat, except where that would leave a shot shorter than one beat, which lands on the nearest beat, and each changed shot gains a revision showing old and new seconds

#### Scenario: Locked shot
- **WHEN** a shot is marked "keep length"
- **THEN** snapping leaves it unchanged and moves the following cuts instead
