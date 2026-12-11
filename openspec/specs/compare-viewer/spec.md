# compare-viewer Specification

## Purpose

Lets a reviewer look at two takes or two versions of an output together, side by side or as a wipe, with playback kept in step, and see what differs in how they were made.

## Requirements

### Requirement: Compare two outputs
The system SHALL show any two keyframes, takes or versions the viewer can see either side by side or as a wipe with a draggable divider, for images and for video.

#### Scenario: Two takes side by side
- **WHEN** a director picks take 1 and take 2 of a shot and opens compare
- **THEN** both play next to each other at the same size

#### Scenario: Wipe between versions
- **WHEN** the director switches to wipe on two keyframe versions
- **THEN** one image is shown over the other and dragging the divider reveals each side

### Requirement: Synced playback
The system SHALL keep two compared videos on the same frame when playing, pausing, seeking or stepping frame by frame.

#### Scenario: Step one frame
- **WHEN** the viewer steps forward one frame
- **THEN** both videos show the next frame of their own timeline at the same frame number

#### Scenario: Different lengths
- **WHEN** one take is shorter than the other
- **THEN** the shorter one holds its last frame while the other keeps playing

### Requirement: What differs
The system SHALL list the lineage differences between the two compared outputs: prompt, presets, references, model, seed and settings.

#### Scenario: Only the seed changed
- **WHEN** two takes differ only by seed
- **THEN** the difference list shows the two seeds and nothing else

### Requirement: Compare respects access
The system SHALL refuse a comparison when the viewer cannot see either output, answering as if it did not exist.

#### Scenario: Other tenant's take
- **WHEN** a person asks to compare their take with a take of another company
- **THEN** the system answers 404
