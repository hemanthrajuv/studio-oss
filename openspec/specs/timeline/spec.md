# timeline Specification

## Purpose

Holds a project's cut as Studio's own timeline document, keeps every saved state as a version, and renders any version to a media file on the server.

## Requirements

### Requirement: Timeline document
The system SHALL store a timeline as a document with a frame rate, resolution, one video track and audio tracks (voice, music, effects), where each clip names its source (a take version or audio asset), its source in and out frames, and its absolute start frame on the timeline.

#### Scenario: Absolute positions
- **WHEN** a clip early in the timeline is shortened
- **THEN** every other clip keeps the absolute start frame stored for it unless an edit operation moved it explicitly

#### Scenario: Invalid document
- **WHEN** a timeline is saved with overlapping clips on one track, an out frame before its in frame, or a range outside the source's length
- **THEN** the save is refused with an error naming the clip

### Requirement: Append-only timeline versions
The system SHALL save each change to a timeline as a new version with author, time and note, refuse a save based on a version that is no longer the latest, and let a person restore an earlier version as a new version.

#### Scenario: Restore
- **WHEN** an editor restores version 4 while version 9 is the latest
- **THEN** version 10 is created with the content of version 4 and versions 5 to 9 remain

#### Scenario: Stale save
- **WHEN** two editors save from version 9 one after the other
- **THEN** the second save is refused with a conflict

### Requirement: Needs a look on changed sources
The system SHALL mark a clip "needs a look" when its source take is no longer the approved take for its shot or its source asset has a newer version, and SHALL never swap the source without an edit.

#### Scenario: Shot re-approved
- **WHEN** a different take of shot 12C is approved after the timeline was cut
- **THEN** the 12C clip shows "needs a look" with a one-click option to swap to the new take as a new version

### Requirement: Render a timeline version
The system SHALL render a chosen timeline version to a file in the background, as a quick preview or a full-quality master, recording the version, settings, duration and measured loudness with the output.

#### Scenario: Render to file
- **WHEN** an editor renders version 10 as a master
- **THEN** a render job runs, reports progress, and produces a file whose duration equals the timeline's length to the frame

#### Scenario: Render lineage
- **WHEN** a person opens a rendered file's details
- **THEN** they see the timeline version, render settings and each clip's source take

#### Scenario: Missing source
- **WHEN** a clip's source media cannot be read during a render
- **THEN** the render fails with an error naming the clip and no partial file is kept

### Requirement: Timeline access by permission
The system SHALL let every project member view a timeline and its renders, and only people with the timeline-edit permission change it or start renders.

#### Scenario: Reviewer tries to edit
- **WHEN** a reviewer sends an edit to the timeline through the API
- **THEN** the system answers 403 and no version is created

#### Scenario: Another company's timeline
- **WHEN** a person asks for a timeline of another company's project
- **THEN** the system answers 404
