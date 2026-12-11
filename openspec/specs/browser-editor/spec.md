# browser-editor Specification

## Purpose

Lets an editor trim and reorder the cut in the browser, and lets the copilot and MCP make the same edits through the same operations.

## Requirements

### Requirement: Edit operations
The system SHALL change a timeline only through named edit operations (trim, move, split, delete, insert, ripple delete, swap source, set gain, set fade), applied together against a base version and saved as one new version.

#### Scenario: Trim the tail of a clip
- **WHEN** an editor trims 12C's out point by 12 frames with ripple on
- **THEN** a new version shortens 12C by 12 frames and moves every later clip on the video track 12 frames earlier

#### Scenario: Invalid operation
- **WHEN** an operation would trim a clip past its source's end
- **THEN** the whole batch is refused and no version is created

### Requirement: Copilot and MCP use the same operations
The system SHALL let the copilot and MCP edit the timeline only through the same edit operations and permission as the editor screen, and SHALL show the resulting change so it can be undone.

#### Scenario: Ask the copilot to tighten a shot
- **WHEN** an editor asks the copilot to "tighten 12C" and confirms the proposed trim
- **THEN** a new version is created by the edit operations, labelled as made by the copilot for that editor, and the editor can restore the previous version

### Requirement: Timeline screen
The system SHALL show on the Edit tab a viewer with timecode, the video track as thumbnails with shot name and length, and the audio tracks, and let an editor select a clip to see its source take, in and out, gain and fades.

#### Scenario: Select a clip
- **WHEN** an editor clicks clip 13A
- **THEN** the viewer jumps to 13A's first frame and the inspector shows its source take and in and out points

### Requirement: Trim and reorder in the browser
The system SHALL let an editor drag clip edges to trim, drag clips to reorder, split at the playhead, delete, step frame by frame, and undo or redo, saving the result as edit operations.

#### Scenario: Reorder by drag
- **WHEN** an editor drags 13A before 12B
- **THEN** the video track shows 13A before 12B with no gap and a new version is saved

#### Scenario: Undo
- **WHEN** the editor undoes the reorder
- **THEN** the previous order is saved as a new version

### Requirement: Preview playback
The system SHALL play the current timeline in the browser from lightweight proxy media, in order and with audio, without waiting for a full render.

#### Scenario: Play from the playhead
- **WHEN** an editor presses play at 00:00:05:00
- **THEN** playback starts at that point and continues across clip boundaries with the audio tracks in sync within one frame
